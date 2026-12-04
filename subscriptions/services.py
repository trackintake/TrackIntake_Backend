from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from .models import UserSubscription
from rest_framework.exceptions import PermissionDenied

from django.utils.timezone import now


def check_patient_ai_diet_access(patient):
    """
    HARD GATE: Allow AI diet generation ONLY if
    patient's active plan includes AI diet.
    """

    subscription = (
        UserSubscription.objects
        .filter(
            user=patient,
            is_active=True,
            end_date__gte=now().date()
        )
        .select_related("plan")
        .first()
    )

    # Fallback to PathyaTech plan if no local active plan or it's a FREE plan
    if not subscription or subscription.plan.price == 0:
        from subscriptions.utils import check_pathyatech_subscription
        pt_status = check_pathyatech_subscription(patient.email)
        if pt_status.get("has_active_plan"):
            plan_features = pt_status.get("plan", {}).get("features", {})
            if plan_features.get("ai_diet_allowed", False):
                return None  # Allowed
            else:
                raise PermissionDenied(
                    "AI Diet is not included in the patient's PathyaTech plan."
                )

    if not subscription:
        raise PermissionDenied(
            "Patient does not have an active subscription."
        )

    if not subscription.plan.ai_diet_allowed:
        raise PermissionDenied(
            f"AI Diet is not included in the patient's "
            f"{subscription.plan.name} plan."
        )

    return subscription



def has_consultation_quota(user, consult_type: str):
    """
    Checks whether `user` has an active subscription allowing a booking of `consult_type`
    without per-slot payment. Respects `0 == Unlimited` when `appointment_allowed=True`.
    Returns `(bool, UserSubscription | None)`.
    """
    from subscriptions.utils import get_active_subscription

    subscription = get_active_subscription(user)
    if not subscription:
        return False, None

    plan = subscription.plan
    if consult_type == "inhouse":
        if plan and plan.appointment_allowed and plan.inhouse_consults == 0:
            return True, subscription
        return subscription.remaining_inhouse > 0, subscription

    if consult_type == "expert":
        if plan and plan.appointment_allowed and plan.expert_consults == 0:
            return True, subscription
        return subscription.remaining_expert > 0, subscription

    return False, subscription


@transaction.atomic
def consume_consultation(user, consult_type: str):
    """
    consult_type: 'expert' | 'inhouse'
    """

    subscription = (
        UserSubscription.objects
        .select_for_update()
        .filter(user=user, is_active=True)
        .first()
    )

    if not subscription:
        raise PermissionDenied("No active subscription found.")

    # 🔒 Expiry check
    if subscription.end_date < timezone.now().date():
        subscription.is_active = False
        subscription.save(update_fields=["is_active"])
        raise PermissionDenied("Subscription expired.")

    if consult_type == "expert":
        if subscription.plan.expert_consults == 0 and subscription.plan.appointment_allowed:
            return subscription  # 0 = Unlimited consultations
        if subscription.remaining_expert <= 0:
            raise PermissionDenied("No expert consultations left.")
        subscription.remaining_expert -= 1

    elif consult_type == "inhouse":
        if subscription.plan.inhouse_consults == 0 and subscription.plan.appointment_allowed:
            return subscription  # 0 = Unlimited consultations
        if subscription.remaining_inhouse <= 0:
            raise PermissionDenied("No in-house consultations left.")
        subscription.remaining_inhouse -= 1

    else:
        raise ValueError("Invalid consultation type.")

    subscription.save(
        update_fields=["remaining_expert", "remaining_inhouse"]
    )

    return subscription

@transaction.atomic
def activate_plan_for_user(user, plan):
    """
    Activates or updates a plan subscription for the user.
    Ensures that any previous active subscriptions are properly replaced,
    avoiding multiple active subscription errors.
    """
    now_date = timezone.now().date()
    new_end_date = now_date + timedelta(days=plan.duration_days)

    active_sub = UserSubscription.objects.filter(user=user, is_active=True).first()
    if active_sub:
        active_sub.plan = plan
        active_sub.start_date = now_date
        active_sub.end_date = new_end_date
        active_sub.remaining_inhouse = plan.inhouse_consults
        active_sub.remaining_expert = plan.expert_consults
        active_sub.is_active = True
        active_sub.save(update_fields=[
            "plan", "start_date", "end_date", "remaining_inhouse", "remaining_expert", "is_active"
        ])
        return active_sub

    # Ensure all existing subscriptions for user are marked inactive before creating new
    UserSubscription.objects.filter(user=user).update(is_active=False)
    return UserSubscription.objects.create(
        user=user,
        plan=plan,
        start_date=now_date,
        end_date=new_end_date,
        remaining_inhouse=plan.inhouse_consults,
        remaining_expert=plan.expert_consults,
        is_active=True,
    )


def assign_free_plan_if_none(user, record_payment=True):
    """
    Ensure a newly created user/patient gets the active zero-price (free) plan
    automatically if they do not already have an active subscription.
    """
    import uuid
    from .models import Plan, Payment

    today = timezone.now().date()
    existing = (
        UserSubscription.objects
        .filter(user=user, is_active=True, end_date__gte=today)
        .select_related("plan")
        .first()
    )
    if existing:
        return existing

    plan_type = "nutritionist" if getattr(user, "role", "user") == "nutritionist" else "patient"
    free_plan = (
        Plan.objects
        .filter(plan_type=plan_type, price=0, is_active=True)
        .order_by("id")
        .first()
    )
    if not free_plan:
        return None

    sub = activate_plan_for_user(user=user, plan=free_plan)
    if record_payment:
        Payment.objects.create(
            user=user,
            plan=free_plan,
            amount=0,
            payment_type="subscription",
            razorpay_order_id=f"free_auto_{user.id}_{uuid.uuid4().hex[:12]}",
            razorpay_payment_id=f"free_auto_pay_{uuid.uuid4().hex[:12]}",
            status="success",
        )
    return sub

