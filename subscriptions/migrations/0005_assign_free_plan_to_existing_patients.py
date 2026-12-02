# Generated manually to backfill the free patient plan for existing users without an active subscription.

import uuid
from datetime import timedelta
from django.db import migrations
from django.utils import timezone


def backfill_free_plan_for_patients(apps, schema_editor):
    User = apps.get_model("user", "User")
    Plan = apps.get_model("subscriptions", "Plan")
    UserSubscription = apps.get_model("subscriptions", "UserSubscription")
    Payment = apps.get_model("subscriptions", "Payment")

    free_plan = (
        Plan.objects
        .filter(plan_type="patient", price=0, is_active=True)
        .order_by("id")
        .first()
    )
    if not free_plan:
        return

    today = timezone.now().date()
    end_date = today + timedelta(days=free_plan.duration_days)

    active_user_ids = set(
        UserSubscription.objects
        .filter(is_active=True, end_date__gte=today)
        .values_list("user_id", flat=True)
    )

    patients_without_sub = User.objects.filter(role="user", is_active=True).exclude(id__in=active_user_ids)
    for patient in patients_without_sub.iterator():
        UserSubscription.objects.filter(user=patient, is_active=True).update(is_active=False)
        UserSubscription.objects.create(
            user=patient,
            plan=free_plan,
            start_date=today,
            end_date=end_date,
            remaining_inhouse=free_plan.inhouse_consults,
            remaining_expert=free_plan.expert_consults,
            is_active=True,
        )
        Payment.objects.create(
            user=patient,
            plan=free_plan,
            amount=0,
            payment_type="subscription",
            razorpay_order_id=f"free_backfill_{patient.id}_{uuid.uuid4().hex[:10]}",
            razorpay_payment_id=f"free_backfill_pay_{uuid.uuid4().hex[:10]}",
            status="success",
        )


class Migration(migrations.Migration):

    dependencies = [
        ("subscriptions", "0004_payment_payment_type_alter_plan_expert_consults_and_more"),
        ("user", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(backfill_free_plan_for_patients, migrations.RunPython.noop),
    ]
