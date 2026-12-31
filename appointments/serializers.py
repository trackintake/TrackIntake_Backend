import uuid
from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from django.core.exceptions import ObjectDoesNotExist
from .models import Appointment, AvailabilitySlot
from rest_framework.generics import ListAPIView
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from datetime import datetime, timedelta
from .models import AppointmentReminder, AppointmentFeedback, AppointmentNotification
from nutritionist.models import PatientAssignment, NutritionistProfile
from subscriptions.services import consume_consultation, has_consultation_quota
from appointments.zoom_service import create_zoom_meeting
from .email_utils import send_booking_confirmation_emails
User = get_user_model()


class FeedbackDisplaySerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source="given_by.full_name")

    class Meta:
        model = AppointmentFeedback
        fields = ["user_name", "role", "rating", "comment", "created_at"]

# ---------- Slots ----------
class AvailabilitySlotSerializer(serializers.ModelSerializer):
    online_price = serializers.SerializerMethodField()
    offline_price = serializers.SerializerMethodField()
    offline_payment_required = serializers.SerializerMethodField()
    offline_location = serializers.SerializerMethodField()
    price = serializers.SerializerMethodField()

    class Meta:
        model = AvailabilitySlot
        fields = [
            'id', 'date', 'start_time', 'end_time', 'slot_type', 'pricing_mode', 'is_booked',
            'online_price', 'offline_price', 'offline_payment_required', 'offline_location', 'price'
        ]

    def _get_profile(self, obj):
        profile = self.context.get("nutritionist_profile")
        if profile is not None:
            return profile
        return getattr(obj.nutritionist, "nutritionist_profile", None)

    def get_online_price(self, obj):
        profile = self._get_profile(obj)
        if not profile:
            return 0.0
        from nutritionist.models import get_effective_consultation_prices
        eff_online, _ = get_effective_consultation_prices(profile)
        return eff_online

    def get_offline_price(self, obj):
        profile = self._get_profile(obj)
        if not profile:
            return 0.0
        from nutritionist.models import get_effective_consultation_prices
        _, eff_offline = get_effective_consultation_prices(profile)
        return eff_offline

    def get_offline_payment_required(self, obj):
        profile = self._get_profile(obj)
        if not profile:
            return True
        return profile.offline_payment_required

    def get_nutritionist_name(self, obj):
        request = self.context.get("request")
        viewer_role = getattr(getattr(request, "user", None), "role", None) if request else None
        if viewer_role == "user":
            from nutritionist.utils import get_patient_facing_nutritionist_name
            return get_patient_facing_nutritionist_name(obj.nutritionist)
        return getattr(obj.nutritionist, "full_name", "") or getattr(obj.nutritionist, "email", "") or "Nutritionist"

    def get_nutritionist_email(self, obj):
        request = self.context.get("request")
        viewer_role = getattr(getattr(request, "user", None), "role", None) if request else None
        if viewer_role == "user":
            from nutritionist.utils import is_inhouse_nutritionist
            if is_inhouse_nutritionist(obj.nutritionist):
                return ""
        return getattr(obj.nutritionist, "email", "") or ""

    def get_offline_location(self, obj):
        profile = self._get_profile(obj)
        return profile.offline_location if profile else ""

    def get_price(self, obj):
        if getattr(obj, "pricing_mode", "FIXED") == "VARIABLE":
            return 0.0
        profile = self._get_profile(obj)
        if not profile:
            return 0.0
        from nutritionist.models import get_effective_consultation_prices
        eff_online, eff_offline = get_effective_consultation_prices(profile)
        if obj.slot_type == "IN_PERSON":
            return eff_offline
        return eff_online


class AvailabilitySlotCreateSerializer(serializers.ModelSerializer):
    slot_type = serializers.ChoiceField(
        choices=AvailabilitySlot.SLOT_TYPE,
        default="BOTH",
        required=False,
    )
    pricing_mode = serializers.ChoiceField(
        choices=AvailabilitySlot.PRICING_MODE,
        default="FIXED",
        required=False,
    )

    class Meta:
        model = AvailabilitySlot
        fields = ['date', 'start_time', 'end_time', 'slot_type', 'pricing_mode']

    def validate(self, data):
        date = data.get("date")
        start_time = data.get("start_time")
        today = timezone.localdate()
        now_time = timezone.localtime().time()

        if date < today:
            raise serializers.ValidationError({"date": "Cannot create availability slots for past dates."})
        if date == today and start_time and start_time < now_time:
            raise serializers.ValidationError({"start_time": "Cannot create availability slots for past time slots today."})
        return data


class AppointmentCreateSerializer(serializers.Serializer):
    slot_id = serializers.IntegerField()
    appointment_category = serializers.ChoiceField(
        choices=["IN_HOUSE", "EXPERT"]
    )
    appointment_type = serializers.ChoiceField(
        choices=["IN_PERSON", "VIRTUAL"],
        default="VIRTUAL",
        required=False
    )
    expert_id = serializers.IntegerField(
        required=False,
        allow_null=True
    )
    patient_case_summary = serializers.CharField(
        required=False,
        allow_blank=True,
        default=""
    )
    patient_medical_conditions = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        default=list
    )

    def validate(self, data):
        request = self.context["request"]
        user = request.user

        try:
            slot = AvailabilitySlot.objects.select_related(
                "nutritionist", "nutritionist__nutritionist_profile"
            ).get(id=data["slot_id"])
        except AvailabilitySlot.DoesNotExist:
            raise serializers.ValidationError("Invalid slot")

        if slot.is_booked:
            raise serializers.ValidationError("Slot already booked")

        # 🔒 Check slot type compatibility
        if slot.slot_type != "BOTH" and slot.slot_type != data["appointment_type"]:
            type_label = "In-Clinic" if slot.slot_type == "IN_PERSON" else "Virtual"
            raise serializers.ValidationError(
                f"This slot is reserved for {type_label} appointments."
            )

        # 🔒 IN-HOUSE FLOW (AUTO-ASSIGN ON BOOKING, SUPPORTING MULTIPLE DOCTORS)
        if data["appointment_category"] == "IN_HOUSE":
            PatientAssignment.objects.get_or_create(
                patient=user,
                nutritionist=slot.nutritionist,
            )

            # 🚫 Ignore any expert_id sent from frontend
            data["expert_id"] = None

        # 🔒 EXPERT FLOW
        if data["appointment_category"] == "EXPERT":
            if not data.get("expert_id"):
                raise serializers.ValidationError(
                    "Expert must be selected for expert appointment"
                )

        data["slot"] = slot
        return data

    def create(self, validated_data):
        user = self.context["request"].user
        slot = validated_data["slot"]
        category = validated_data["appointment_category"]
        appointment_type = validated_data.get("appointment_type", "VIRTUAL")
        consult_type = "inhouse" if category == "IN_HOUSE" else "expert"

        nutri_profile = getattr(slot.nutritionist, "nutritionist_profile", None)

        # Determine real price from nutritionist profile (respecting enforced platform fixed rates)
        real_price = 0.0
        if nutri_profile:
            from nutritionist.models import get_effective_consultation_prices
            eff_online, eff_offline = get_effective_consultation_prices(nutri_profile)
            if appointment_type == "IN_PERSON":
                real_price = eff_offline
            else:
                real_price = eff_online

        # Determine offline payment policy
        offline_payment_required = True
        if nutri_profile:
            offline_payment_required = getattr(nutri_profile, "offline_payment_required", True)

        # Check if offline payment is allowed later (at clinic / cash)
        is_offline_pay_later = (appointment_type == "IN_PERSON" and not offline_payment_required)

        consumed_quota, subscription = has_consultation_quota(user, consult_type)

        if not subscription or not subscription.plan or not subscription.plan.appointment_allowed:
            raise PermissionDenied(
                "Appointments are not included in your current subscription plan. Please upgrade your plan to book appointments."
            )

        is_variable_slot = (getattr(slot, "pricing_mode", "FIXED") == "VARIABLE" and category == "EXPERT")

        from subscriptions.models import Payment
        has_paid_slot_payment = False
        if not is_variable_slot and not consumed_quota and not is_offline_pay_later and real_price > 0:
            has_paid_slot_payment = Payment.objects.filter(
                user=user,
                payment_type="consultation_fee",
                status="success",
                is_consumed=False,
            ).exists()

        # If user does NOT have quota, has NOT paid per-slot, AND upfront payment IS required:
        if not is_variable_slot and not consumed_quota and not has_paid_slot_payment and not is_offline_pay_later and real_price > 0:
            raise serializers.ValidationError({
                "consultation_required": True,
                "consult_type": consult_type,
                "price": real_price,
                "appointment_type": appointment_type,
                "offline_payment_required": offline_payment_required,
                "message": f"Payment of ₹{real_price} is required to book this {appointment_type.lower()} consultation."
            })

        with transaction.atomic():
            slot = AvailabilitySlot.objects.select_for_update().get(id=slot.id)

            if slot.is_booked:
                raise serializers.ValidationError("Slot already booked")

            slot.is_booked = True
            slot.save()

            if category == "IN_HOUSE":
                assignment = PatientAssignment.objects.select_related(
                    "nutritionist", "nutritionist__nutritionist_profile"
                ).filter(
                    patient=user,
                    nutritionist__nutritionist_profile__nutritionist_type=NutritionistProfile.NutritionistType.INHOUSE
                ).first()

                if not assignment:
                    assignment = PatientAssignment.objects.select_related(
                        "nutritionist", "nutritionist__nutritionist_profile"
                    ).filter(patient=user).exclude(
                        nutritionist__nutritionist_profile__nutritionist_type=NutritionistProfile.NutritionistType.EXPERT
                    ).first()

                if assignment:
                    nutritionist = assignment.nutritionist
                else:
                    nutritionist = slot.nutritionist

                selected_expert = None
                assigned_by = "SYSTEM"
            else:
                nutritionist = User.objects.get(
                    id=validated_data["expert_id"]
                )
                selected_expert = nutritionist
                assigned_by = "USER"

            meeting_link = None

            # 🔥 ZOOM INTEGRATION (Virtual Consultation Link Generated at Booking Time for instant slots)
            if not is_variable_slot and appointment_type == "VIRTUAL":
                try:
                    appointment_start = timezone.make_aware(
                        datetime.combine(slot.date, slot.start_time)
                    )

                    duration = int(
                        (datetime.combine(slot.date, slot.end_time) -
                        datetime.combine(slot.date, slot.start_time)
                        ).total_seconds() / 60
                    )

                    from nutritionist.utils import get_patient_facing_nutritionist_name
                    patient_name = getattr(user, "full_name", "") or getattr(user, "email", "Patient")
                    nutritionist_name = get_patient_facing_nutritionist_name(nutritionist)

                    zoom_response = create_zoom_meeting(
                        topic=f"Consultation: {patient_name} with {nutritionist_name}",
                        start_time_str=appointment_start.isoformat(),
                        duration=duration
                    )

                    meeting_link = zoom_response.get("join_url")
                except Exception as e:
                    print(f"⚠️ Zoom link generation error: {e}")
                    meeting_link = f"https://zoom.us/j/trackintake-{slot.id}"

            # Calculate financial parameters based on slot type with platform commission
            from nutritionist.models import InHousePricingConfig
            config = InHousePricingConfig.objects.first()
            prof = NutritionistProfile.objects.filter(user=slot.nutritionist).first()
            if prof and prof.custom_commission_percent is not None:
                current_comm_rate = float(prof.custom_commission_percent)
            elif prof and getattr(prof, 'nutritionist_type', '').lower() == 'expert':
                current_comm_rate = float(config.expert_commission_percent) if config and getattr(config, 'expert_commission_percent', None) is not None else 5.0
            else:
                current_comm_rate = float(config.platform_commission_percent) if config and config.platform_commission_percent is not None else 5.0

            if is_variable_slot:
                fee_amount = 0.00
                commission_rate = current_comm_rate
                commission_amount = 0.00
                payout_amount = 0.00
                payment_status = "UNPAID"
                payout_status = "NOT_APPLICABLE"
                appointment_status = "PENDING_REVIEW"
            else:
                from subscriptions.models import Payment
                paid_slot_payment = (
                    Payment.objects.select_for_update()
                    .filter(
                        user=user,
                        payment_type="consultation_fee",
                        status="success",
                        is_consumed=False,
                        slot_id=slot.id,
                    )
                    .order_by("-created_at")
                    .first()
                )
                if not paid_slot_payment:
                    paid_slot_payment = (
                        Payment.objects.select_for_update()
                        .filter(
                            user=user,
                            payment_type="consultation_fee",
                            status="success",
                            is_consumed=False,
                        )
                        .order_by("-created_at")
                        .first()
                    )

                appointment_status = "CONFIRMED"
                commission_rate = current_comm_rate

                if is_offline_pay_later and not consumed_quota:
                    # In-Person where patient pays cash/card directly at the clinic to nutritionist
                    fee_amount = real_price
                    payment_status = "UNPAID"
                    payout_status = "NOT_APPLICABLE"
                    payout_amount = 0.00
                    commission_amount = 0.00
                elif consumed_quota and not paid_slot_payment:
                    # Covered by active subscription plan quota / unlimited consultations (₹0 paid on slot)
                    fee_amount = 0.00
                    commission_amount = 0.00
                    payout_amount = 0.00
                    payment_status = "PAID"
                    payout_status = "NOT_APPLICABLE"
                else:
                    # Patient paid per-slot via Razorpay (or zero-fee slot)
                    if paid_slot_payment:
                        paid_slot_payment.is_consumed = True
                        paid_slot_payment.slot_id = slot.id
                        paid_slot_payment.save(update_fields=["is_consumed", "slot_id"])
                        fee_amount = float(paid_slot_payment.amount) if paid_slot_payment.amount and paid_slot_payment.amount > 0 else real_price
                    else:
                        fee_amount = real_price

                    commission_amount = round(fee_amount * (commission_rate / 100.0), 2)
                    payout_amount = max(0.00, round(fee_amount - commission_amount, 2))
                    payment_status = "PAID"
                    payout_status = "PENDING" if fee_amount > 0 else "NOT_APPLICABLE"

            # ✅ CREATE APPOINTMENT WITH LINK & SNAPSHOTS
            appointment = Appointment.objects.create(
                patient=user,
                nutritionist=nutritionist,
                selected_expert=selected_expert,
                slot=slot,
                slot_date=slot.date,
                slot_start_time=slot.start_time,
                slot_end_time=slot.end_time,
                appointment_category=category,
                appointment_type=appointment_type,
                assigned_by=assigned_by,
                meeting_link=meeting_link,
                fee_amount=fee_amount,
                payment_status=payment_status,
                payout_status=payout_status,
                payout_amount=payout_amount,
                commission_rate=commission_rate,
                commission_amount=commission_amount,
                status=appointment_status,
                pricing_mode="VARIABLE" if is_variable_slot else "FIXED",
                patient_case_summary=validated_data.get("patient_case_summary", ""),
                patient_medical_conditions=validated_data.get("patient_medical_conditions", []),
            )

            if not is_variable_slot:
                if consumed_quota:
                    consume_consultation(user=user, consult_type=consult_type)

                appointment_start = timezone.make_aware(
                    datetime.combine(slot.date, slot.start_time)
                )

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

                # Ensure patient assignment exists so the expert can review logs and manage diet
                if category == "EXPERT" and selected_expert:
                    try:
                        PatientAssignment.objects.get_or_create(
                            patient=user,
                            nutritionist=selected_expert
                        )
                    except Exception as e:
                        print(f"⚠️ PatientAssignment creation note: {e}")

            # 📧 Dispatch unified In-App DB record, real-time WebSocket Channels event, and Gmail confirmation
            try:
                from .notification_utils import notify_appointment_booked_or_confirmed
                transaction.on_commit(lambda: notify_appointment_booked_or_confirmed(appointment))
            except Exception as e:
                print(f"⚠️ Failed to dispatch appointment notifications: {e}")

        return appointment


class AppointmentFeedbackSerializer(serializers.ModelSerializer):
    class Meta:
        model = AppointmentFeedback
        fields = ["id", "appointment", "rating", "comment", "created_at"]
        read_only_fields = ["id", "created_at"]

    def create(self, validated_data):
        request = self.context["request"]
        user = request.user
        appointment = validated_data["appointment"]

        # 🔒 SECURITY CHECK
        if user != appointment.patient and user != appointment.nutritionist:
            raise serializers.ValidationError("Not allowed")

        role = "PATIENT" if user == appointment.patient else "NUTRITIONIST"

        return AppointmentFeedback.objects.create(
            given_by=user,
            role=role,
            **validated_data
        )


class NutritionistSlotSerializer(serializers.ModelSerializer):
    patient = serializers.SerializerMethodField()
    appointment = serializers.SerializerMethodField()
    online_price = serializers.SerializerMethodField()
    offline_price = serializers.SerializerMethodField()
    offline_payment_required = serializers.SerializerMethodField()
    price = serializers.SerializerMethodField()

    class Meta:
        model = AvailabilitySlot
        fields = [
            "id",
            "date",
            "start_time",
            "end_time",
            "slot_type",
            "pricing_mode",
            "is_booked",
            "patient",
            "appointment",
            "online_price",
            "offline_price",
            "offline_payment_required",
            "price",
        ]

    def get_patient(self, obj):
        appt = getattr(obj, "appointment", None)
        if obj.is_booked and appt and appt.patient:
            p = appt.patient
            profile = getattr(p, "userprofile", None) or getattr(p, "user_profile", None) or getattr(p, "profile", None)
            return {
                "id": p.id,
                "name": p.full_name or p.username,
                "email": p.email,
                "phone": getattr(profile, "mobile_number", None) or getattr(profile, "phone_number", None) or getattr(p, "phone_number", "") or "",
                "gender": getattr(profile, "gender", "") or "",
                "goal": getattr(profile, "goal", "") or getattr(profile, "health_goal", "") or "",
            }
        return None

    def get_appointment(self, obj):
        appt = getattr(obj, "appointment", None)
        if obj.is_booked and appt:
            feedbacks = FeedbackDisplaySerializer(appt.feedbacks.all(), many=True).data
            return {
                "id": appt.id,
                "status": appt.status,
                "type": appt.appointment_type,
                "category": appt.appointment_category,
                "assigned_by": appt.assigned_by,
                "meeting_link": appt.meeting_link,
                "notes": getattr(appt, "notes", ""),
                "instructions": getattr(appt, "instructions", ""),
                "feedbacks": feedbacks,
                "pricing_mode": getattr(appt, "pricing_mode", "FIXED"),
                "patient_case_summary": getattr(appt, "patient_case_summary", "") or "",
                "patient_medical_conditions": getattr(appt, "patient_medical_conditions", []) or [],
                "fee_amount": float(appt.fee_amount) if appt.fee_amount is not None else 0.0,
                "payment_status": appt.payment_status,
                "nutritionist_quote_note": getattr(appt, "nutritionist_quote_note", "") or "",
            }
        return None

    def _get_profile(self, obj):
        profile = self.context.get("nutritionist_profile")
        if profile is not None:
            return profile
        return getattr(obj.nutritionist, "nutritionist_profile", None)

    def get_online_price(self, obj):
        profile = self._get_profile(obj)
        return float(profile.online_price) if profile and profile.online_price is not None else 0.0

    def get_offline_price(self, obj):
        profile = self._get_profile(obj)
        return float(profile.offline_price) if profile and profile.offline_price is not None else 0.0

    def get_offline_payment_required(self, obj):
        profile = self._get_profile(obj)
        if not profile:
            return True
        if profile.pending_offline_payment_required is not None:
            return profile.pending_offline_payment_required
        return profile.offline_payment_required

    def get_price(self, obj):
        profile = self._get_profile(obj)
        if not profile:
            return 0.0
        if obj.slot_type == "IN_PERSON":
            return float(profile.offline_price or 0.0)
        return float(profile.online_price or 0.0)


class AppointmentListSerializer(serializers.ModelSerializer):
    slot = serializers.SerializerMethodField()
    nutritionist_name = serializers.SerializerMethodField()
    nutritionist_email = serializers.SerializerMethodField()
    patient_id = serializers.IntegerField(
        source="patient.id", read_only=True
    )
    patient_name = serializers.CharField(
        source="patient.full_name", read_only=True
    )
    patient_email = serializers.CharField(
        source="patient.email", read_only=True
    )
    offline_location = serializers.SerializerMethodField()
    online_price = serializers.SerializerMethodField()
    offline_price = serializers.SerializerMethodField()
    price = serializers.SerializerMethodField()
    offline_payment_required = serializers.SerializerMethodField()
    feedbacks = FeedbackDisplaySerializer(many=True, read_only=True)

    can_reschedule = serializers.SerializerMethodField()
    reschedule_remaining = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = Appointment
        fields = [
            "id",
            "appointment_category",
            "appointment_type",
            "status",
            "assigned_by",
            "meeting_link",
            "notes",
            "instructions",
            "follow_up_date",
            "follow_up_notes",
            "created_at",
            "patient_id",
            "patient_name",
            "patient_email",
            "nutritionist_name",
            "nutritionist_email",
            "offline_location",
            "online_price",
            "offline_price",
            "price",
            "offline_payment_required",
            "slot",
            "feedbacks",
            # Cancellation & Refund
            "cancelled_by",
            "cancelled_at",
            "cancellation_reason",
            "payment_status",
            "fee_amount",
            "refund_amount",
            "refund_notes",
            "refunded_at",
            # Case Review & Quoting
            "pricing_mode",
            "patient_case_summary",
            "patient_medical_conditions",
            "price_quoted_at",
            "nutritionist_quote_note",
            # Rescheduling
            "reschedule_count",
            "rescheduled_at",
            "can_reschedule",
            "reschedule_remaining",
            "can_cancel",
            # Payout
            "payout_status",
            "payout_amount",
        ]

    def get_slot(self, obj):
        if obj.slot:
            return AvailabilitySlotSerializer(obj.slot, context=self.context).data
        if obj.slot_date and obj.slot_start_time and obj.slot_end_time:
            return {
                "id": None,
                "date": obj.slot_date,
                "start_time": obj.slot_start_time,
                "end_time": obj.slot_end_time,
                "slot_type": obj.appointment_type,
                "is_booked": False,
                "price": float(obj.fee_amount or 0),
            }
        return None

    def get_nutritionist_name(self, obj):
        request = self.context.get("request")
        viewer_role = getattr(getattr(request, "user", None), "role", None) if request else None
        if viewer_role == "user":
            from nutritionist.utils import get_patient_facing_nutritionist_name
            return get_patient_facing_nutritionist_name(obj.nutritionist)
        return getattr(obj.nutritionist, "full_name", "") or getattr(obj.nutritionist, "email", "") or "Nutritionist"

    def get_nutritionist_email(self, obj):
        request = self.context.get("request")
        viewer_role = getattr(getattr(request, "user", None), "role", None) if request else None
        if viewer_role == "user":
            from nutritionist.utils import is_inhouse_nutritionist
            if is_inhouse_nutritionist(obj.nutritionist):
                return ""
        return getattr(obj.nutritionist, "email", "") or ""

    def get_offline_location(self, obj):
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        return profile.offline_location if profile else ""

    def get_online_price(self, obj):
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        return float(profile.online_price) if profile and profile.online_price is not None else 0.0

    def get_offline_price(self, obj):
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        return float(profile.offline_price) if profile and profile.offline_price is not None else 0.0

    def get_price(self, obj):
        if obj.fee_amount and float(obj.fee_amount) > 0:
            return float(obj.fee_amount)
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        if not profile:
            return 0.0
        if obj.appointment_type == "IN_PERSON":
            return float(profile.offline_price or 0.0)
        return float(profile.online_price or 0.0)

    def get_offline_payment_required(self, obj):
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        if not profile:
            return True
        if profile.pending_offline_payment_required is not None:
            return profile.pending_offline_payment_required
        return profile.offline_payment_required

    def _get_start_datetime(self, obj):
        d = obj.slot_date or (obj.slot.date if obj.slot else None)
        t = obj.slot_start_time or (obj.slot.start_time if obj.slot else None)
        if not d or not t:
            return None
        return timezone.make_aware(datetime.combine(d, t))

    def get_can_reschedule(self, obj):
        if obj.status == "CANCELLED":
            return False
        appt_start = self._get_start_datetime(obj)
        if not appt_start:
            return False
        now = timezone.now()
        if now >= appt_start:
            return False

        request = self.context.get("request")
        user = getattr(request, "user", None)
        # Nutritionist: unlimited, anytime before start
        if user and user == obj.nutritionist:
            return True

        # Patient: strictly >= 24h before AND reschedule_count < 2
        return (appt_start - now) >= timedelta(hours=24) and obj.reschedule_count < 2

    def get_reschedule_remaining(self, obj):
        return max(0, 2 - obj.reschedule_count)

    def get_can_cancel(self, obj):
        if obj.status == "CANCELLED":
            return False
        appt_start = self._get_start_datetime(obj)
        if not appt_start:
            return False
        return timezone.now() < appt_start


class AppointmentDetailSerializer(serializers.ModelSerializer):
    slot = serializers.SerializerMethodField()
    patient_details = serializers.SerializerMethodField()
    nutritionist_details = serializers.SerializerMethodField()
    feedbacks = FeedbackDisplaySerializer(many=True, read_only=True)
    price = serializers.SerializerMethodField()
    offline_payment_required = serializers.SerializerMethodField()

    can_reschedule = serializers.SerializerMethodField()
    reschedule_remaining = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = Appointment
        fields = [
            "id",
            "appointment_category",
            "appointment_type",
            "status",
            "assigned_by",
            "meeting_link",
            "notes",
            "instructions",
            "follow_up_date",
            "follow_up_notes",
            "created_at",
            "slot",
            "price",
            "fee_amount",
            "offline_payment_required",
            "patient_details",
            "nutritionist_details",
            "feedbacks",
            # Cancellation & Refund
            "cancelled_by",
            "cancelled_at",
            "cancellation_reason",
            "payment_status",
            "refund_amount",
            "refund_notes",
            "refunded_at",
            # Case Review & Quoting
            "pricing_mode",
            "patient_case_summary",
            "patient_medical_conditions",
            "price_quoted_at",
            "nutritionist_quote_note",
            # Rescheduling
            "reschedule_count",
            "rescheduled_at",
            "can_reschedule",
            "reschedule_remaining",
            "can_cancel",
            # Payout
            "payout_status",
            "payout_amount",
            "payout_marked_at",
            "payout_transaction_ref",
        ]

    def get_slot(self, obj):
        if obj.slot:
            return AvailabilitySlotSerializer(obj.slot, context=self.context).data
        if obj.slot_date and obj.slot_start_time and obj.slot_end_time:
            return {
                "id": None,
                "date": obj.slot_date,
                "start_time": obj.slot_start_time,
                "end_time": obj.slot_end_time,
                "slot_type": obj.appointment_type,
                "is_booked": False,
                "price": float(obj.fee_amount or 0),
            }
        return None

    def get_price(self, obj):
        if obj.fee_amount and float(obj.fee_amount) > 0:
            return float(obj.fee_amount)
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        if not profile:
            return 0.0
        if obj.appointment_type == "IN_PERSON":
            return float(profile.offline_price or 0.0)
        return float(profile.online_price or 0.0)

    def get_offline_payment_required(self, obj):
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        if not profile:
            return True
        if profile.pending_offline_payment_required is not None:
            return profile.pending_offline_payment_required
        return profile.offline_payment_required

    def _get_start_datetime(self, obj):
        d = obj.slot_date or (obj.slot.date if obj.slot else None)
        t = obj.slot_start_time or (obj.slot.start_time if obj.slot else None)
        if not d or not t:
            return None
        return timezone.make_aware(datetime.combine(d, t))

    def get_can_reschedule(self, obj):
        if obj.status == "CANCELLED":
            return False
        appt_start = self._get_start_datetime(obj)
        if not appt_start:
            return False
        now = timezone.now()
        if now >= appt_start:
            return False

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user and user == obj.nutritionist:
            return True
        return (appt_start - now) >= timedelta(hours=24) and obj.reschedule_count < 2

    def get_reschedule_remaining(self, obj):
        return max(0, 2 - obj.reschedule_count)

    def get_can_cancel(self, obj):
        if obj.status == "CANCELLED":
            return False
        appt_start = self._get_start_datetime(obj)
        if not appt_start:
            return False
        return timezone.now() < appt_start

    def get_patient_details(self, obj):
        p = obj.patient
        profile = getattr(p, "userprofile", None) or getattr(p, "user_profile", None) or getattr(p, "profile", None)

        age = None
        dob = getattr(profile, "date_of_birth", None)
        if dob:
            today = timezone.localdate()
            age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))

        height_cm = getattr(profile, "height_cm", None)
        weight_kg = getattr(profile, "weight_kg", None)
        bmi = None
        bmi_status = None
        if height_cm and weight_kg and float(height_cm) > 0:
            try:
                bmi = round(float(weight_kg) / ((float(height_cm) / 100) ** 2), 1)
                if bmi < 18.5:
                    bmi_status = "Underweight"
                elif bmi < 25.0:
                    bmi_status = "Normal Weight"
                elif bmi < 30.0:
                    bmi_status = "Overweight"
                else:
                    bmi_status = "Obese"
            except Exception:
                pass

        # Comprehensive diagnosed conditions & clinical flags
        diagnosed_conditions = []
        if getattr(profile, "is_diabetic", False): diagnosed_conditions.append("Diabetes")
        if getattr(profile, "is_hypertensive", False): diagnosed_conditions.append("Hypertension")
        if getattr(profile, "has_heart_condition", False): diagnosed_conditions.append("Heart Condition")
        if getattr(profile, "has_thyroid_disorder", False): diagnosed_conditions.append("Thyroid Disorder")
        if getattr(profile, "has_arthritis", False): diagnosed_conditions.append("Arthritis")
        if getattr(profile, "has_gastric_issues", False): diagnosed_conditions.append("Gastric / GERD / IBS")
        if getattr(profile, "is_pregnant", False): diagnosed_conditions.append("Pregnant")
        if getattr(profile, "is_breastfeeding", False): diagnosed_conditions.append("Breastfeeding")
        other_cond = getattr(profile, "other_chronic_condition", "")
        if other_cond and other_cond not in diagnosed_conditions:
            diagnosed_conditions.append(other_cond)

        return {
            "id": p.id,
            "name": p.full_name or p.username,
            "email": p.email,
            "phone": getattr(profile, "mobile_number", None) or getattr(profile, "phone_number", None) or getattr(p, "phone_number", "") or "",
            "gender": getattr(profile, "gender", "") or "",
            "age": age or getattr(profile, "age", "") or "",
            "height_cm": height_cm,
            "weight_kg": weight_kg,
            "bmi": bmi,
            "bmi_status": bmi_status,
            "activity_level": getattr(profile, "activity_level", "") or "",
            "diet_type": getattr(profile, "diet_type", "") or "",
            "goal": getattr(profile, "goal", "") or getattr(profile, "health_goal", "") or "",
            "allergies": getattr(profile, "allergies", "") or "",
            "diagnosed_conditions": diagnosed_conditions,
        }

    def get_nutritionist_details(self, obj):
        n = obj.nutritionist
        profile = getattr(n, "nutritionist_profile", None)
        from user.serializers import sanitize_json_string_list
        photo_url = profile.profile_photo.url if profile and profile.profile_photo else None
        return {
            "id": n.id,
            "name": n.full_name or n.username,
            "email": n.email,
            "professional_title": getattr(profile, "professional_title", "Clinical Nutritionist") if profile else "Clinical Nutritionist",
            "qualification": getattr(profile, "qualification", "") if profile else "",
            "years_of_experience": getattr(profile, "years_of_experience", 0) if profile else 0,
            "professional_bio": getattr(profile, "professional_bio", "") if profile else "",
            "current_organization": getattr(profile, "current_organization", "") if profile else "",
            "specializations": sanitize_json_string_list(profile.specializations) if profile else [],
            "languages_spoken": sanitize_json_string_list(profile.languages_spoken) if profile else [],
            "profile_photo": photo_url,
            "nutritionist_type": getattr(profile, "nutritionist_type", "inhouse") if profile else "inhouse",
            "offline_location": getattr(profile, "offline_location", "") if profile else "",
            "online_price": float(profile.online_price) if profile and profile.online_price is not None else 0.0,
            "offline_price": float(profile.offline_price) if profile and profile.offline_price is not None else 0.0,
        }


# ---------- Nutritionist Online Earnings & Payout Serializer ----------
class NutritionistPayoutSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.full_name", read_only=True)
    patient_email = serializers.CharField(source="patient.email", read_only=True)
    session_date = serializers.SerializerMethodField()
    session_time = serializers.SerializerMethodField()
    fee_amount = serializers.SerializerMethodField()
    commission_rate = serializers.SerializerMethodField()
    commission_amount = serializers.SerializerMethodField()
    payout_amount = serializers.SerializerMethodField()
    payout_status = serializers.SerializerMethodField()

    class Meta:
        model = Appointment
        fields = [
            "id",
            "patient_name",
            "patient_email",
            "appointment_type",
            "session_date",
            "session_time",
            "fee_amount",
            "commission_rate",
            "commission_amount",
            "payout_amount",
            "payment_status",
            "payout_status",
            "payout_marked_at",
            "payout_transaction_ref",
            "status",
            "created_at",
        ]

    def get_session_date(self, obj):
        if obj.slot_date:
            return obj.slot_date
        return obj.slot.date if obj.slot else None

    def get_session_time(self, obj):
        start = obj.slot_start_time or (obj.slot.start_time if obj.slot else None)
        end = obj.slot_end_time or (obj.slot.end_time if obj.slot else None)
        if start and end:
            return f"{start.strftime('%H:%M')} - {end.strftime('%H:%M')}"
        return "—"

    def get_fee_amount(self, obj):
        if obj.fee_amount and float(obj.fee_amount) > 0:
            return float(obj.fee_amount)
        profile = getattr(obj.nutritionist, "nutritionist_profile", None)
        if profile:
            price = profile.offline_price if obj.appointment_type == "IN_PERSON" else profile.online_price
            if price and float(price) > 0:
                return float(price)
        return 0.0

    def get_commission_rate(self, obj):
        if obj.commission_rate is not None:
            return float(obj.commission_rate)
        return 5.0

    def get_commission_amount(self, obj):
        if obj.commission_amount is not None and float(obj.commission_amount) > 0:
            return float(obj.commission_amount)
        fee = self.get_fee_amount(obj)
        rate = self.get_commission_rate(obj)
        if fee > 0 and rate > 0:
            return round(fee * (rate / 100.0), 2)
        return 0.0

    def get_payout_amount(self, obj):
        fee = self.get_fee_amount(obj)
        comm = self.get_commission_amount(obj)
        if obj.payout_amount and float(obj.payout_amount) > 0:
            # If payout_amount was recorded without deducting commission (legacy records where payout == fee)
            if float(obj.payout_amount) == fee and comm > 0:
                return max(0.0, round(fee - comm, 2))
            return float(obj.payout_amount)
        if obj.appointment_type == "VIRTUAL" and fee > 0:
            return max(0.0, round(fee - comm, 2))
        return 0.0

    def get_payout_status(self, obj):
        if obj.payout_status and obj.payout_status not in ["NOT_APPLICABLE", ""]:
            return obj.payout_status
        if obj.appointment_type == "VIRTUAL":
            return "PENDING"
        return obj.payout_status or "NOT_APPLICABLE"


class AppointmentNotesUpdateSerializer(serializers.ModelSerializer):
    notes = serializers.CharField(required=False, allow_blank=True)
    instructions = serializers.CharField(required=False, allow_blank=True)
    follow_up_date = serializers.DateField(required=False, allow_null=True)
    follow_up_notes = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = Appointment
        fields = ["notes", "instructions", "follow_up_date", "follow_up_notes"]


class AppointmentNotificationSerializer(serializers.ModelSerializer):
    appointment_id = serializers.IntegerField(source="appointment.id", read_only=True, allow_null=True)
    status = serializers.CharField(source="appointment.status", read_only=True, allow_null=True)

    class Meta:
        model = AppointmentNotification
        fields = [
            "id",
            "appointment_id",
            "status",
            "notification_type",
            "title",
            "message",
            "is_read",
            "created_at",
        ]



