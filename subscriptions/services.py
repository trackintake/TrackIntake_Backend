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



def has_consultation_quota(user, consult_type: str = None):
    """
    Checks whether `user` has an active subscription allowing appointment bookings
    and whether they have remaining unified consultation quota (or 0 == Unlimited)
    without per-slot payment. Only grants quota when `appointment_allowed=True`.
    Returns `(bool, UserSubscription | None)`.
    """
    from subscriptions.utils import get_active_subscription

    subscription = get_active_subscription(user)
    if not subscription:
        return False, None

    plan = subscription.plan
    if not plan or not plan.appointment_allowed:
        return False, subscription

    plan_consults = max(plan.inhouse_consults or 0, plan.expert_consults or 0)
    if plan_consults == 0:
        return True, subscription

    remaining = max(subscription.remaining_inhouse or 0, subscription.remaining_expert or 0)
    return remaining > 0, subscription


@transaction.atomic
def consume_consultation(user, consult_type: str = None):
    """
    Consumes 1 consultation from the user's unified consultation pool
    (applies to both 'expert' and 'inhouse' appointments).
    """

    subscription = (
        UserSubscription.objects
        .select_for_update()
        .filter(user=user, is_active=True)
        .select_related("plan")
        .first()
    )

    if not subscription:
        raise PermissionDenied("No active subscription found.")

    # 🔒 Expiry check
    if subscription.end_date < timezone.now().date():
        subscription.is_active = False
        subscription.save(update_fields=["is_active"])
        raise PermissionDenied("Subscription expired.")

    if not subscription.plan or not subscription.plan.appointment_allowed:
        raise PermissionDenied("Appointments are not included in your current plan.")

    plan_consults = max(subscription.plan.inhouse_consults or 0, subscription.plan.expert_consults or 0)
    if plan_consults == 0:
        return subscription  # 0 = Unlimited consultations

    remaining = max(subscription.remaining_inhouse or 0, subscription.remaining_expert or 0)
    if remaining <= 0:
        raise PermissionDenied("No consultations left.")

    new_remaining = remaining - 1
    subscription.remaining_inhouse = new_remaining
    subscription.remaining_expert = new_remaining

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
    consult_limit = max(plan.inhouse_consults or 0, plan.expert_consults or 0) if plan.appointment_allowed else 0

    active_sub = UserSubscription.objects.filter(user=user, is_active=True).first()
    if active_sub:
        active_sub.plan = plan
        active_sub.start_date = now_date
        active_sub.end_date = new_end_date
        active_sub.remaining_inhouse = consult_limit
        active_sub.remaining_expert = consult_limit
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
        remaining_inhouse=consult_limit,
        remaining_expert=consult_limit,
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

