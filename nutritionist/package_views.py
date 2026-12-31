import uuid
import razorpay
from decimal import Decimal
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Sum, Q
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    NutritionistPackage,
    NutritionistPackagePurchase,
    NutritionistProfile,
    PatientAssignment,
    get_effective_package_commission,
)
from .utils import complete_package_purchase, get_patient_facing_nutritionist_name, is_inhouse_nutritionist

User = get_user_model()


def _serialize_package(pkg, purchase_count=0, total_revenue=0.0, include_practitioner=False):
    features = pkg.features if isinstance(pkg.features, list) else []
    data = {
        "id": pkg.id,
        "title": pkg.title,
        "description": pkg.description or "",
        "duration_days": int(pkg.duration_days or 30),
        "price": float(pkg.price or 0),
        "features": features,
        "included_consultations": int(pkg.included_consultations or 0),
        "is_active": bool(pkg.is_active),
        "is_inhouse_static": bool(pkg.is_inhouse_static),
        "nutritionist_id": pkg.nutritionist_id,
        "purchase_count": purchase_count,
        "total_revenue": float(total_revenue or 0),
        "created_at": pkg.created_at.isoformat() if pkg.created_at else None,
        "updated_at": pkg.updated_at.isoformat() if pkg.updated_at else None,
    }
    if include_practitioner and pkg.nutritionist:
        nutri = pkg.nutritionist
        prof = getattr(nutri, "nutritionist_profile", None)
        uprof = getattr(nutri, "userprofile", None)
        masked = is_inhouse_nutritionist(nutri)
        data["nutritionist_name"] = get_patient_facing_nutritionist_name(nutri)
        data["nutritionist_type"] = getattr(prof, "nutritionist_type", "expert") if prof else "expert"
        data["professional_title"] = getattr(prof, "professional_title", "Clinical Nutritionist") if prof else "Clinical Nutritionist"
        data["years_of_experience"] = getattr(prof, "years_of_experience", 0) if prof else 0
        data["profile_photo"] = prof.profile_photo.url if prof and prof.profile_photo else None
        data["city"] = "" if masked else (getattr(uprof, "city", "") or "")
        data["state"] = "" if masked else (getattr(uprof, "state", "") or "")
    return data


def _clean_features(raw):
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        import json
        s = raw.strip()
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except Exception:
                pass
        return [line.strip() for line in s.split("\n") if line.strip()]
    return []


class NutritionistPackageListCreateView(APIView):
    """
    GET:
      - Expert: returns their own custom packages + purchase metrics.
      - In-House: returns Admin static packages (is_inhouse_static=True, read-only).
    POST:
      - Expert only: creates a custom NutritionistPackage.
      - In-House: returns 403 Forbidden.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        if request.user.role != "nutritionist":
            return Response({"detail": "Nutritionist access required."}, status=status.HTTP_403_FORBIDDEN)

        profile, _ = NutritionistProfile.objects.get_or_create(user=request.user)
        nutri_type = (profile.nutritionist_type or "expert").lower()

        if nutri_type == "inhouse":
            pkgs = NutritionistPackage.objects.filter(is_inhouse_static=True, is_active=True).order_by("price", "-created_at")
            counts = {
                row["package_id"]: row
                for row in NutritionistPackagePurchase.objects.filter(
                    nutritionist=request.user,
                    payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
                )
                .values("package_id")
                .annotate(cnt=Count("id"), rev=Sum("payout_amount"))
            }
            return Response({
                "nutritionist_type": "inhouse",
                "is_readonly": True,
                "packages": [
                    _serialize_package(
                        p,
                        purchase_count=counts.get(p.id, {}).get("cnt", 0),
                        total_revenue=counts.get(p.id, {}).get("rev", 0.0),
                    )
                    for p in pkgs
                ],
            })

        pkgs = NutritionistPackage.objects.filter(
            nutritionist=request.user, is_inhouse_static=False
        ).order_by("-is_active", "price", "-created_at")
        counts = {
            row["package_id"]: row
            for row in NutritionistPackagePurchase.objects.filter(
                nutritionist=request.user,
                payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
            )
            .values("package_id")
            .annotate(cnt=Count("id"), rev=Sum("payout_amount"))
        }
        return Response({
            "nutritionist_type": "expert",
            "is_readonly": False,
            "packages": [
                _serialize_package(
                    p,
                    purchase_count=counts.get(p.id, {}).get("cnt", 0),
                    total_revenue=counts.get(p.id, {}).get("rev", 0.0),
                )
                for p in pkgs
            ],
        })

    def post(self, request):
        if request.user.role != "nutritionist":
            return Response({"detail": "Nutritionist access required."}, status=status.HTTP_403_FORBIDDEN)

        profile, _ = NutritionistProfile.objects.get_or_create(user=request.user)
        if (profile.nutritionist_type or "").lower() == "inhouse":
            return Response(
                {"detail": "In-House nutritionists cannot create or modify custom packages. Admin manages your fixed packages."},
                status=status.HTTP_403_FORBIDDEN,
            )

        title = str(request.data.get("title") or "").strip()
        if not title:
            return Response({"title": "Package title is required."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            price = Decimal(str(request.data.get("price", 0)))
            duration_days = int(request.data.get("duration_days", 30))
            included_consultations = int(request.data.get("included_consultations", 0) or 0)
        except (ValueError, TypeError, Exception):
            return Response({"detail": "Price, duration, and consultations must be valid numbers."}, status=status.HTTP_400_BAD_REQUEST)

        if price < 0 or price > 500000:
            return Response({"price": "Package price must be between ₹0 and ₹5,00,000."}, status=status.HTTP_400_BAD_REQUEST)
        if duration_days < 1 or duration_days > 730:
            return Response({"duration_days": "Duration must be between 1 and 730 days."}, status=status.HTTP_400_BAD_REQUEST)

        pkg = NutritionistPackage.objects.create(
            nutritionist=request.user,
            is_inhouse_static=False,
            title=title,
            description=str(request.data.get("description") or "").strip(),
            duration_days=duration_days,
            price=price,
            features=_clean_features(request.data.get("features")),
            included_consultations=max(0, included_consultations),
            is_active=bool(request.data.get("is_active", True)),
        )
        return Response(_serialize_package(pkg), status=status.HTTP_201_CREATED)


class NutritionistPackageDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def _get_expert_package(self, request, pk):
        if request.user.role != "nutritionist":
            return None, Response({"detail": "Nutritionist access required."}, status=status.HTTP_403_FORBIDDEN)
        profile, _ = NutritionistProfile.objects.get_or_create(user=request.user)
        if (profile.nutritionist_type or "").lower() == "inhouse":
            return None, Response(
                {"detail": "In-House nutritionists cannot edit or delete packages."},
                status=status.HTTP_403_FORBIDDEN,
            )
        pkg = NutritionistPackage.objects.filter(id=pk, nutritionist=request.user, is_inhouse_static=False).first()
        if not pkg:
            return None, Response({"detail": "Package not found."}, status=status.HTTP_404_NOT_FOUND)
        return pkg, None

    def patch(self, request, pk):
        pkg, err = self._get_expert_package(request, pk)
        if err:
            return err

        if "title" in request.data:
            t = str(request.data.get("title") or "").strip()
            if not t:
                return Response({"title": "Title cannot be empty."}, status=status.HTTP_400_BAD_REQUEST)
            pkg.title = t
        if "description" in request.data:
            pkg.description = str(request.data.get("description") or "").strip()
        if "price" in request.data:
            try:
                p = Decimal(str(request.data.get("price")))
                if p < 0 or p > 500000:
                    return Response({"price": "Price must be between ₹0 and ₹5,00,000."}, status=status.HTTP_400_BAD_REQUEST)
                pkg.price = p
            except Exception:
                return Response({"price": "Invalid price."}, status=status.HTTP_400_BAD_REQUEST)
        if "duration_days" in request.data:
            try:
                d = int(request.data.get("duration_days"))
                if d < 1 or d > 730:
                    return Response({"duration_days": "Duration must be between 1 and 730 days."}, status=status.HTTP_400_BAD_REQUEST)
                pkg.duration_days = d
            except Exception:
                return Response({"duration_days": "Invalid duration."}, status=status.HTTP_400_BAD_REQUEST)
        if "features" in request.data:
            pkg.features = _clean_features(request.data.get("features"))
        if "included_consultations" in request.data:
            try:
                pkg.included_consultations = max(0, int(request.data.get("included_consultations") or 0))
            except Exception:
                pass
        if "is_active" in request.data:
            val = request.data.get("is_active")
            pkg.is_active = val in [True, "true", "True", 1, "1"]

        pkg.save()
        return Response(_serialize_package(pkg), status=status.HTTP_200_OK)

    def delete(self, request, pk):
        pkg, err = self._get_expert_package(request, pk)
        if err:
            return err

        if pkg.purchases.exists():
            pkg.is_active = False
            pkg.save(update_fields=["is_active", "updated_at"])
            return Response({
                "status": "archived",
                "message": "Package has existing purchases, so it has been deactivated instead of deleted.",
            })

        pkg.delete()
        return Response({"status": "deleted", "message": "Package deleted successfully."})


class NutritionistPackageBuyersView(APIView):
    """
    Lists patients who purchased care packages from the logged-in nutritionist.
    Supports filtering by package_id, status (ACTIVE/EXPIRED/ALL), and search.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        if request.user.role != "nutritionist":
            return Response({"detail": "Nutritionist access required."}, status=status.HTTP_403_FORBIDDEN)

        today = timezone.localdate()
        # Proactively expire finished packages
        NutritionistPackagePurchase.objects.filter(
            nutritionist=request.user,
            status=NutritionistPackagePurchase.Status.ACTIVE,
            end_date__lt=today,
        ).update(status=NutritionistPackagePurchase.Status.EXPIRED)

        qs = NutritionistPackagePurchase.objects.filter(
            nutritionist=request.user,
            payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
        ).select_related("patient", "patient__userprofile", "package").order_by("-created_at")

        package_id = request.query_params.get("package_id")
        if package_id and str(package_id).isdigit():
            qs = qs.filter(package_id=int(package_id))

        status_filter = (request.query_params.get("status") or "ALL").upper()
        if status_filter in ("ACTIVE", "EXPIRED", "CANCELLED"):
            qs = qs.filter(status=status_filter)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(patient__full_name__icontains=search)
                | Q(patient__email__icontains=search)
                | Q(package_title__icontains=search)
            )

        results = []
        for pur in qs:
            pt = pur.patient
            up = getattr(pt, "userprofile", None)
            rem_days = max(0, (pur.end_date - today).days) if pur.end_date and pur.end_date >= today else 0
            results.append({
                "id": pur.id,
                "patient_id": pt.id,
                "patient_name": pt.full_name or pt.email,
                "patient_email": pt.email,
                "patient_phone": pt.phone_number or (up.mobile_number if up else "") or "",
                "patient_goal": (up.goal if up else "") or "Not Set",
                "package_id": pur.package_id,
                "package_title": pur.package_title,
                "duration_days": pur.package_duration_days,
                "amount": float(pur.amount or 0),
                "payout_amount": float(pur.payout_amount or 0),
                "payout_status": pur.payout_status,
                "status": pur.status,
                "start_date": str(pur.start_date) if pur.start_date else None,
                "end_date": str(pur.end_date) if pur.end_date else None,
                "remaining_days": rem_days,
                "purchased_at": pur.created_at.isoformat() if pur.created_at else None,
            })

        return Response({
            "count": len(results),
            "results": results,
        })


class PublicNutritionistPackagesView(APIView):
    """
    Patient-facing discovery of active packages.
    - ?nutritionist_id=<id>: returns that nutritionist's active packages (or Admin static packages if In-House).
    - Without nutritionist_id: returns `inhouse_packages` and `expert_packages`.
    """
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        nutritionist_id = request.query_params.get("nutritionist_id")
        if nutritionist_id and str(nutritionist_id).isdigit():
            nutri = User.objects.filter(id=int(nutritionist_id), role="nutritionist", is_active=True).select_related(
                "nutritionist_profile", "userprofile"
            ).first()
            if not nutri:
                return Response({"detail": "Nutritionist not found."}, status=status.HTTP_404_NOT_FOUND)
            if is_inhouse_nutritionist(nutri):
                pkgs = NutritionistPackage.objects.filter(is_inhouse_static=True, is_active=True).order_by("price")
                return Response({
                    "nutritionist_id": nutri.id,
                    "nutritionist_name": "Clinical Nutritionist",
                    "nutritionist_type": "inhouse",
                    "packages": [_serialize_package(p) for p in pkgs],
                })
            pkgs = NutritionistPackage.objects.filter(
                nutritionist=nutri, is_inhouse_static=False, is_active=True
            ).order_by("price")
            return Response({
                "nutritionist_id": nutri.id,
                "nutritionist_name": nutri.full_name or "Specialist Expert",
                "nutritionist_type": "expert",
                "packages": [_serialize_package(p) for p in pkgs],
            })

        inhouse_pkgs = NutritionistPackage.objects.filter(
            is_inhouse_static=True, is_active=True
        ).order_by("price", "-created_at")

        expert_pkgs = NutritionistPackage.objects.filter(
            is_inhouse_static=False,
            is_active=True,
            nutritionist__is_active=True,
            nutritionist__nutritionist_profile__nutritionist_type="expert",
        ).select_related(
            "nutritionist", "nutritionist__nutritionist_profile", "nutritionist__userprofile"
        ).order_by("price", "-created_at")

        return Response({
            "inhouse_packages": [_serialize_package(p) for p in inhouse_pkgs],
            "expert_packages": [_serialize_package(p, include_practitioner=True) for p in expert_pkgs],
        })


class CreatePackageOrderView(APIView):
    """
    Creates a Razorpay order (or activates immediately if price == 0) for a patient purchasing
    either an Expert's custom package or an Admin-managed In-House static package.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, package_id):
        if request.user.role != "user":
            return Response({"error": "Only patients can purchase care packages."}, status=status.HTTP_403_FORBIDDEN)

        pkg = NutritionistPackage.objects.select_related("nutritionist", "nutritionist__nutritionist_profile").filter(
            id=package_id, is_active=True
        ).first()
        if not pkg:
            return Response({"error": "Package not found or inactive."}, status=status.HTTP_404_NOT_FOUND)

        if pkg.is_inhouse_static:
            target_nutri = None
            req_nutri_id = request.data.get("nutritionist_id")
            if req_nutri_id and str(req_nutri_id).isdigit():
                target_nutri = User.objects.filter(
                    id=int(req_nutri_id),
                    role="nutritionist",
                    is_active=True,
                    nutritionist_profile__nutritionist_type="inhouse",
                ).select_related("nutritionist_profile").first()

            if not target_nutri:
                # Prefer patient's currently assigned in-house nutritionist
                existing_assign = PatientAssignment.objects.filter(
                    patient=request.user,
                    nutritionist__nutritionist_profile__nutritionist_type="inhouse",
                ).select_related("nutritionist", "nutritionist__nutritionist_profile").first()
                if existing_assign:
                    target_nutri = existing_assign.nutritionist

            if not target_nutri:
                target_nutri = User.objects.filter(
                    role="nutritionist",
                    is_active=True,
                    nutritionist_profile__nutritionist_type="inhouse",
                ).select_related("nutritionist_profile").order_by("-nutritionist_profile__is_verified", "id").first()

            if not target_nutri:
                return Response(
                    {"error": "No In-House nutritionist is currently available for assignment."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            target_nutri = pkg.nutritionist
            if not target_nutri or not target_nutri.is_active:
                return Response({"error": "This practitioner is currently unavailable."}, status=status.HTTP_400_BAD_REQUEST)
            if is_inhouse_nutritionist(target_nutri):
                return Response(
                    {"error": "This practitioner only accepts Admin-managed In-House packages."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        nutri_profile = getattr(target_nutri, "nutritionist_profile", None)
        gross_amount = float(pkg.price or 0)
        comm_rate = get_effective_package_commission(nutri_profile)
        comm_amount = round(gross_amount * (comm_rate / 100.0), 2)
        payout_amount = max(0.0, round(gross_amount - comm_amount, 2))

        from subscriptions.models import Payment

        if gross_amount <= 0:
            order_id = f"pkg_free_{request.user.id}_{uuid.uuid4().hex[:12]}"
            pay_id = f"pkg_free_pay_{uuid.uuid4().hex[:12]}"
            purchase = NutritionistPackagePurchase.objects.create(
                patient=request.user,
                nutritionist=target_nutri,
                package=pkg,
                package_title=pkg.title,
                package_duration_days=pkg.duration_days,
                amount=Decimal("0.00"),
                razorpay_order_id=order_id,
                commission_rate=Decimal(str(comm_rate)),
                commission_amount=Decimal("0.00"),
                payout_amount=Decimal("0.00"),
                payout_status=NutritionistPackagePurchase.PayoutStatus.NOT_APPLICABLE,
            )
            Payment.objects.create(
                user=request.user,
                plan=None,
                package_purchase=purchase,
                amount=0,
                payment_type="package",
                razorpay_order_id=order_id,
                razorpay_payment_id=pay_id,
                status="pending",
            )
            complete_package_purchase(purchase, razorpay_payment_id=pay_id)
            return Response({
                "free_activated": True,
                "purchase_id": purchase.id,
                "message": f"{pkg.title} activated! You are now assigned to {get_patient_facing_nutritionist_name(target_nutri)}.",
            }, status=status.HTTP_201_CREATED)

        amount_paise = int(round(gross_amount * 100))
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
        order = client.order.create({
            "amount": amount_paise,
            "currency": "INR",
            "payment_capture": 1,
            "notes": {
                "type": "nutritionist_package",
                "user_id": request.user.id,
                "nutritionist_id": target_nutri.id,
                "package_id": pkg.id,
            },
        })

        purchase = NutritionistPackagePurchase.objects.create(
            patient=request.user,
            nutritionist=target_nutri,
            package=pkg,
            package_title=pkg.title,
            package_duration_days=pkg.duration_days,
            amount=Decimal(str(round(gross_amount, 2))),
            razorpay_order_id=order["id"],
            commission_rate=Decimal(str(comm_rate)),
            commission_amount=Decimal(str(comm_amount)),
            payout_amount=Decimal(str(payout_amount)),
            payout_status=NutritionistPackagePurchase.PayoutStatus.PENDING,
        )

        Payment.objects.create(
            user=request.user,
            plan=None,
            package_purchase=purchase,
            amount=int(round(gross_amount)),
            payment_type="package",
            razorpay_order_id=order["id"],
            status="pending",
        )

        return Response({
            "free_activated": False,
            "order_id": order["id"],
            "amount": amount_paise,
            "display_amount": gross_amount,
            "currency": "INR",
            "key": settings.RAZORPAY_KEY_ID,
            "purchase_id": purchase.id,
            "package": {
                "id": pkg.id,
                "title": pkg.title,
                "duration_days": pkg.duration_days,
                "price": gross_amount,
                "nutritionist_name": get_patient_facing_nutritionist_name(target_nutri),
            },
        }, status=status.HTTP_201_CREATED)

