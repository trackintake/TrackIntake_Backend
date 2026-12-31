# from rest_framework.generics import ListAPIView, CreateAPIView,DestroyAPIView
# from rest_framework.permissions import IsAuthenticated
# from .models import AvailabilitySlot, Appointment
# from .serializers import (
#     AvailabilitySlotSerializer,
#     AvailabilitySlotCreateSerializer,
#     AppointmentCreateSerializer,
#     AppointmentListSerializer,
#     NutritionistSlotSerializer
# )
# from rest_framework import status
# from django.shortcuts import get_object_or_404
# from .models import Appointment
# from rest_framework.response import Response
# from rest_framework.views import APIView
# from django.utils import timezone
# from datetime import datetime

# from rest_framework.views import APIView
# from rest_framework.permissions import IsAuthenticated
# from rest_framework.response import Response
# from nutritionist.models import PatientAssignment

# from user.models import User
# from nutritionist.models import NutritionistProfile
# from rest_framework.views import APIView
# from rest_framework.permissions import IsAuthenticated
# from rest_framework.response import Response
# from subscriptions.services import consume_consultation
# from django.db import transaction

# class ExpertNutritionistListView(APIView):
#     permission_classes = [IsAuthenticated]

#     def get(self, request):
#         experts = User.objects.filter(
#             role="nutritionist",
#             nutritionist_profile__nutritionist_type=NutritionistProfile.NutritionistType.EXPERT
#         )

#         data = [
#             {"id": u.id, "name": u.full_name}
#             for u in experts
#         ]
#         return Response(data)


# class MyInHouseNutritionistView(APIView):
#     permission_classes = [IsAuthenticated]

#     def get(self, request):
#         try:
#             assignment = PatientAssignment.objects.select_related(
#                 "nutritionist"
#             ).get(patient=request.user)
#         except PatientAssignment.DoesNotExist:
#             return Response(
#                 {"detail": "No in-house nutritionist assigned"},
#                 status=404
#             )

#         return Response({
#             "nutritionist_id": assignment.nutritionist.id,
#             "nutritionist_name": assignment.nutritionist.full_name,
#         })

# # Patient
# class AvailableSlotsView(ListAPIView):
#     serializer_class = AvailabilitySlotSerializer

#     def get_queryset(self):
#         nutritionist_id = self.kwargs['nutritionist_id']
#         date = self.request.query_params.get('date')
#         return AvailabilitySlot.objects.filter(
#             nutritionist_id=nutritionist_id,
#             date=date,
#             is_booked=False
#         )


# class BookAppointmentView(CreateAPIView):
#     serializer_class = AppointmentCreateSerializer
#     permission_classes = [IsAuthenticated]

# @transaction.atomic
# def perform_create(self, serializer):
#     slot = serializer.validated_data["slot"]
#     consult_type = serializer.validated_data["consult_type"]
#     nutritionist = slot.nutritionist

#     # 🔒 Enforce correct quota
#     consume_consultation(
#         user=self.request.user,
#         consult_type=consult_type
#     )

#     # 🔐 Slot lock
#     slot = AvailabilitySlot.objects.select_for_update().get(id=slot.id)
#     if slot.is_booked:
#         raise ValueError("Slot already booked")

#     appointment = serializer.save(
#         patient=self.request.user,
#         nutritionist=nutritionist
#     )

#     slot.is_booked = True
#     slot.save(update_fields=["is_booked"])



# class MyAppointmentsView(ListAPIView):
#     serializer_class = AppointmentListSerializer
#     permission_classes = [IsAuthenticated]

#     def get_queryset(self):
#         return Appointment.objects.filter(patient=self.request.user)


# # Nutritionist
# class NutritionistAddAvailabilityView(CreateAPIView):
#     serializer_class = AvailabilitySlotCreateSerializer
#     permission_classes = [IsAuthenticated]

#     def perform_create(self, serializer):
#         serializer.save(
#             nutritionist=self.request.user,
#             is_booked=False
#         )


# # # Nutritionist: view own slots
# # class NutritionistMySlotsView(ListAPIView):
# #     serializer_class = AvailabilitySlotSerializer
# #     permission_classes = [IsAuthenticated]

# #     def get_queryset(self):
# #         date = self.request.query_params.get("date")
# #         qs = AvailabilitySlot.objects.filter(
# #             nutritionist=self.request.user
# #         )
# #         if date:
# #             qs = qs.filter(date=date)
# #         return qs


# # Nutritionist: delete own slot
# class NutritionistDeleteSlotView(DestroyAPIView):
#     permission_classes = [IsAuthenticated]

#     def get_queryset(self):
#         return AvailabilitySlot.objects.filter(
#             nutritionist=self.request.user,
#             is_booked=False  # prevent deleting booked slots
#         )



    
# class CancelAppointmentView(APIView):
#     permission_classes = [IsAuthenticated]

#     def post(self, request, pk):
#         appointment = get_object_or_404(
#             Appointment,
#             id=pk,
#             patient=request.user
#         )

#         slot = appointment.slot

#         slot_start = datetime.combine(
#             slot.date,
#             slot.start_time,
#             tzinfo=timezone.get_current_timezone()
#         )

#         if timezone.now() >= slot_start:
#             return Response(
#                 {"detail": "Cannot cancel after appointment has started"},
#                 status=status.HTTP_400_BAD_REQUEST
#             )

#         appointment.delete()
#         slot.is_booked = False
#         slot.save()

#         return Response({"detail": "Appointment cancelled"})

# class DeleteSlotView(APIView):
#     permission_classes = [IsAuthenticated]

#     def delete(self, request, pk):
#         slot = get_object_or_404(
#             AvailabilitySlot,
#             id=pk,
#             nutritionist=request.user
#         )

#         if slot.is_booked:
#             return Response(
#                 {"detail": "Cannot delete a booked slot"},
#                 status=status.HTTP_400_BAD_REQUEST
#             )

#         slot.delete()
#         return Response({"detail": "Slot deleted"})


# from django.utils.timezone import localdate
# from django.db.models import Q

# # class NutritionistMySlotsView(ListAPIView):
# #     permission_classes = [IsAuthenticated]
# #     serializer_class = NutritionistSlotSerializer

# #     def get_queryset(self):
# #         today = localdate()

# #         return AvailabilitySlot.objects.filter(
# #             nutritionist=self.request.user
# #         ).filter(
# #             Q(date__gte=today) | Q(is_booked=True)
# #         ).order_by("-date", "-start_time")
# from django.db.models import Q
# from django.utils.dateparse import parse_date

# class NutritionistMySlotsView(APIView):
#     permission_classes = [IsAuthenticated]

#     def get(self, request):
#         search = request.query_params.get("search")
#         date = request.query_params.get("date")
#         status = request.query_params.get("status")  # booked / unbooked

#         qs = (
#             AvailabilitySlot.objects
#             .filter(nutritionist=request.user)
#             .select_related(
#                 "appointment",
#                 "appointment__patient",
#             )
#         )

#         # 🔍 Search by patient name or email
#         if search:
#             qs = qs.filter(
#                 Q(appointment__patient__full_name__icontains=search) |
#                 Q(appointment__patient__email__icontains=search)
#             )

#         # 📅 Filter by date
#         if date:
#             parsed_date = parse_date(date)
#             if parsed_date:
#                 qs = qs.filter(date=parsed_date)

#         # 📌 Filter by status
#         if status == "booked":
#             qs = qs.filter(is_booked=True)
#         elif status == "unbooked":
#             qs = qs.filter(is_booked=False)

#         qs = qs.order_by("-date", "-start_time")

#         return Response({
#             "unbooked_slots": NutritionistSlotSerializer(
#                 qs.filter(is_booked=False), many=True
#             ).data,
#             "booked_slots": NutritionistSlotSerializer(
#                 qs.filter(is_booked=True), many=True
#             ).data,
#         })

from rest_framework.generics import ListAPIView, CreateAPIView, DestroyAPIView, RetrieveAPIView
from rest_framework.permissions import IsAuthenticated
from .models import AvailabilitySlot, Appointment, AppointmentNotification
from .serializers import (
    AvailabilitySlotSerializer,
    AvailabilitySlotCreateSerializer,
    AppointmentCreateSerializer,
    AppointmentListSerializer,
    AppointmentDetailSerializer,
    AppointmentNotesUpdateSerializer,
    NutritionistSlotSerializer,
    AppointmentFeedbackSerializer,
    NutritionistPayoutSerializer,
    AppointmentNotificationSerializer,
)
from rest_framework import status
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView
from django.utils import timezone
from datetime import datetime, timedelta
from nutritionist.models import PatientAssignment
from user.models import User
from nutritionist.models import NutritionistProfile
from django.db import transaction
from django.db.models import Q, Sum, Count
from django.utils.dateparse import parse_date
from django.utils.timezone import localdate
from appointments.zoom_service import create_zoom_meeting
from .email_utils import send_cancellation_emails, send_reschedule_emails


# ─────────────────────────────────────────────
# EXPERT NUTRITIONIST LIST
# ─────────────────────────────────────────────
class ExpertNutritionistListView(APIView):
    permission_classes = [IsAuthenticated]
    include_all = False

    def get(self, request):
        show_all = self.include_all or str(request.query_params.get("include_all", "")).lower() in ("1", "true", "yes")
        experts = User.objects.filter(role="nutritionist", is_active=True).select_related(
            "nutritionist_profile", "userprofile"
        )
        if not show_all:
            experts = experts.filter(
                nutritionist_profile__nutritionist_type=NutritionistProfile.NutritionistType.EXPERT
            )

        from user.serializers import sanitize_json_string_list
        from nutritionist.models import get_effective_consultation_prices
        from nutritionist.utils import is_inhouse_nutritionist

        today = localdate()
        now_time = timezone.localtime().time()
        slot_counts = dict(
            AvailabilitySlot.objects.filter(
                is_booked=False,
            )
            .filter(Q(date__gt=today) | Q(date=today, start_time__gt=now_time))
            .values("nutritionist_id")
            .annotate(cnt=Count("id"))
            .values_list("nutritionist_id", "cnt")
        )

        data = []
        for u in experts:
            profile = getattr(u, "nutritionist_profile", None)
            user_prof = getattr(u, "userprofile", None)
            photo_url = profile.profile_photo.url if profile and profile.profile_photo else None
            masked = is_inhouse_nutritionist(u)
            eff_online, eff_offline = get_effective_consultation_prices(profile)
            nutri_type = (getattr(profile, "nutritionist_type", "") or "expert").lower()

            data.append({
                "id": u.id,
                "name": "Clinical Nutritionist" if masked else (u.full_name or u.username),
                "email": "" if masked else u.email,
                "city": "" if masked else (user_prof.city if user_prof and user_prof.city else ""),
                "state": "" if masked else (user_prof.state if user_prof and user_prof.state else ""),
                "is_inhouse_masked": masked,
                "nutritionist_type": nutri_type,
                "professional_title": profile.professional_title if profile else "Clinical Nutritionist",
                "qualification": profile.qualification if profile else "",
                "years_of_experience": (profile.years_of_experience or 0) if profile else 0,
                "professional_bio": profile.professional_bio if profile else "",
                "current_organization": "TrackIntake Care Team" if masked else (profile.current_organization if profile else ""),
                "profile_photo": photo_url,
                "specializations": sanitize_json_string_list(profile.specializations) if profile else [],
                "languages_spoken": sanitize_json_string_list(profile.languages_spoken) if profile else [],
                "is_online_available": profile.is_online_available if profile else True,
                "is_offline_available": profile.is_offline_available if profile else False,
                "online_price": float(eff_online),
                "offline_price": float(eff_offline),
                "offline_payment_required": profile.offline_payment_required if profile else True,
                "offline_location": profile.offline_location if profile else "",
                "upcoming_slots_count": slot_counts.get(u.id, 0),
            })
        return Response(data)


# ─────────────────────────────────────────────
# IN-HOUSE NUTRITIONIST FOR LOGGED-IN PATIENT
# ─────────────────────────────────────────────
class MyInHouseNutritionistView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # Prioritize explicit in-house assignment if multiple exist
        assignment = (
            PatientAssignment.objects.select_related(
                "nutritionist", "nutritionist__nutritionist_profile", "nutritionist__userprofile"
            )
            .filter(
                patient=request.user,
                nutritionist__nutritionist_profile__nutritionist_type=NutritionistProfile.NutritionistType.INHOUSE
            )
            .order_by("-assigned_at", "-id")
            .first()
        )
        if not assignment:
            assignment = (
                PatientAssignment.objects.select_related(
                    "nutritionist", "nutritionist__nutritionist_profile", "nutritionist__userprofile"
                )
                .filter(patient=request.user)
                .exclude(nutritionist__nutritionist_profile__nutritionist_type=NutritionistProfile.NutritionistType.EXPERT)
                .order_by("-assigned_at", "-id")
                .first()
            )
        if not assignment:
            from subscriptions.utils import get_active_subscription
            active_sub = get_active_subscription(request.user)
            has_paid_inhouse_plan = bool(
                active_sub
                and active_sub.plan
                and active_sub.plan.price > 0
                and active_sub.plan.appointment_allowed
            )
            return Response(
                {
                    "assigned": False,
                    "has_paid_inhouse_plan": has_paid_inhouse_plan,
                    "plan_name": active_sub.plan.name if active_sub and active_sub.plan else None,
                    "detail": "Waiting for Admin to assign your In-House Nutritionist.",
                },
                status=status.HTTP_200_OK,
            )

        nutri = assignment.nutritionist
        profile = getattr(nutri, "nutritionist_profile", None)
        user_prof = getattr(nutri, "userprofile", None)
        from user.serializers import sanitize_json_string_list
        photo_url = profile.profile_photo.url if profile and profile.profile_photo else None

        from nutritionist.utils import get_patient_facing_nutritionist_name, is_inhouse_nutritionist
        masked_inhouse = is_inhouse_nutritionist(nutri)
        return Response({
            "assigned": True,
            "nutritionist_id": nutri.id,
            "nutritionist_name": get_patient_facing_nutritionist_name(nutri),
            "nutritionist_email": "" if masked_inhouse else nutri.email,
            "nutritionist_type": getattr(profile, "nutritionist_type", "inhouse") if profile else "inhouse",
            "is_inhouse_masked": masked_inhouse,
            "city": "" if masked_inhouse else (user_prof.city if user_prof and user_prof.city else ""),
            "state": "" if masked_inhouse else (user_prof.state if user_prof and user_prof.state else ""),
            "professional_title": profile.professional_title if profile else "Clinical Nutritionist",
            "qualification": profile.qualification if profile else "",
            "years_of_experience": profile.years_of_experience if profile else 0,
            "professional_bio": profile.professional_bio if profile else "",
            "current_organization": profile.current_organization if profile else "",
            "profile_photo": photo_url,
            "specializations": sanitize_json_string_list(profile.specializations) if profile else [],
            "languages_spoken": sanitize_json_string_list(profile.languages_spoken) if profile else [],
            "is_online_available": profile.is_online_available if profile else True,
            "is_offline_available": profile.is_offline_available if profile else False,
            "online_price": float(profile.online_price or 0.0) if profile else 0.0,
            "offline_price": float(profile.offline_price or 0.0) if profile else 0.0,
            "offline_payment_required": profile.offline_payment_required if profile else True,
            "offline_location": profile.offline_location if profile else "",
        })


# ─────────────────────────────────────────────
# AVAILABLE SLOTS FOR A NUTRITIONIST (Patient)
# ─────────────────────────────────────────────
class AvailableSlotsView(ListAPIView):
    serializer_class = AvailabilitySlotSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        nutritionist_id = self.kwargs.get('nutritionist_id')
        if nutritionist_id:
            try:
                from nutritionist.models import NutritionistProfile
                context["nutritionist_profile"] = NutritionistProfile.objects.filter(user_id=nutritionist_id).first()
            except Exception:
                pass
        return context

    def get_queryset(self):
        nutritionist_id = self.kwargs['nutritionist_id']
        date = self.request.query_params.get('date')
        appointment_type = self.request.query_params.get('appointment_type')

        today = localdate()
        now_time = timezone.localtime().time()

        qs = AvailabilitySlot.objects.filter(
            nutritionist_id=nutritionist_id,
            is_booked=False
        ).select_related("nutritionist", "nutritionist__nutritionist_profile")

        if date:
            parsed_date = parse_date(date)
            if parsed_date:
                if parsed_date < today:
                    return AvailabilitySlot.objects.none()
                elif parsed_date == today:
                    qs = qs.filter(date=parsed_date, start_time__gt=now_time)
                else:
                    qs = qs.filter(date=parsed_date)
        else:
            qs = qs.filter(
                Q(date__gt=today) | Q(date=today, start_time__gt=now_time)
            )

        if appointment_type:
            qs = qs.filter(
                Q(slot_type=appointment_type) | Q(slot_type="BOTH")
            )

        return qs


# ─────────────────────────────────────────────
# BOOK APPOINTMENT (FIXED)
# ─────────────────────────────────────────────
class BookAppointmentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = AppointmentCreateSerializer(
            data=request.data,
            context={"request": request}
        )
        if serializer.is_valid(raise_exception=True):
            appointment = serializer.save()
            return Response(
                AppointmentListSerializer(appointment).data,
                status=status.HTTP_201_CREATED
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────
# MY APPOINTMENTS (Patient)
# ─────────────────────────────────────────────
class MyAppointmentsView(ListAPIView):
    serializer_class = AppointmentListSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Appointment.objects.filter(
            patient=self.request.user
        ).select_related(
            "nutritionist",
            "nutritionist__nutritionist_profile",
            "slot"
        ).prefetch_related(
            "feedbacks",
            "feedbacks__given_by"
        )

        status_param = self.request.query_params.get("status")
        type_param = self.request.query_params.get("appointment_type")
        time_horizon = self.request.query_params.get("time_horizon")
        date_param = self.request.query_params.get("date")
        search = self.request.query_params.get("search")

        if status_param and status_param != "ALL":
            qs = qs.filter(status=status_param)

        if type_param and type_param != "ALL":
            qs = qs.filter(appointment_type=type_param)

        if date_param:
            parsed = parse_date(date_param)
            if parsed:
                qs = qs.filter(slot__date=parsed)

        if search:
            qs = qs.filter(
                Q(nutritionist__full_name__icontains=search) |
                Q(nutritionist__email__icontains=search)
            )

        today = localdate()
        now_time = timezone.localtime().time()

        if time_horizon == "upcoming":
            qs = qs.filter(
                Q(slot__date__gt=today) |
                Q(slot__date=today, slot__end_time__gte=now_time)
            ).order_by("slot__date", "slot__start_time")
        elif time_horizon == "past":
            qs = qs.filter(
                Q(slot__date__lt=today) |
                Q(slot__date=today, slot__end_time__lt=now_time)
            ).order_by("-slot__date", "-slot__start_time")
        else:
            qs = qs.order_by("-created_at")

        return qs


# ─────────────────────────────────────────────
# NUTRITIONIST: ADD AVAILABILITY SLOT(S)
# ─────────────────────────────────────────────
class NutritionistAddAvailabilityView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data
        profile = getattr(request.user, "nutritionist_profile", None)
        is_expert = bool(profile and profile.nutritionist_type == "expert")

        # Support both single slot and list of slots
        is_bulk = isinstance(data, list)
        
        if is_bulk:
            serializer = AvailabilitySlotCreateSerializer(data=data, many=True)
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            created_slots = []
            errors = []
            
            # Fetch all distinct dates in the bulk payload
            dates = {item['date'] for item in serializer.validated_data}
            existing_slots = AvailabilitySlot.objects.filter(
                nutritionist=request.user,
                date__in=dates
            ).values('date', 'start_time', 'end_time')
            
            # Map existing slots by date for fast in-memory overlap checking
            existing_by_date = {}
            for s in existing_slots:
                existing_by_date.setdefault(s['date'], []).append((s['start_time'], s['end_time']))
            
            today = localdate()
            now_time = timezone.localtime().time()

            slots_to_create = []
            for item in serializer.validated_data:
                d = item['date']
                st = item['start_time']
                et = item['end_time']

                # In-house nutritionists are strictly fixed pricing only
                if not is_expert:
                    item['pricing_mode'] = 'FIXED'
                
                if d < today or (d == today and st < now_time):
                    errors.append(f"{d} {st}-{et}: Cannot create slots in the past.")
                    continue

                if st >= et:
                    errors.append(f"{d} {st}-{et}: Start time must be before end time.")
                    continue
                
                day_slots = existing_by_date.get(d, [])
                overlap = False
                for ex_st, ex_et in day_slots:
                    if st < ex_et and et > ex_st:
                        overlap = True
                        break
                
                if overlap:
                    errors.append(f"{d} {st}-{et}: Overlaps with an existing slot.")
                    continue
                
                day_slots.append((st, et))
                existing_by_date[d] = day_slots
                slots_to_create.append(
                    AvailabilitySlot(
                        nutritionist=request.user,
                        is_booked=False,
                        **item
                    )
                )
            
            if slots_to_create:
                with transaction.atomic():
                    created_slots = AvailabilitySlot.objects.bulk_create(slots_to_create)
            
            if not created_slots and errors:
                return Response(
                    {"detail": "Failed to create slots. All requested slots conflict with existing availability.", "errors": errors},
                    status=status.HTTP_400_BAD_REQUEST
                )

            return Response(
                {
                    "created_count": len(created_slots),
                    "slots": AvailabilitySlotSerializer(created_slots, many=True, context={"nutritionist_profile": profile}).data,
                    "errors": errors if errors else None,
                },
                status=status.HTTP_201_CREATED
            )
        else:
            serializer = AvailabilitySlotCreateSerializer(data=data)
            if serializer.is_valid():
                try:
                    slot_pricing_mode = serializer.validated_data.get('pricing_mode', 'FIXED')
                    if not is_expert:
                        slot_pricing_mode = 'FIXED'
                    slot = serializer.save(
                        nutritionist=request.user,
                        is_booked=False,
                        pricing_mode=slot_pricing_mode,
                    )
                    return Response(
                        AvailabilitySlotSerializer(slot, context={"nutritionist_profile": profile}).data,
                        status=status.HTTP_201_CREATED
                    )
                except Exception as e:
                    return Response(
                        {"detail": str(e)},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────
# NUTRITIONIST: DELETE OWN SLOT (generic)
# ─────────────────────────────────────────────
class NutritionistDeleteSlotView(DestroyAPIView):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return AvailabilitySlot.objects.filter(
            nutritionist=self.request.user,
            is_booked=False  # prevent deleting booked slots
        )


# ─────────────────────────────────────────────
# CANCEL APPOINTMENT (Patient or Nutritionist)
# ─────────────────────────────────────────────
class CancelAppointmentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        appointment = get_object_or_404(Appointment, id=pk)
        user = request.user

        # Permission check: must be patient, assigned nutritionist, or staff/admin
        if user != appointment.patient and user != appointment.nutritionist and not user.is_staff:
            return Response(
                {"detail": "You do not have permission to cancel this appointment."},
                status=status.HTTP_403_FORBIDDEN
            )

        if appointment.status == "CANCELLED":
            return Response(
                {"detail": "This appointment has already been cancelled."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get slot timing
        slot = appointment.slot
        slot_date = appointment.slot_date or (slot.date if slot else None)
        slot_start_time = appointment.slot_start_time or (slot.start_time if slot else None)

        if slot_date and slot_start_time:
            slot_start = timezone.make_aware(datetime.combine(slot_date, slot_start_time))
            if timezone.now() >= slot_start:
                return Response(
                    {"detail": "Cannot cancel an appointment that has already started or passed."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            time_diff = slot_start - timezone.now()
        else:
            time_diff = timedelta(days=1)

        reason = request.data.get("reason", "").strip()

        with transaction.atomic():
            # Restore slot availability so it can be booked again immediately
            if slot:
                slot.is_booked = False
                slot.save(update_fields=["is_booked"])

            if user == appointment.nutritionist:
                # ✅ Cancelled by Nutritionist: Patient is 100% eligible for refund if they paid
                appointment.cancelled_by = "NUTRITIONIST"
                if appointment.payment_status == "PAID" and appointment.fee_amount > 0:
                    appointment.payment_status = "PENDING_REFUND"
                    appointment.refund_amount = appointment.fee_amount
                    policy_msg = f"Notice: Cancelled by practitioner. Full refund of ₹{appointment.fee_amount} is marked as PENDING for the patient and will be processed by Admin."
                else:
                    appointment.payment_status = "NO_REFUND"
                    policy_msg = "Notice: Cancelled by practitioner. No upfront payment was required for this booking."
                appointment.payout_status = "CANCELLED"
            else:
                # ❌ Cancelled by Patient
                appointment.cancelled_by = "PATIENT"
                if time_diff < timedelta(hours=24):
                    # Within 24h: Policy -> No refund
                    appointment.payment_status = "NO_REFUND"
                    appointment.payout_status = "CANCELLED"
                    policy_msg = "Notice: Cancelled within 24 hours of scheduled appointment. As per platform policy, no refund applies."
                else:
                    # Cancelled >24h prior: Eligible for refund review by Admin
                    if appointment.payment_status == "PAID" and appointment.fee_amount > 0:
                        appointment.payment_status = "PENDING_REFUND"
                        appointment.refund_amount = appointment.fee_amount
                        policy_msg = f"Notice: Cancelled more than 24 hours prior. Refund of ₹{appointment.fee_amount} is marked as PENDING and will be processed by Admin."
                    else:
                        appointment.payment_status = "NO_REFUND"
                        policy_msg = "Notice: Cancelled more than 24 hours prior. No upfront payment was required for this booking."
                    appointment.payout_status = "CANCELLED"

            appointment.status = "CANCELLED"
            appointment.cancelled_at = timezone.now()
            appointment.cancellation_reason = reason
            appointment.save()

        # Send cancellation emails asynchronously to both patient and nutritionist
        try:
            send_cancellation_emails(appointment, appointment.cancelled_by, reason)
        except Exception as e:
            print(f"⚠️ Failed to send cancellation email: {e}")

        # Dispatch In-App notification & real-time WebSocket Channels update to counterparty
        try:
            from .notification_utils import notify_appointment_cancelled
            notify_appointment_cancelled(appointment, cancelled_by=appointment.cancelled_by, reason=reason)
        except Exception as e:
            print(f"⚠️ Failed to dispatch cancellation in-app notification: {e}")

        return Response({
            "detail": "Appointment cancelled successfully. The time slot is now available again.",
            "policy_notice": policy_msg,
            "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data,
        }, status=status.HTTP_200_OK)


# ─────────────────────────────────────────────
# RESCHEDULE APPOINTMENT (Patient or Nutritionist)
# ─────────────────────────────────────────────
class RescheduleAppointmentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        appointment = get_object_or_404(Appointment, id=pk)
        user = request.user

        if user != appointment.patient and user != appointment.nutritionist and not user.is_staff:
            return Response(
                {"detail": "You do not have permission to reschedule this appointment."},
                status=status.HTTP_403_FORBIDDEN
            )

        if appointment.status == "CANCELLED":
            return Response(
                {"detail": "Cannot reschedule a cancelled appointment. Please book a new slot."},
                status=status.HTTP_400_BAD_REQUEST
            )

        new_slot_id = request.data.get("new_slot_id") or request.data.get("slot_id")
        if not new_slot_id:
            return Response(
                {"detail": "Please select a new availability slot."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Current appointment timing
        slot = appointment.slot
        slot_date = appointment.slot_date or (slot.date if slot else None)
        slot_start_time = appointment.slot_start_time or (slot.start_time if slot else None)
        if slot_date and slot_start_time:
            current_start = timezone.make_aware(datetime.combine(slot_date, slot_start_time))
            if timezone.now() >= current_start:
                return Response(
                    {"detail": "Cannot reschedule an appointment that has already started or passed."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            time_diff = current_start - timezone.now()
        else:
            time_diff = timedelta(days=2)

        # Patient Rules:
        # 1. strictly before 24 hours
        # 2. limited to 2 times only
        is_patient = (user == appointment.patient)
        if is_patient:
            if time_diff < timedelta(hours=24):
                return Response(
                    {"detail": "Rescheduling is only available at least 24 hours before the appointment. Rescheduling is disabled within 24 hours of the appointment."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if appointment.reschedule_count >= 2:
                return Response(
                    {"detail": "You have already reached the maximum limit of 2 reschedules for this appointment."},
                    status=status.HTTP_400_BAD_REQUEST
                )

        # Validate new slot
        try:
            new_slot = AvailabilitySlot.objects.get(id=new_slot_id)
        except AvailabilitySlot.DoesNotExist:
            return Response({"detail": "Selected slot does not exist."}, status=status.HTTP_404_NOT_FOUND)

        if new_slot.nutritionist_id != appointment.nutritionist_id:
            return Response({"detail": "You can only reschedule with the assigned nutritionist."}, status=status.HTTP_400_BAD_REQUEST)

        if new_slot.is_booked and new_slot.id != (appointment.slot_id or 0):
            return Response({"detail": "This slot is already booked. Please choose another future slot."}, status=status.HTTP_400_BAD_REQUEST)

        new_slot_start = timezone.make_aware(datetime.combine(new_slot.date, new_slot.start_time))
        if timezone.now() >= new_slot_start:
            return Response({"detail": "Selected slot is in the past. Please select a future slot."}, status=status.HTTP_400_BAD_REQUEST)

        # Check slot type compatibility
        if new_slot.slot_type != "BOTH" and new_slot.slot_type != appointment.appointment_type:
            type_label = "In-Clinic" if new_slot.slot_type == "IN_PERSON" else "Virtual"
            return Response(
                {"detail": f"This slot is reserved for {type_label} appointments and cannot be used for {appointment.appointment_type}."},
                status=status.HTTP_400_BAD_REQUEST
            )

        old_slot_str = f"{slot_date} {slot_start_time.strftime('%I:%M %p')}" if slot_date and slot_start_time else "Previous Time"
        new_slot_str = f"{new_slot.date} {new_slot.start_time.strftime('%I:%M %p')}"

        with transaction.atomic():
            new_slot = AvailabilitySlot.objects.select_for_update().get(id=new_slot_id)
            if new_slot.is_booked and new_slot.id != (appointment.slot_id or 0):
                return Response({"detail": "This slot was just booked by someone else. Please choose another slot."}, status=status.HTTP_400_BAD_REQUEST)
            old_slot = appointment.slot
            if old_slot and old_slot.id != new_slot.id:
                old_slot.is_booked = False
                old_slot.save(update_fields=["is_booked"])

            new_slot.is_booked = True
            new_slot.save(update_fields=["is_booked"])

            # If virtual, refresh Zoom link for new datetime
            if appointment.appointment_type == "VIRTUAL":
                try:
                    duration = int(
                        (datetime.combine(new_slot.date, new_slot.end_time) -
                         datetime.combine(new_slot.date, new_slot.start_time)).total_seconds() / 60
                    )
                    from nutritionist.utils import get_patient_facing_nutritionist_name
                    patient_name = appointment.patient.full_name or appointment.patient.email
                    nutri_name = get_patient_facing_nutritionist_name(appointment.nutritionist)
                    zoom_resp = create_zoom_meeting(
                        topic=f"Consultation: {patient_name} with {nutri_name}",
                        start_time_str=new_slot_start.isoformat(),
                        duration=duration
                    )
                    appointment.meeting_link = zoom_resp.get("join_url")
                except Exception as e:
                    print(f"⚠️ Zoom link refresh failed: {e}")

            appointment.slot = new_slot
            appointment.slot_date = new_slot.date
            appointment.slot_start_time = new_slot.start_time
            appointment.slot_end_time = new_slot.end_time
            if is_patient:
                appointment.reschedule_count += 1
            appointment.rescheduled_at = timezone.now()
            appointment.status = "CONFIRMED"
            appointment.save()

            # Refresh reminders for new time
            from .models import AppointmentReminder
            AppointmentReminder.objects.filter(appointment=appointment).delete()
            AppointmentReminder.objects.bulk_create([
                AppointmentReminder(
                    appointment=appointment,
                    remind_at=new_slot_start - timedelta(hours=24),
                    reminder_type="24H"
                ),
                AppointmentReminder(
                    appointment=appointment,
                    remind_at=new_slot_start - timedelta(hours=2),
                    reminder_type="2H"
                )
            ])

        # Send reschedule emails to both parties
        try:
            send_reschedule_emails(
                appointment=appointment,
                rescheduled_by_role="PATIENT" if is_patient else "NUTRITIONIST",
                old_slot_str=old_slot_str,
                new_slot_str=new_slot_str
            )
        except Exception as e:
            print(f"⚠️ Failed to send reschedule email: {e}")

        # Dispatch In-App notification & real-time WebSocket update to counterparty
        try:
            from .notification_utils import notify_appointment_rescheduled
            notify_appointment_rescheduled(
                appointment=appointment,
                rescheduled_by_role="PATIENT" if is_patient else "NUTRITIONIST",
                new_slot_str=new_slot_str
            )
        except Exception as e:
            print(f"⚠️ Failed to dispatch reschedule notification: {e}")

        return Response({
            "detail": f"Appointment successfully rescheduled to {new_slot_str}.",
            "reschedules_used": appointment.reschedule_count,
            "reschedules_remaining": max(0, 2 - appointment.reschedule_count),
            "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data,
        }, status=status.HTTP_200_OK)


# ─────────────────────────────────────────────
# NUTRITIONIST ONLINE EARNINGS & PAYOUTS
# ─────────────────────────────────────────────
class NutritionistPayoutsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if user.role != "nutritionist" and not user.is_staff:
            return Response({"detail": "Only nutritionists can access earnings and payouts."}, status=status.HTTP_403_FORBIDDEN)

        # Auto-sync/backfill ONLY legacy paid appointments (fee_amount > 0) missing payout_amount;
        # never overwrite free plan-covered consultations (fee_amount=0, payout_status='NOT_APPLICABLE').
        profile = getattr(user, "nutritionist_profile", None)
        if profile:
            uncalculated = Appointment.objects.filter(
                nutritionist=user,
                fee_amount__gt=0,
                payout_status="PENDING",
                payout_amount__lte=0,
                appointment_type="VIRTUAL",
            )
            for appt in uncalculated:
                appt.payout_amount = appt.fee_amount
                appt.save(update_fields=["payout_amount"])

        # All online booking appointments where revenue was handled by platform
        qs = Appointment.objects.filter(
            nutritionist=user
        ).filter(
            Q(appointment_type="VIRTUAL") | Q(fee_amount__gt=0)
        ).select_related(
            "patient", "slot"
        ).order_by("-created_at")

        search = request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(patient__full_name__icontains=search) |
                Q(patient__email__icontains=search) |
                Q(id__icontains=search)
            )

        payout_status = request.query_params.get("payout_status")
        if payout_status and payout_status != "ALL":
            qs = qs.filter(payout_status=payout_status)

        # Date range filtering (by slot_date or created_at)
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        date_single = request.query_params.get("date")

        date_q = Q()
        if start_date and end_date:
            date_q = (
                Q(slot_date__range=(start_date, end_date)) |
                Q(slot__date__range=(start_date, end_date)) |
                Q(created_at__date__range=(start_date, end_date))
            )
        elif start_date:
            date_q = (
                Q(slot_date__gte=start_date) |
                Q(slot__date__gte=start_date) |
                Q(created_at__date__gte=start_date)
            )
        elif end_date:
            date_q = (
                Q(slot_date__lte=end_date) |
                Q(slot__date__lte=end_date) |
                Q(created_at__date__lte=end_date)
            )
        elif date_single:
            date_q = (
                Q(slot_date=date_single) |
                Q(slot__date=date_single) |
                Q(created_at__date=date_single)
            )

        if date_q:
            qs = qs.filter(date_q)

        # Financial summary aggregation
        from nutritionist.models import (
            InHousePricingConfig,
            NutritionistPackagePurchase,
            NutritionistProfile,
            get_effective_package_commission,
        )
        _cfg = InHousePricingConfig.objects.first()
        _prof = NutritionistProfile.objects.filter(user=user).first()
        if _prof and _prof.custom_commission_percent is not None:
            platform_commission_percent = float(_prof.custom_commission_percent)
        elif _prof and getattr(_prof, 'nutritionist_type', '').lower() == 'expert':
            platform_commission_percent = float(_cfg.expert_commission_percent) if _cfg and getattr(_cfg, 'expert_commission_percent', None) is not None else 5.0
        else:
            platform_commission_percent = float(_cfg.platform_commission_percent) if _cfg and _cfg.platform_commission_percent is not None else 5.0

        package_commission_rate = get_effective_package_commission(_prof, _cfg)
        source_filter = (request.query_params.get("source") or "ALL").upper()

        all_nutri_appts = Appointment.objects.filter(
            nutritionist=user
        ).filter(
            Q(appointment_type="VIRTUAL") | Q(fee_amount__gt=0)
        )
        if date_q:
            all_nutri_appts = all_nutri_appts.filter(date_q)

        appt_gross = float(all_nutri_appts.filter(
            payout_status__in=["PAID", "PENDING"]
        ).aggregate(total=Sum("fee_amount"))["total"] or 0.0)

        appt_earned = float(all_nutri_appts.filter(
            payout_status__in=["PAID", "PENDING"]
        ).aggregate(total=Sum("payout_amount"))["total"] or 0.0)

        appt_commission = float(all_nutri_appts.filter(
            payout_status__in=["PAID", "PENDING"]
        ).aggregate(total=Sum("commission_amount"))["total"] or 0.0)

        if appt_commission <= 0 and appt_gross > 0:
            appt_commission = round(appt_gross * (platform_commission_percent / 100.0), 2)
            if appt_earned >= appt_gross:
                appt_earned = max(0.0, appt_gross - appt_commission)

        appt_pending = float(all_nutri_appts.filter(
            payout_status="PENDING"
        ).aggregate(total=Sum("payout_amount"))["total"] or 0.0)

        appt_completed = float(all_nutri_appts.filter(
            payout_status="PAID"
        ).aggregate(total=Sum("payout_amount"))["total"] or 0.0)

        total_bookings = all_nutri_appts.count()

        # Care Package purchases for this nutritionist
        pkg_base_qs = NutritionistPackagePurchase.objects.filter(
            nutritionist=user,
            payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
        ).select_related("patient", "package").order_by("-created_at")

        pkg_date_q = Q()
        if start_date and end_date:
            pkg_date_q = Q(created_at__date__range=(start_date, end_date))
        elif start_date:
            pkg_date_q = Q(created_at__date__gte=start_date)
        elif end_date:
            pkg_date_q = Q(created_at__date__lte=end_date)
        elif date_single:
            pkg_date_q = Q(created_at__date=date_single)

        if pkg_date_q:
            pkg_base_qs = pkg_base_qs.filter(pkg_date_q)

        pkg_gross = float(pkg_base_qs.filter(payout_status__in=["PAID", "PENDING"]).aggregate(total=Sum("amount"))["total"] or 0.0)
        pkg_earned = float(pkg_base_qs.filter(payout_status__in=["PAID", "PENDING"]).aggregate(total=Sum("payout_amount"))["total"] or 0.0)
        pkg_commission = float(pkg_base_qs.filter(payout_status__in=["PAID", "PENDING"]).aggregate(total=Sum("commission_amount"))["total"] or 0.0)
        pkg_pending = float(pkg_base_qs.filter(payout_status="PENDING").aggregate(total=Sum("payout_amount"))["total"] or 0.0)
        pkg_completed = float(pkg_base_qs.filter(payout_status="PAID").aggregate(total=Sum("payout_amount"))["total"] or 0.0)
        total_packages_sold = pkg_base_qs.count()

        pkg_list_qs = pkg_base_qs
        if search:
            pkg_list_qs = pkg_list_qs.filter(
                Q(patient__full_name__icontains=search) |
                Q(patient__email__icontains=search) |
                Q(package_title__icontains=search) |
                Q(id__icontains=search)
            )
        if payout_status and payout_status != "ALL":
            pkg_list_qs = pkg_list_qs.filter(payout_status=payout_status)

        combined_payouts = []
        if source_filter in ("ALL", "APPOINTMENT"):
            serializer = NutritionistPayoutSerializer(qs, many=True)
            for item in serializer.data:
                row = dict(item)
                row["source_type"] = "APPOINTMENT"
                combined_payouts.append(row)

        if source_filter in ("ALL", "PACKAGE"):
            for pur in pkg_list_qs:
                combined_payouts.append({
                    "id": f"pkg_{pur.id}",
                    "raw_id": pur.id,
                    "source_type": "PACKAGE",
                    "package_title": pur.package_title,
                    "package_duration_days": pur.package_duration_days,
                    "slot_date": str(pur.start_date) if pur.start_date else (pur.created_at.date().isoformat() if pur.created_at else None),
                    "slot_start_time": None,
                    "slot_end_time": None,
                    "appointment_type": "PACKAGE",
                    "appointment_category": "PACKAGE",
                    "status": pur.status,
                    "patient_name": (pur.patient.full_name or pur.patient.email) if pur.patient else "Patient",
                    "patient_email": pur.patient.email if pur.patient else "",
                    "fee_amount": float(pur.amount or 0),
                    "commission_rate": float(pur.commission_rate or package_commission_rate),
                    "commission_amount": float(pur.commission_amount or 0),
                    "payout_amount": float(pur.payout_amount or 0),
                    "payout_status": pur.payout_status,
                    "payout_transaction_ref": pur.payout_transaction_ref or "",
                    "payout_marked_at": pur.payout_marked_at.isoformat() if pur.payout_marked_at else None,
                    "created_at": pur.created_at.isoformat() if pur.created_at else None,
                })

        combined_payouts.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)

        return Response({
            "summary": {
                "total_earned": round(appt_earned + pkg_earned, 2),
                "gross_bookings_total": round(appt_gross + pkg_gross, 2),
                "platform_commission_total": round(appt_commission + pkg_commission, 2),
                "commission_rate": float(platform_commission_percent),
                "package_commission_rate": float(package_commission_rate),
                "pending_payout": round(appt_pending + pkg_pending, 2),
                "completed_payout": round(appt_completed + pkg_completed, 2),
                "appointments_earned": round(appt_earned, 2),
                "packages_earned": round(pkg_earned, 2),
                "total_bookings": total_bookings,
                "total_packages_sold": total_packages_sold,
            },
            "payouts": combined_payouts,
        })


# ─────────────────────────────────────────────
# DELETE SLOT (Nutritionist)
# ─────────────────────────────────────────────
class DeleteSlotView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        slot = get_object_or_404(
            AvailabilitySlot,
            id=pk,
            nutritionist=request.user
        )

        if slot.is_booked:
            return Response(
                {"detail": "Cannot delete a booked slot"},
                status=status.HTTP_400_BAD_REQUEST
            )

        slot.delete()
        return Response({"detail": "Slot deleted"})


# ─────────────────────────────────────────────
# NUTRITIONIST: MY SLOTS (with filters)
# ─────────────────────────────────────────────
class NutritionistMySlotsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        search = request.query_params.get("search")
        date = request.query_params.get("date")
        slot_status = request.query_params.get("status")  # booked / unbooked
        slot_type = request.query_params.get("slot_type")  # VIRTUAL / IN_PERSON / BOTH
        time_horizon = request.query_params.get("time_horizon") or request.query_params.get("period")  # upcoming / past / all

        today = localdate()
        now_time = timezone.localtime().time()

        profile = getattr(request.user, "nutritionist_profile", None)

        base_qs = AvailabilitySlot.objects.filter(nutritionist=request.user)

        # Global summary counts for the nutritionist (fast aggregated counts)
        total_available = base_qs.filter(is_booked=False).count()
        total_booked = base_qs.filter(is_booked=True).count()
        upcoming_count = base_qs.filter(
            Q(date__gt=today) | Q(date=today, end_time__gte=now_time)
        ).count()
        past_count = base_qs.filter(
            Q(date__lt=today) | Q(date=today, end_time__lt=now_time)
        ).count()

        qs = (
            base_qs
            .select_related(
                "nutritionist",
                "nutritionist__nutritionist_profile",
            )
            .prefetch_related(
                "appointments",
                "appointments__patient",
                "appointments__feedbacks",
                "appointments__feedbacks__given_by",
            )
        )

        # 🔍 Search by patient name or email
        if search:
            qs = qs.filter(
                Q(appointments__patient__full_name__icontains=search) |
                Q(appointments__patient__email__icontains=search)
            ).distinct()

        # 📅 Filter by date
        if date:
            parsed_date = parse_date(date)
            if parsed_date:
                qs = qs.filter(date=parsed_date)

        # 🏷️ Filter by slot type
        if slot_type:
            qs = qs.filter(slot_type=slot_type)

        # 📌 Filter by status
        if slot_status == "booked":
            qs = qs.filter(is_booked=True)
        elif slot_status == "unbooked":
            qs = qs.filter(is_booked=False)

        # ⏳ Filter by Upcoming / Past / All
        if time_horizon == "upcoming":
            qs = qs.filter(
                Q(date__gt=today) |
                Q(date=today, end_time__gte=now_time)
            ).order_by("date", "start_time")
        elif time_horizon == "past":
            qs = qs.filter(
                Q(date__lt=today) |
                Q(date=today, end_time__lt=now_time)
            ).order_by("-date", "-start_time")
        else:
            qs = qs.order_by("date", "start_time")

        # Single DB query evaluation
        slot_list = list(qs)
        unbooked_list = [s for s in slot_list if not s.is_booked]
        booked_list = [s for s in slot_list if s.is_booked]

        serializer_context = {
            "request": request,
            "nutritionist_profile": profile,
        }

        return Response({
            "unbooked_slots": NutritionistSlotSerializer(
                unbooked_list, many=True, context=serializer_context
            ).data,
            "booked_slots": NutritionistSlotSerializer(
                booked_list, many=True, context=serializer_context
            ).data,
            "summary": {
                "total_available": total_available,
                "total_booked": total_booked,
                "upcoming_count": upcoming_count,
                "past_count": past_count,
                "total_count": total_available + total_booked,
            }
        })
    
class SubmitFeedbackView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, appointment_id):
        appointment = get_object_or_404(Appointment, id=appointment_id)

        serializer = AppointmentFeedbackSerializer(
            data={
                **request.data,
                "given_by": request.user.id,
                "role": "PATIENT",
                "appointment": appointment.id
            },
            context={"request": request}
        )

        if serializer.is_valid():
            serializer.save(appointment=appointment)
            return Response({"message": "Feedback submitted"}, status=201)

        return Response(serializer.errors, status=400)


# ─────────────────────────────────────────────
# APPOINTMENT DETAIL (Patient & Nutritionist)
# ─────────────────────────────────────────────
class AppointmentDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        appointment = get_object_or_404(
            Appointment.objects.select_related(
                "patient",
                "nutritionist",
                "nutritionist__nutritionist_profile",
                "slot",
            ).prefetch_related(
                "feedbacks",
                "feedbacks__given_by",
            ),
            id=pk
        )

        # Allow access only to the patient, nutritionist, or staff
        if (
            appointment.patient != request.user
            and appointment.nutritionist != request.user
            and not request.user.is_staff
        ):
            return Response(
                {"detail": "You do not have permission to view this appointment."},
                status=status.HTTP_403_FORBIDDEN
            )

        return Response(AppointmentDetailSerializer(appointment).data)


# ─────────────────────────────────────────────
# APPOINTMENT NOTES & INSTRUCTIONS UPDATE (Nutritionist)
# ─────────────────────────────────────────────
class AppointmentNotesUpdateView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        appointment = get_object_or_404(Appointment, id=pk)

        # Allow only the assigned nutritionist or staff to update clinical notes
        if appointment.nutritionist != request.user and not request.user.is_staff:
            return Response(
                {"detail": "Only the assigned nutritionist can update appointment notes."},
                status=status.HTTP_403_FORBIDDEN
            )

        serializer = AppointmentNotesUpdateSerializer(
            appointment,
            data=request.data,
            partial=True
        )
        if serializer.is_valid():
            serializer.save()
            return Response(
                AppointmentDetailSerializer(appointment).data,
                status=status.HTTP_200_OK
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────
# PATIENT APPOINTMENT HISTORY (For Nutritionist / Admin)
# ─────────────────────────────────────────────
class PatientAppointmentHistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, patient_id):
        patient = get_object_or_404(User, id=patient_id)

        # Nutritionists and Staff can view appointments of the patient
        # Patient can also view their own
        if (
            request.user.role != "nutritionist"
            and not request.user.is_staff
            and request.user.id != patient.id
        ):
            return Response(
                {"detail": "Permission denied to view this patient's appointments."},
                status=status.HTTP_403_FORBIDDEN
            )

        appointments = Appointment.objects.filter(
            patient=patient
        ).select_related(
            "nutritionist",
            "nutritionist__nutritionist_profile",
            "slot"
        ).prefetch_related(
            "feedbacks",
            "feedbacks__given_by"
        ).order_by("-slot__date", "-slot__start_time")

        return Response(AppointmentListSerializer(appointments, many=True).data)


# ─────────────────────────────────────────────
# MARK IN-PERSON APPOINTMENT AS PAID AT CLINIC
# ─────────────────────────────────────────────
class MarkAppointmentPaidView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            appointment = Appointment.objects.select_related(
                "nutritionist", "patient"
            ).get(id=pk)
        except Appointment.DoesNotExist:
            return Response({"detail": "Appointment not found."}, status=status.HTTP_404_NOT_FOUND)

        # Only attending nutritionist or staff can mark as paid at clinic
        if request.user != appointment.nutritionist and not request.user.is_staff:
            return Response(
                {"detail": "Only the attending nutritionist can mark payment received at clinic."},
                status=status.HTTP_403_FORBIDDEN
            )

        if appointment.payment_status == "PAID":
            return Response({
                "detail": "Appointment is already marked as paid.",
                "payment_status": "PAID",
                "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data
            }, status=status.HTTP_200_OK)

        appointment.payment_status = "PAID"
        appointment.payout_status = "NOT_APPLICABLE"  # Cash collected directly by nutritionist
        appointment.save(update_fields=["payment_status", "payout_status"])

        return Response({
            "detail": f"Payment of ₹{appointment.fee_amount} marked as collected at clinic.",
            "payment_status": "PAID",
            "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data
        }, status=status.HTTP_200_OK)


# ─────────────────────────────────────────────
# 1. EXPERT SETS PRICE FOR VARIABLE CASE APPOINTMENT
# ─────────────────────────────────────────────
class SetAppointmentPriceView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            appointment = Appointment.objects.select_related("nutritionist", "patient", "slot").get(id=pk)
        except Appointment.DoesNotExist:
            return Response({"detail": "Appointment not found."}, status=status.HTTP_404_NOT_FOUND)

        if request.user != appointment.nutritionist and not request.user.is_staff:
            return Response({"detail": "Only the assigned expert can quote the consultation price."}, status=status.HTTP_403_FORBIDDEN)

        if appointment.status != "PENDING_REVIEW":
            return Response({"detail": f"Cannot set price for appointment in '{appointment.status}' state."}, status=status.HTTP_400_BAD_REQUEST)

        price = request.data.get("price")
        if price is None:
            price = request.data.get("fee_amount")
        if price is None:
            return Response({"detail": "Price is required."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            price_val = float(price)
            if price_val < 0:
                raise ValueError()
        except (ValueError, TypeError):
            return Response({"detail": "Please provide a valid price (₹0 or greater)."}, status=status.HTTP_400_BAD_REQUEST)

        quote_note = str(request.data.get("quote_note") or request.data.get("note") or "").strip()

        appointment.fee_amount = price_val
        appointment.status = "AWAITING_PAYMENT"
        appointment.price_quoted_at = timezone.now()
        appointment.nutritionist_quote_note = quote_note
        appointment.save(update_fields=["fee_amount", "status", "price_quoted_at", "nutritionist_quote_note"])

        # Dispatch In-App notification, real-time WebSocket, and Gmail email to patient
        try:
            from .notification_utils import notify_fee_quoted
            notify_fee_quoted(appointment)
        except Exception as e:
            print(f"⚠️ Failed to dispatch fee quote notification: {e}")

        return Response({
            "detail": f"Quote of ₹{price_val} sent to patient successfully.",
            "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data
        }, status=status.HTTP_200_OK)


# ─────────────────────────────────────────────
# 2. EXPERT DECLINES VARIABLE CASE APPOINTMENT
# ─────────────────────────────────────────────
class DeclineAppointmentCaseView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            appointment = Appointment.objects.select_related("nutritionist", "patient", "slot").get(id=pk)
        except Appointment.DoesNotExist:
            return Response({"detail": "Appointment not found."}, status=status.HTTP_404_NOT_FOUND)

        if request.user != appointment.nutritionist and not request.user.is_staff:
            return Response({"detail": "Only the assigned expert can decline this case."}, status=status.HTTP_403_FORBIDDEN)

        if appointment.status not in ("PENDING_REVIEW", "AWAITING_PAYMENT"):
            return Response({"detail": f"Cannot decline appointment in '{appointment.status}' state."}, status=status.HTTP_400_BAD_REQUEST)

        reason = str(request.data.get("reason", "Declined by practitioner")).strip()
        appointment.status = "DECLINED"
        appointment.cancellation_reason = reason
        appointment.save(update_fields=["status", "cancellation_reason"])

        if appointment.slot:
            appointment.slot.is_booked = False
            appointment.slot.save(update_fields=["is_booked"])

        # Dispatch In-App notification, real-time WebSocket, and Gmail email to patient
        try:
            from .notification_utils import notify_case_declined
            notify_case_declined(appointment)
        except Exception as e:
            print(f"⚠️ Failed to dispatch case declined notification: {e}")

        return Response({
            "detail": "Case request declined.",
            "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data
        }, status=status.HTTP_200_OK)


# ─────────────────────────────────────────────
# 3. PATIENT CONFIRMS PAYMENT FOR QUOTED APPOINTMENT
# ─────────────────────────────────────────────
class ConfirmQuotedPaymentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            appointment = Appointment.objects.select_related("nutritionist", "patient", "slot").get(id=pk)
        except Appointment.DoesNotExist:
            return Response({"detail": "Appointment not found."}, status=status.HTTP_404_NOT_FOUND)

        if request.user != appointment.patient and not request.user.is_staff:
            return Response({"detail": "Only the patient can confirm payment for this appointment."}, status=status.HTTP_403_FORBIDDEN)

        if appointment.status != "AWAITING_PAYMENT":
            if appointment.status == "CONFIRMED" and appointment.payment_status == "PAID":
                return Response({
                    "detail": "Appointment is already confirmed.",
                    "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data
                }, status=status.HTTP_200_OK)
            return Response({"detail": f"Appointment is not awaiting payment (status: {appointment.status})."}, status=status.HTTP_400_BAD_REQUEST)

        # Generate Zoom meeting if virtual
        meeting_link = appointment.meeting_link
        if appointment.appointment_type == "VIRTUAL" and not meeting_link:
            try:
                from appointments.zoom_service import create_zoom_meeting
                st_time = appointment.slot_start_time or (appointment.slot.start_time if appointment.slot else None)
                end_time = appointment.slot_end_time or (appointment.slot.end_time if appointment.slot else None)
                s_date = appointment.slot_date or (appointment.slot.date if appointment.slot else None)

                if st_time and s_date:
                    appointment_start = timezone.make_aware(datetime.combine(s_date, st_time))
                    duration = 30
                    if end_time:
                        duration = int((datetime.combine(s_date, end_time) - datetime.combine(s_date, st_time)).total_seconds() / 60)

                    from nutritionist.utils import get_patient_facing_nutritionist_name
                    patient_name = getattr(appointment.patient, "full_name", "") or getattr(appointment.patient, "email", "Patient")
                    nutritionist_name = get_patient_facing_nutritionist_name(appointment.nutritionist)

                    zoom_response = create_zoom_meeting(
                        topic=f"Consultation: {patient_name} with {nutritionist_name}",
                        start_time_str=appointment_start.isoformat(),
                        duration=duration
                    )
                    meeting_link = zoom_response.get("join_url")
            except Exception as e:
                print(f"⚠️ Zoom link generation error: {e}")
                meeting_link = f"https://zoom.us/j/trackintake-{appointment.id}"

        pay_at_clinic = bool(request.data.get("pay_at_clinic", False))

        if pay_at_clinic:
            nutri_profile = getattr(appointment.nutritionist, "nutritionist_profile", None)
            offline_req = True
            if nutri_profile:
                if nutri_profile.pending_offline_payment_required is not None:
                    offline_req = nutri_profile.pending_offline_payment_required
                else:
                    offline_req = getattr(nutri_profile, "offline_payment_required", True)

            if appointment.appointment_type != "IN_PERSON" or offline_req:
                return Response(
                    {"detail": "Pay at clinic is only permitted for eligible in-person consultations."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            appointment.payment_status = "UNPAID"
            appointment.status = "CONFIRMED"
        else:
            appointment.payment_status = "PAID"
            appointment.payout_status = "PENDING"
            from nutritionist.models import InHousePricingConfig, NutritionistProfile
            _cfg = InHousePricingConfig.objects.first()
            _prof = NutritionistProfile.objects.filter(user=appointment.nutritionist).first()
            if _prof and _prof.custom_commission_percent is not None:
                _comm_rate = float(_prof.custom_commission_percent)
            elif _prof and getattr(_prof, 'nutritionist_type', '').lower() == 'expert':
                _comm_rate = float(_cfg.expert_commission_percent) if _cfg and getattr(_cfg, 'expert_commission_percent', None) is not None else 5.0
            else:
                _comm_rate = float(_cfg.platform_commission_percent) if _cfg and _cfg.platform_commission_percent is not None else 5.0
            _fee = float(appointment.fee_amount or 0.0)
            _comm_amt = round(_fee * (_comm_rate / 100.0), 2)
            appointment.commission_rate = _comm_rate
            appointment.commission_amount = _comm_amt
            appointment.payout_amount = max(0.00, round(_fee - _comm_amt, 2))
            appointment.status = "CONFIRMED"

        if meeting_link:
            appointment.meeting_link = meeting_link
        appointment.save()

        # Ensure patient assignment exists so the expert can review patient logs & clinical history
        try:
            from nutritionist.models import PatientAssignment
            PatientAssignment.objects.get_or_create(
                patient=appointment.patient,
                nutritionist=appointment.nutritionist
            )
        except Exception as e:
            print(f"⚠️ PatientAssignment creation note: {e}")

        # Create reminders
        try:
            s_date = appointment.slot_date or (appointment.slot.date if appointment.slot else None)
            st_time = appointment.slot_start_time or (appointment.slot.start_time if appointment.slot else None)
            if s_date and st_time:
                appointment_start = timezone.make_aware(datetime.combine(s_date, st_time))
                from .models import AppointmentReminder
                AppointmentReminder.objects.bulk_create([
                    AppointmentReminder(
                        appointment=appointment,
                        remind_at=appointment_start - timedelta(hours=24),
                        reminder_type="24H"
                    ),
                    AppointmentReminder(
                        appointment=appointment,
                        remind_at=appointment_start - timedelta(hours=2),
                        reminder_type="2H"
                    )
                ])
        except Exception:
            pass

        # Dispatch In-App notification, real-time WebSocket, and booking confirmation emails
        try:
            from .notification_utils import notify_appointment_booked_or_confirmed
            notify_appointment_booked_or_confirmed(appointment)
        except Exception as e:
            print(f"⚠️ Failed to dispatch booking confirmation notification: {e}")

        return Response({
            "detail": "Payment confirmed! Appointment is now scheduled.",
            "appointment": AppointmentDetailSerializer(appointment, context={"request": request}).data
        }, status=status.HTTP_200_OK)


# ─────────────────────────────────────────────
# 4. APPOINTMENT NOTIFICATIONS (Persistent In-App + Bell Icon)
# ─────────────────────────────────────────────
class AppointmentNotificationListView(APIView):
    """
    Returns the persistent appointment notifications for the logged-in user (patient or nutritionist),
    ordered chronologically (newest first), along with the unread count.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        notifications = AppointmentNotification.objects.filter(
            recipient=user
        ).select_related("appointment").order_by("-created_at")[:50]

        unread_count = AppointmentNotification.objects.filter(
            recipient=user,
            is_read=False
        ).count()

        serializer = AppointmentNotificationSerializer(notifications, many=True)
        return Response({
            "unread_count": unread_count,
            "notifications": serializer.data,
        }, status=status.HTTP_200_OK)


class MarkAppointmentNotificationReadView(APIView):
    """
    Marks persistent appointment notifications as read.
    Accepts optional notification_id to mark a specific one, or marks all recipient notifications read.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        notification_id = request.data.get("notification_id")

        if notification_id:
            AppointmentNotification.objects.filter(
                id=notification_id,
                recipient=user
            ).update(is_read=True)
        else:
            AppointmentNotification.objects.filter(
                recipient=user,
                is_read=False
            ).update(is_read=True)

        unread_count = AppointmentNotification.objects.filter(
            recipient=user,
            is_read=False
        ).count()

        return Response({
            "detail": "Notifications marked as read.",
            "unread_count": unread_count,
        }, status=status.HTTP_200_OK)
