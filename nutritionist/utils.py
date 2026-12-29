from datetime import timedelta
from django.db import transaction
from django.utils import timezone


def is_inhouse_nutritionist(user):
    """Returns True if the given user has an in-house nutritionist profile."""
    if not user:
        return False
    profile = getattr(user, "nutritionist_profile", None)
    if profile is not None:
        return (getattr(profile, "nutritionist_type", "") or "").lower() == "inhouse"
    return (getattr(user, "nutritionist_type", "") or "").lower() == "inhouse"


def get_patient_facing_nutritionist_name(nutritionist_user, fallback="Clinical Nutritionist"):
    """
    Hides real personal names of In-House nutritionists from patients,
    returning a generic clinical label instead. Experts retain their real name.
    """
    if not nutritionist_user:
        return fallback
    if is_inhouse_nutritionist(nutritionist_user):
        return "Clinical Nutritionist"
    return getattr(nutritionist_user, "full_name", None) or getattr(nutritionist_user, "email", None) or fallback


def complete_package_purchase(purchase, razorpay_payment_id=None):
    """
    Atomically finalizes a paid NutritionistPackagePurchase:
    - Marks purchase PAID + ACTIVE with validity dates
    - Sets payout_status = PENDING (if amount > 0)
    - Marks linked subscriptions.Payment(s) as success
    - Transfers PatientAssignment cleanly to the purchased nutritionist
    """
    from nutritionist.models import NutritionistPackagePurchase, PatientAssignment
    from subscriptions.models import Payment

    with transaction.atomic():
        locked = NutritionistPackagePurchase.objects.select_for_update().select_related(
            "patient", "nutritionist", "package"
        ).get(id=purchase.id)

        if locked.payment_status == NutritionistPackagePurchase.PaymentStatus.PAID:
            return locked, False

        today = timezone.localdate()
        duration = int(locked.package_duration_days or 30)
        locked.payment_status = NutritionistPackagePurchase.PaymentStatus.PAID
        locked.status = NutritionistPackagePurchase.Status.ACTIVE
        locked.start_date = today
        locked.end_date = today + timedelta(days=duration)
        if razorpay_payment_id:
            locked.razorpay_payment_id = razorpay_payment_id
        locked.payout_status = (
            NutritionistPackagePurchase.PayoutStatus.PENDING
            if float(locked.amount or 0) > 0
            else NutritionistPackagePurchase.PayoutStatus.NOT_APPLICABLE
        )
        locked.save()

        pay_qs = Payment.objects.filter(package_purchase=locked)
        if razorpay_payment_id:
            pay_qs.update(status="success", razorpay_payment_id=razorpay_payment_id)
        else:
            pay_qs.update(status="success")

        # Assign/update PatientAssignment for this nutritionist.
        # Preserve other assignments that have active packages or appointments (multi-nutritionist support),
        # while cleaning up only stale/empty default assignments with no appointments or paid packages.
        from appointments.models import Appointment
        active_appt_nutri_ids = set(
            Appointment.objects.filter(patient=locked.patient)
            .exclude(status="CANCELLED")
            .values_list("nutritionist_id", flat=True)
        )
        active_pkg_nutri_ids = set(
            NutritionistPackagePurchase.objects.filter(
                patient=locked.patient,
                payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
                status=NutritionistPackagePurchase.Status.ACTIVE,
            ).values_list("nutritionist_id", flat=True)
        )
        keep_ids = active_appt_nutri_ids | active_pkg_nutri_ids | {locked.nutritionist_id}
        PatientAssignment.objects.filter(
            patient=locked.patient
        ).exclude(
            nutritionist_id__in=keep_ids
        ).delete()

        PatientAssignment.objects.update_or_create(
            patient=locked.patient,
            nutritionist=locked.nutritionist,
            defaults={"assigned_at": today},
        )

        return locked, True

