from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from django.conf import settings
import razorpay
from rest_framework import status

from .models import Plan, Payment, UserSubscription
from .serializers import PlanSerializer
import hmac
import hashlib
# ✅ Correct — use Django's built-in get_user_model(), works regardless of app name
from django.contrib.auth import get_user_model
from django.utils import timezone

User = get_user_model()

class MySubscriptionView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user_role = getattr(request.user, "role", "user")

        from subscriptions.utils import reconcile_user_pending_payments
        reconcile_user_pending_payments(request.user)

        now_date = timezone.now().date()
        # Deactivate any expired subscriptions for this user
        UserSubscription.objects.filter(
            user=request.user,
            is_active=True,
            end_date__lt=now_date
        ).update(is_active=False)

        # ── Nutritionist flow ───────────────────────────────────────────────
        if user_role == "nutritionist":
            subscription = (
                UserSubscription.objects
                .filter(
                    user=request.user,
                    is_active=True,
                    end_date__gte=now_date,
                )
                .select_related("plan")
                .order_by("-created_at")
                .first()
            )

            if not subscription:
                return Response({
                    "has_plan": False,
                    "plan": {"name": "No Plan", "price": 0, "plan_type": "nutritionist"},
                    "is_active": False,
                    "remaining_days": 0,
                    "role": "nutritionist",
                })

            rem_days = max(0, (subscription.end_date - now_date).days) if subscription.end_date else 0
            is_valid = bool(subscription.is_active and (subscription.end_date >= now_date if subscription.end_date else True))
            return Response({
                "has_plan": True,
                "plan": PlanSerializer(subscription.plan).data,
                "is_active": is_valid,
                "start_date": subscription.start_date,
                "expires_at": subscription.end_date,
                "remaining_days": rem_days,
                "remaining_inhouse": subscription.remaining_inhouse,
                "remaining_expert": subscription.remaining_expert,
                "role": "nutritionist",
            })

        # ── Patient / Normal User flow ──────────────────────────────────────
        subscription = (
            UserSubscription.objects
            .filter(
                user=request.user,
                is_active=True,
                end_date__gte=now_date,
                plan__plan_type='patient'
            )
            .select_related("plan")
            .first()
        )

        # If no local active plan or it's a FREE plan, check PathyaTech
        if not subscription or subscription.plan.price == 0:
            from subscriptions.utils import check_pathyatech_subscription
            pt_status = check_pathyatech_subscription(request.user.email)
            if pt_status.get("has_active_plan"):
                pt_plan = pt_status.get("plan", {})
                features = pt_plan.get("features", {}) or {}
                
                # Dynamic mapping of PathyaTech plan ID to local Plan ID based on name comparison
                pt_name_lower = pt_plan.get("name", "").lower()
                ti_mapped_name = pt_plan.get("trackintake_plan_name")
                local_plan_id = pt_plan.get("id")
                from subscriptions.models import Plan
                mapped_plan = None
                
                # 1. Check exact match with trackintake_plan_name from PathyaTech
                if ti_mapped_name:
                    mapped_plan = Plan.objects.filter(name__iexact=ti_mapped_name, plan_type="patient").first()
                
                # 2. Fallback to substring matching if no exact match found
                if not mapped_plan:
                    if "premium" in pt_name_lower:
                        mapped_plan = Plan.objects.filter(name__icontains="premium", plan_type="patient").first()
                    elif "silver" in pt_name_lower:
                        mapped_plan = Plan.objects.filter(name__icontains="silver", plan_type="patient").first()
                    elif "basic" in pt_name_lower:
                        mapped_plan = Plan.objects.filter(name__icontains="basic", plan_type="patient").first()
                
                if mapped_plan:
                    local_plan_id = mapped_plan.id

                plan_data = {
                    "id": local_plan_id,
                    "name": pt_plan.get("name"),
                    "plan_type": "patient",
                    "price": pt_plan.get("price"),
                    # Use duration from PathyaTech (90 days for Premium), default 90
                    "duration_days": pt_plan.get("duration_days", 90),
                    
                    # Feature flags from PathyaTech response
                    "weight_tracker_allowed": features.get("weight_tracker_allowed", False),
                    "custom_reminder_allowed": features.get("custom_reminder_allowed", False),
                    "chat_allowed": features.get("chat_allowed", False),
                    "ai_diet_allowed": features.get("ai_diet_allowed", False),
                    "meal_log_allowed": features.get("meal_log_allowed", False),
                    "water_intake_allowed": features.get("water_intake_allowed", False),
                    
                    # TrackIntake-specific feature flags (Premium bundle)
                    "nutrition_search_allowed": features.get("nutrition_search_allowed", True),
                    "appointment_allowed": features.get("appointment_allowed", True),
                    "BMI_Calculator_allowed": features.get("BMI_Calculator_allowed", True),
                    "Fat_Calculator_allowed": features.get("Fat_Calculator_allowed", True),
                    
                    # Consultation limits
                    "inhouse_consults": features.get("inhouse_consults", 1),
                    "expert_consults": features.get("expert_consults", 0),
                }
                
                expires_at_str = pt_plan.get("expires_at")
                rem_days = 0
                if expires_at_str:
                    try:
                        from datetime import datetime
                        exp_d = datetime.strptime(str(expires_at_str)[:10], "%Y-%m-%d").date()
                        rem_days = max(0, (exp_d - timezone.now().date()).days)
                    except Exception:
                        rem_days = pt_plan.get("duration_days", 90)
                else:
                    rem_days = pt_plan.get("duration_days", 90)

                return Response({
                    "has_plan": True,
                    "plan": plan_data,
                    "is_active": True,
                    "start_date": None,
                    "expires_at": pt_plan.get("expires_at"),
                    "remaining_days": rem_days,
                    "remaining_inhouse": features.get("inhouse_consults", 1),
                    "remaining_expert": features.get("expert_consults", 0),
                })

        if not subscription:
            return Response({
                "has_plan": False,  # ✅ Yeh flag frontend use karega
                "plan": {"name": "No Plan", "price": 0},
                "is_active": False,
                "remaining_days": 0,
            })

        rem_days = max(0, (subscription.end_date - now_date).days) if subscription.end_date else 0
        is_valid = bool(subscription.is_active and (subscription.end_date >= now_date if subscription.end_date else True))
        return Response({
            "has_plan": True,
            "plan": PlanSerializer(subscription.plan).data,
            "is_active": is_valid,
            "start_date": subscription.start_date,
            "expires_at": subscription.end_date,
            "remaining_days": rem_days,
            "remaining_consultations": max(subscription.remaining_inhouse or 0, subscription.remaining_expert or 0),
            "remaining_inhouse": subscription.remaining_inhouse,
            "remaining_expert": subscription.remaining_expert,
        })



class PlanListView(APIView):
    """
    Public endpoint — used by both logged-in users AND the registration page.
    Pass ?type=nutritionist or ?type=patient to filter by plan type.
    """
    permission_classes = [AllowAny]

    def get(self, request):
        plan_type = request.query_params.get("type", "").strip().lower()
        qs = Plan.objects.filter(is_active=True)
        if plan_type:
            qs = qs.filter(plan_type__iexact=plan_type).order_by("price")
        serializer = PlanSerializer(qs, many=True)
        return Response(serializer.data)


class CreateOrderView(APIView):
    """Authenticated users upgrading/purchasing a plan."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        plan_id = request.data.get("plan_id")

        if not plan_id:
            return Response({"error": "plan_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            plan = Plan.objects.get(id=plan_id, is_active=True)
        except Plan.DoesNotExist:
            return Response({"error": "Invalid or inactive plan"}, status=status.HTTP_404_NOT_FOUND)

        if plan.price <= 0:
            return Response(
                {"error": "Free plans do not require payment. Use activate-free-plan endpoint."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        amount_in_paise = int(plan.price * 100)
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))

        order = client.order.create({
            "amount": amount_in_paise,
            "currency": "INR",
            "payment_capture": 1,
        })

        Payment.objects.create(
            user=request.user,
            plan=plan,
            amount=plan.price,
            razorpay_order_id=order["id"],
            status="pending",
        )

        return Response({
            "order_id": order["id"],
            "amount": amount_in_paise,
            "currency": "INR",
            "key": settings.RAZORPAY_KEY_ID,
            "plan": {"id": plan.id, "name": plan.name, "price": plan.price}
        }, status=status.HTTP_201_CREATED)


class ActivateFreePlanView(APIView):
    """Authenticated users activating a zero-price (free) plan with full billing history."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        import uuid
        from django.db import transaction
        from .services import activate_plan_for_user

        plan_id = request.data.get("plan_id")
        if not plan_id:
            return Response({"error": "plan_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            plan = Plan.objects.get(id=plan_id, is_active=True)
        except Plan.DoesNotExist:
            return Response({"error": "Invalid or inactive plan"}, status=status.HTTP_404_NOT_FOUND)

        if plan.price > 0:
            return Response(
                {"error": "This plan requires payment. Use create-order endpoint."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            sub = activate_plan_for_user(user=request.user, plan=plan)
            payment = Payment.objects.create(
                user=request.user,
                plan=plan,
                amount=0,
                payment_type="subscription",
                razorpay_order_id=f"free_order_{request.user.id}_{uuid.uuid4().hex[:12]}",
                razorpay_payment_id=f"free_pay_{uuid.uuid4().hex[:12]}",
                status="success",
            )

        return Response({
            "message": f"{plan.name} activated successfully!",
            "plan": PlanSerializer(plan).data,
            "subscription": {
                "start_date": sub.start_date,
                "end_date": sub.end_date,
                "remaining_days": plan.duration_days,
                "remaining_inhouse": sub.remaining_inhouse,
                "remaining_expert": sub.remaining_expert,
                "is_active": sub.is_active,
            },
            "payment": {
                "id": payment.id,
                "amount": payment.amount,
                "status": payment.status,
                "order_id": payment.razorpay_order_id,
                "payment_id": payment.razorpay_payment_id,
            },
        }, status=status.HTTP_201_CREATED)


class UserRegistrationOrderView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        plan_id = request.data.get("plan_id")
        email = request.data.get("email", "").strip().lower()

        if not plan_id or not email:
            return Response(
                {"error": "plan_id and email are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # ✅ Block if user already exists
        if User.objects.filter(email=email, is_active=True).exists():
            return Response(
                {"error": "An account with this email already exists."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            plan = Plan.objects.get(id=plan_id, is_active=True, plan_type="patient")
        except Plan.DoesNotExist:
            return Response(
                {"error": "Invalid or inactive plan"},
                status=status.HTTP_404_NOT_FOUND
            )

        if plan.price == 0:
            return Response(
                {"error": "This is a free plan. No payment required — proceed directly to registration."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # ✅ Don't create a duplicate if they already have a successful payment
        already_paid = Payment.objects.filter(
            pending_email=email,
            plan=plan,
            status="success",
            user__isnull=True,
        ).exists()
        # AFTER (returns 200 with a flag — frontend can detect and skip plan screen)
        if already_paid:
            return Response(
                {
                    "already_paid": True,
                    "message": "Payment already completed for this email. Proceed to registration.",
                },
                status=status.HTTP_200_OK
            )

        amount_in_paise = int(plan.price * 100)
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))

        order = client.order.create({
            "amount": amount_in_paise,
            "currency": "INR",
            "payment_capture": 1,
            "notes": {"email": email, "type": "user_registration"},
        })

        Payment.objects.create(
            user=None,
            plan=plan,
            amount=plan.price,
            razorpay_order_id=order["id"],
            status="pending",
            pending_email=email,
        )

        return Response({
            "order_id": order["id"],
            "amount": amount_in_paise,
            "currency": "INR",
            "key": settings.RAZORPAY_KEY_ID,
            "plan": {"id": plan.id, "name": plan.name, "price": plan.price}
        }, status=status.HTTP_201_CREATED)


class ActivateFreePlanView(APIView):
    """Authenticated users activating a zero-price (free) plan with full billing history."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        import uuid
        from django.db import transaction
        from .services import activate_plan_for_user

        plan_id = request.data.get("plan_id")
        if not plan_id:
            return Response({"error": "plan_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            plan = Plan.objects.get(id=plan_id, is_active=True)
        except Plan.DoesNotExist:
            return Response({"error": "Invalid or inactive plan"}, status=status.HTTP_404_NOT_FOUND)

        if plan.price > 0:
            return Response(
                {"error": "This plan requires payment. Use create-order endpoint."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            sub = activate_plan_for_user(user=request.user, plan=plan)
            payment = Payment.objects.create(
                user=request.user,
                plan=plan,
                amount=0,
                payment_type="subscription",
                razorpay_order_id=f"free_order_{request.user.id}_{uuid.uuid4().hex[:12]}",
                razorpay_payment_id=f"free_pay_{uuid.uuid4().hex[:12]}",
                status="success",
            )

        return Response({
            "message": f"{plan.name} activated successfully!",
            "plan": PlanSerializer(plan).data,
            "subscription": {
                "start_date": sub.start_date,
                "end_date": sub.end_date,
                "remaining_days": plan.duration_days,
                "remaining_inhouse": sub.remaining_inhouse,
                "remaining_expert": sub.remaining_expert,
                "is_active": sub.is_active,
            },
            "payment": {
                "id": payment.id,
                "amount": payment.amount,
                "status": payment.status,
                "order_id": payment.razorpay_order_id,
                "payment_id": payment.razorpay_payment_id,
            },
        }, status=status.HTTP_201_CREATED)

class NutritionistRegistrationOrderView(APIView):
    """
    Public endpoint — creates a Razorpay order for a nutritionist
    BEFORE they have an account. No auth required.

    Same free plan guard as UserRegistrationOrderView.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        plan_id = request.data.get("plan_id")
        email = request.data.get("email", "").strip().lower()
        full_name = request.data.get("full_name", "")

        if not plan_id or not email:
            return Response(
                {"error": "plan_id and email are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            plan = Plan.objects.get(id=plan_id, is_active=True, plan_type="nutritionist")
        except Plan.DoesNotExist:
            return Response(
                {"error": "Invalid or inactive plan"},
                status=status.HTTP_404_NOT_FOUND
            )

        # Free plan — no payment needed
        if plan.price == 0:
            return Response(
                {"error": "This is a free plan. No payment required — proceed directly to registration."},
                status=status.HTTP_400_BAD_REQUEST
            )

        amount_in_paise = int(plan.price * 100)
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))

        order = client.order.create({
            "amount": amount_in_paise,
            "currency": "INR",
            "payment_capture": 1,
            "notes": {
                "email": email,
                "full_name": full_name,
                "type": "nutritionist_registration",
            },
        })

        Payment.objects.create(
            user=None,
            plan=plan,
            amount=plan.price,
            razorpay_order_id=order["id"],
            status="pending",
            pending_email=email,
        )

        return Response({
            "order_id": order["id"],
            "amount": amount_in_paise,
            "currency": "INR",
            "key": settings.RAZORPAY_KEY_ID,
            "plan": {"id": plan.id, "name": plan.name, "price": plan.price}
        }, status=status.HTTP_201_CREATED)


class ActivateFreePlanView(APIView):
    """Authenticated users activating a zero-price (free) plan with full billing history."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        import uuid
        from django.db import transaction
        from .services import activate_plan_for_user

        plan_id = request.data.get("plan_id")
        if not plan_id:
            return Response({"error": "plan_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            plan = Plan.objects.get(id=plan_id, is_active=True)
        except Plan.DoesNotExist:
            return Response({"error": "Invalid or inactive plan"}, status=status.HTTP_404_NOT_FOUND)

        if plan.price > 0:
            return Response(
                {"error": "This plan requires payment. Use create-order endpoint."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            sub = activate_plan_for_user(user=request.user, plan=plan)
            payment = Payment.objects.create(
                user=request.user,
                plan=plan,
                amount=0,
                payment_type="subscription",
                razorpay_order_id=f"free_order_{request.user.id}_{uuid.uuid4().hex[:12]}",
                razorpay_payment_id=f"free_pay_{uuid.uuid4().hex[:12]}",
                status="success",
            )

        return Response({
            "message": f"{plan.name} activated successfully!",
            "plan": PlanSerializer(plan).data,
            "subscription": {
                "start_date": sub.start_date,
                "end_date": sub.end_date,
                "remaining_days": plan.duration_days,
                "remaining_inhouse": sub.remaining_inhouse,
                "remaining_expert": sub.remaining_expert,
                "is_active": sub.is_active,
            },
            "payment": {
                "id": payment.id,
                "amount": payment.amount,
                "status": payment.status,
                "order_id": payment.razorpay_order_id,
                "payment_id": payment.razorpay_payment_id,
            },
        }, status=status.HTTP_201_CREATED)

# class VerifyPaymentView(APIView):
#     permission_classes = [AllowAny]

#     def post(self, request):
#         order_id = request.data.get("razorpay_order_id")
#         payment_id = request.data.get("razorpay_payment_id")
#         signature = request.data.get("razorpay_signature")

#         if not all([order_id, payment_id, signature]):
#             return Response({"error": "Missing payment fields"}, status=400)

#         # Verify signature
#         expected = hmac.new(
#             settings.RAZORPAY_KEY_SECRET.encode(),
#             f"{order_id}|{payment_id}".encode(),
#             hashlib.sha256
#         ).hexdigest()

#         if not hmac.compare_digest(expected, signature):
#             return Response({"error": "Invalid signature"}, status=400)

#         try:
#             payment = Payment.objects.get(
#                 razorpay_order_id=order_id,
#                 status="pending",
#             )
#             payment.razorpay_payment_id = payment_id
#             payment.status = "success"
#             payment.save(update_fields=["razorpay_payment_id", "status"])

#             if payment.user:
#                 from .services import activate_plan_for_user
#                 activate_plan_for_user(user=payment.user, plan=payment.plan)

#         except Payment.DoesNotExist:
#             pass

#         return Response({"status": "ok"})
class VerifyPaymentView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        order_id = request.data.get("razorpay_order_id")
        payment_id = request.data.get("razorpay_payment_id")
        signature = request.data.get("razorpay_signature")

        if not all([order_id, payment_id, signature]):
            return Response({"error": "Missing payment fields"}, status=400)

        # Signature verify
        from subscriptions.utils import verify_razorpay_payment_signature, get_razorpay_clients
        if not verify_razorpay_payment_signature(order_id, payment_id, signature):
            return Response({"error": "Invalid signature"}, status=400)

        # Update Payment record if it exists
        payment = Payment.objects.filter(razorpay_order_id=order_id).first()
        if payment:
            payment.razorpay_payment_id = payment_id
            payment.status = "success"
            payment.save(update_fields=["razorpay_payment_id", "status"])

        # Fetch Razorpay Order / Payment notes to determine payment type
        notes = {}
        for client in get_razorpay_clients():
            try:
                rzp_order = client.order.fetch(order_id)
                notes = rzp_order.get("notes", {}) or {}
                if notes:
                    break
            except Exception as e:
                pass

        if not notes:
            for client in get_razorpay_clients():
                try:
                    rzp_payment = client.payment.fetch(payment_id)
                    notes = rzp_payment.get("notes", {}) or {}
                    if notes:
                        break
                except Exception as e:
                    pass

        # ✅ 1. Consultation fee payment
        if notes.get("type") == "consultation_fee":
            consult_type = notes.get("consult_type", "inhouse")
            user_id = notes.get("user_id") or (payment.user_id if payment else None)

            subscription = UserSubscription.objects.filter(
                user_id=user_id,
                is_active=True
            ).first()

            if subscription:
                from django.db import transaction
                with transaction.atomic():
                    sub_locked = UserSubscription.objects.select_for_update().get(id=subscription.id)
                    sub_locked.remaining_inhouse += 1
                    sub_locked.remaining_expert += 1
                    sub_locked.save(
                        update_fields=["remaining_inhouse", "remaining_expert"]
                    )
                    print(f"✅ Consultation credited: {consult_type} for user {user_id}. Inhouse={sub_locked.remaining_inhouse}, Expert={sub_locked.remaining_expert}")

                return Response({
                    "status": "ok",
                    "type": "consultation_fee",
                    "consult_type": consult_type,
                    "remaining_inhouse": sub_locked.remaining_inhouse,
                    "remaining_expert": sub_locked.remaining_expert
                })
            else:
                from .models import Plan
                from datetime import timedelta
                base_plan = Plan.objects.filter(plan_type="patient").order_by("price").first() or Plan.objects.first()
                if not base_plan:
                    base_plan = Plan.objects.create(
                        name="Standard Consultation",
                        price=0,
                        duration_days=30,
                        plan_type="patient"
                    )
                new_sub = UserSubscription.objects.create(
                    user_id=user_id,
                    plan=base_plan,
                    start_date=timezone.now().date(),
                    end_date=timezone.now().date() + timedelta(days=30),
                    remaining_inhouse=1,
                    remaining_expert=1,
                    is_active=True
                )
                return Response({
                    "status": "ok",
                    "type": "consultation_fee",
                    "consult_type": consult_type,
                    "remaining_inhouse": new_sub.remaining_inhouse,
                    "remaining_expert": new_sub.remaining_expert
                })

        # ✅ 1.5. Nutritionist Care Package purchase
        if notes.get("type") == "nutritionist_package" or (payment and payment.package_purchase_id):
            from nutritionist.models import NutritionistPackagePurchase
            from nutritionist.utils import complete_package_purchase, get_patient_facing_nutritionist_name

            purchase = None
            if payment and payment.package_purchase_id:
                purchase = NutritionistPackagePurchase.objects.filter(id=payment.package_purchase_id).first()
            if not purchase:
                purchase = NutritionistPackagePurchase.objects.filter(razorpay_order_id=order_id).first()
            if not purchase:
                return Response({"error": "Package purchase record not found"}, status=404)

            locked, _ = complete_package_purchase(purchase, razorpay_payment_id=payment_id)
            return Response({
                "status": "ok",
                "type": "nutritionist_package",
                "purchase_id": locked.id,
                "package_title": locked.package_title,
                "nutritionist_name": get_patient_facing_nutritionist_name(locked.nutritionist),
            })

        # ✅ 2. Normal plan payment
        if payment and payment.user and payment.plan:
            from .services import activate_plan_for_user
            activate_plan_for_user(user=payment.user, plan=payment.plan)

        return Response({"status": "ok"})


class PayConsultationFeeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        consult_type = request.data.get("consult_type", "inhouse")
        slot_id = request.data.get("slot_id")
        price_override = request.data.get("price")
        appointment_type = request.data.get("appointment_type", "VIRTUAL")

        from appointments.models import AvailabilitySlot
        from subscriptions.utils import get_active_subscription
        from .models import Plan

        subscription = get_active_subscription(request.user)

        amount = None

        # 0. Try to get price directly from existing appointment if paying for a quoted case
        appointment_id = request.data.get("appointment_id")
        if appointment_id:
            try:
                from appointments.models import Appointment
                target_appt = Appointment.objects.get(id=appointment_id)
                if target_appt.fee_amount and float(target_appt.fee_amount) > 0:
                    amount = float(target_appt.fee_amount)
                if not slot_id and target_appt.slot_id:
                    slot_id = target_appt.slot_id
                appointment_type = target_appt.appointment_type
            except Exception:
                pass

        # 1. Try to get price directly from slot
        if slot_id:
            try:
                slot = AvailabilitySlot.objects.select_related(
                    "nutritionist", "nutritionist__nutritionist_profile"
                ).get(id=slot_id)
                nutri_profile = getattr(slot.nutritionist, "nutritionist_profile", None)
                if nutri_profile:
                    if appointment_type == "IN_PERSON":
                        amount = float(nutri_profile.offline_price or 0)
                    else:
                        amount = float(nutri_profile.online_price or 0)
            except AvailabilitySlot.DoesNotExist:
                pass

        # 2. Try price override passed from frontend
        if (amount is None or amount <= 0) and price_override is not None:
            try:
                amount = float(price_override)
            except (ValueError, TypeError):
                pass

        # 3. Fallback to user subscription plan consultation fee
        if amount is None or amount <= 0:
            if subscription and subscription.plan:
                if consult_type == "inhouse":
                    amount = float(subscription.plan.inhouse_consultation_fee or 200)
                else:
                    amount = float(subscription.plan.expert_consultation_fee or 500)
            else:
                amount = 200.0 if consult_type == "inhouse" else 500.0

        int_amount = int(amount)

        # Base plan for billing payment record
        plan_record = None
        if subscription and subscription.plan:
            plan_record = subscription.plan
        else:
            plan_record = Plan.objects.filter(plan_type="patient").order_by("price").first() or Plan.objects.first()

        client = razorpay.Client(
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
        )
        order = client.order.create({
            "amount": int_amount * 100,
            "currency": "INR",
            "payment_capture": 1,
            "notes": {
                "user_id": request.user.id,
                "consult_type": consult_type,
                "type": "consultation_fee"
            }
        })

        # ✅ Create pending payment record in DB for reliable tracking and billing history
        Payment.objects.create(
            user=request.user,
            plan=plan_record,
            amount=int_amount,
            payment_type="consultation_fee",
            slot_id=slot_id,
            razorpay_order_id=order["id"],
            status="pending",
        )

        return Response({
            "order_id": order["id"],
            "amount": int_amount * 100,
            "display_amount": int_amount,
            "currency": "INR",
            "key": settings.RAZORPAY_KEY_ID,
            "consult_type": consult_type
        })


class BillingHistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from subscriptions.utils import reconcile_user_pending_payments
        reconcile_user_pending_payments(request.user)

        payments = (
            Payment.objects
            .filter(user=request.user)
            .select_related("plan", "package_purchase", "package_purchase__nutritionist", "package_purchase__nutritionist__nutritionist_profile")
            .order_by("-created_at")
        )
        from nutritionist.utils import get_patient_facing_nutritionist_name
        from nutritionist.models import NutritionistPackagePurchase
        from appointments.models import Appointment
        from django.db.models import Q
        from django.utils import timezone as _tz
        today = _tz.localdate()

        NutritionistPackagePurchase.objects.filter(
            patient=request.user,
            status=NutritionistPackagePurchase.Status.ACTIVE,
            end_date__lt=today,
        ).update(status=NutritionistPackagePurchase.Status.EXPIRED)

        data = []
        seen_pkg_purchase_ids = set()
        consult_payments_meta = []

        for p in payments:
            ptype = getattr(p, "payment_type", None)
            is_package = (ptype == "package") or bool(p.package_purchase_id)
            is_consult = (not is_package) and (
                (ptype == "consultation_fee") or (p.plan and p.amount < p.plan.price)
            )

            extra = {}
            if is_package and p.package_purchase:
                pkg_pur = p.package_purchase
                seen_pkg_purchase_ids.add(pkg_pur.id)
                nutri_label = get_patient_facing_nutritionist_name(pkg_pur.nutritionist)
                plan_name = f"{pkg_pur.package_title} ({nutri_label})"
                plan_type = "package"
                rem_days = max(0, (pkg_pur.end_date - today).days) if pkg_pur.end_date and pkg_pur.end_date >= today else 0
                pkg_status = pkg_pur.status
                if pkg_pur.end_date and pkg_pur.end_date < today and pkg_pur.payment_status == NutritionistPackagePurchase.PaymentStatus.PAID:
                    pkg_status = NutritionistPackagePurchase.Status.EXPIRED
                extra["package_id"] = pkg_pur.package_id
                extra["nutritionist_name"] = nutri_label
                extra["duration_days"] = pkg_pur.package_duration_days
                extra["start_date"] = str(pkg_pur.start_date) if pkg_pur.start_date else None
                extra["end_date"] = str(pkg_pur.end_date) if pkg_pur.end_date else None
                extra["remaining_days"] = rem_days
                extra["package_status"] = pkg_status
            elif is_package:
                plan_name = "Nutritionist Care Package"
                plan_type = "package"
            elif is_consult:
                plan_name = "Single Consultation Fee"
                plan_type = "consultation"
                consult_payments_meta.append((float(p.amount or 0), p.created_at))
            else:
                plan_name = p.plan.name if p.plan else "N/A"
                plan_type = p.plan.plan_type if p.plan else "patient"

            data.append({
                "id": p.id,
                "plan_name": plan_name,
                "plan_type": plan_type,
                "payment_type": "package" if is_package else ("consultation_fee" if is_consult else (ptype or "subscription")),
                "amount": p.amount,
                "status": p.status,
                "razorpay_order_id": p.razorpay_order_id,
                "razorpay_payment_id": p.razorpay_payment_id,
                "created_at": p.created_at,
                **extra,
            })

        # Capture any paid/settled NutritionistPackagePurchase without a Payment row
        extra_purchases = (
            NutritionistPackagePurchase.objects.filter(
                patient=request.user,
                payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
            )
            .exclude(id__in=seen_pkg_purchase_ids)
            .select_related("nutritionist", "nutritionist__nutritionist_profile")
        )
        for pkg_pur in extra_purchases:
            nutri_label = get_patient_facing_nutritionist_name(pkg_pur.nutritionist)
            rem_days = max(0, (pkg_pur.end_date - today).days) if pkg_pur.end_date and pkg_pur.end_date >= today else 0
            pkg_status = pkg_pur.status
            if pkg_pur.end_date and pkg_pur.end_date < today:
                pkg_status = NutritionistPackagePurchase.Status.EXPIRED
            data.append({
                "id": f"pkg-{pkg_pur.id}",
                "plan_name": f"{pkg_pur.package_title} ({nutri_label})",
                "plan_type": "package",
                "payment_type": "package",
                "amount": pkg_pur.amount,
                "status": "success",
                "razorpay_order_id": pkg_pur.razorpay_order_id,
                "razorpay_payment_id": pkg_pur.razorpay_payment_id,
                "created_at": pkg_pur.created_at,
                "package_id": pkg_pur.package_id,
                "nutritionist_name": nutri_label,
                "duration_days": pkg_pur.package_duration_days,
                "start_date": str(pkg_pur.start_date) if pkg_pur.start_date else None,
                "end_date": str(pkg_pur.end_date) if pkg_pur.end_date else None,
                "remaining_days": rem_days,
                "package_status": pkg_status,
            })

        # Capture Appointments with fees/paid/free/refund status not already represented by a Payment row
        appts = (
            Appointment.objects.filter(patient=request.user)
            .filter(Q(fee_amount__gt=0) | Q(payment_status__in=["PAID", "PENDING_REFUND", "REFUNDED", "FREE"]))
            .select_related("nutritionist", "nutritionist__nutritionist_profile")
            .order_by("-created_at")
        )
        for a in appts:
            amt = float(a.fee_amount or 0)
            already_in_payments = any(
                abs(p_amt - amt) < 0.01 and abs((a.created_at - p_dt).total_seconds()) < 180
                for p_amt, p_dt in consult_payments_meta
                if p_dt and a.created_at
            )
            if already_in_payments:
                continue
            nutri_label = get_patient_facing_nutritionist_name(a.nutritionist)
            mode_label = "Virtual Zoom" if a.appointment_type == "VIRTUAL" else "In-Clinic"
            if a.payment_status in ("PAID", "FREE"):
                row_status = "success"
            elif a.payment_status == "REFUNDED":
                row_status = "refunded"
            else:
                row_status = "pending"
            data.append({
                "id": f"appt-{a.id}",
                "plan_name": f"{mode_label} Consultation ({nutri_label})",
                "plan_type": "consultation",
                "payment_type": "consultation_fee",
                "amount": a.fee_amount,
                "status": row_status,
                "razorpay_order_id": None,
                "razorpay_payment_id": "Free with Plan" if a.payment_status == "FREE" else f"APPT-{a.id}",
                "created_at": a.created_at,
                "nutritionist_name": nutri_label,
                "slot_date": str(a.slot_date) if a.slot_date else None,
                "appointment_status": a.status,
            })

        data.sort(key=lambda item: item["created_at"].timestamp() if item.get("created_at") else 0, reverse=True)
        return Response(data)