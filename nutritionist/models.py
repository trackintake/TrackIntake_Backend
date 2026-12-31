from django.db import models

from django.conf import settings
from django.utils import timezone





##############Nutritionist Recommendations
# class NutritionistProfile(models.Model):
#     user = models.OneToOneField(
#         settings.AUTH_USER_MODEL,
#         on_delete=models.CASCADE,
#         related_name="nutritionist_profile"
#     )
#     is_virtual_enabled = models.BooleanField(default=False)

#     def __str__(self):
#         return f"NutritionistProfile({self.user.email})"
# #Patient Nutritionist Assignment



class PatientAssignment(models.Model):
    nutritionist = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE, 
        related_name='assigned_patients',
        
        # === EDITED LINE ===
        # We are now filtering by the 'role' field, which exists on your user model.
        # Make sure the role name matches exactly what you have in your user model's choices.
        limit_choices_to={'role': 'nutritionist'} 
    )
    patient = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE, 
        related_name='assigned_nutritionist'
    )
    
    assigned_at = models.DateField(
        verbose_name="Assignment Date",
        default=timezone.now,
        help_text="The date the patient was officially assigned. Defaults to today, but can be changed."
    )

    class Meta:
        # Ensures a patient can only be assigned to one nutritionist at a time.
        unique_together = ('patient', 'nutritionist') 
        ordering = ['-assigned_at'] # Shows the most recent assignments first

    def __str__(self):
        # Example: "Dr. Smith assigned Patient John Doe on 2023-10-27"
        # Using .get_full_name() or a similar method is better if it exists.
        # If not, fallback to username.
        nutritionist_name = self.nutritionist.full_name if hasattr(self.nutritionist, 'full_name') else self.nutritionist.username
        patient_name = self.patient.full_name if hasattr(self.patient, 'full_name') else self.patient.username
        return f"{nutritionist_name} assigned {patient_name} on {self.assigned_at.strftime('%Y-%m-%d')}"
    
# nutritionist/models.py

# nutritionist/models.py

from django.db import models
from django.conf import settings
from utils.cloud import CustomCloudinaryStorage


class NutritionistProfile(models.Model):

    class NutritionistType(models.TextChoices):
        INHOUSE = "inhouse", "In-house"
        EXPERT = "expert", "Expert"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="nutritionist_profile"
    )

    nutritionist_type = models.CharField(
        max_length=20,
        choices=NutritionistType.choices,
        default=NutritionistType.INHOUSE
    )

    is_virtual_enabled = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True, verbose_name="Verified At")
    
    # Appointment Availability & Location
    is_online_available = models.BooleanField(default=True, verbose_name="Available for Online Appointment")
    is_offline_available = models.BooleanField(default=False, verbose_name="Available for Offline Appointment")
    offline_location = models.TextField(blank=True, null=True, help_text="Clinic/Practice address for offline appointments")

    # Approved Pricing & Payment Settings
    online_price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Current approved online appointment price")
    offline_price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Current approved offline appointment price")
    offline_payment_required = models.BooleanField(default=True, help_text="Require payment upfront for offline appointments (True=Pay online, False=Pay at clinic/cash)")

    # Pending Price Approval Workflow
    class PriceApprovalStatus(models.TextChoices):
        APPROVED = "approved", "Approved"
        PENDING = "pending", "Pending Approval"
        REJECTED = "rejected", "Rejected"

    pending_online_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Pending requested online price")
    pending_offline_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Pending requested offline price")
    pending_offline_payment_required = models.BooleanField(null=True, blank=True, help_text="Pending offline payment requirement setting")
    price_approval_status = models.CharField(
        max_length=20,
        choices=PriceApprovalStatus.choices,
        default=PriceApprovalStatus.APPROVED
    )
    price_rejection_reason = models.TextField(blank=True, null=True)

    # Professional Credentials Information
    professional_title = models.CharField(max_length=100, blank=True, null=True, help_text="e.g. Clinical Nutritionist / Dietitian")
    qualification = models.CharField(max_length=255, blank=True, null=True, help_text="e.g. MSc Nutrition & Dietetics")
    registration_number = models.CharField(max_length=100, blank=True, null=True, help_text="NIN/State Registration No.")
    issuing_authority = models.CharField(max_length=255, blank=True, null=True, help_text="Relevant professional body")
    years_of_experience = models.PositiveIntegerField(default=0, blank=True, null=True, help_text="Years of professional practice")
    current_organization = models.CharField(max_length=255, blank=True, null=True, help_text="Current clinic/hospital/organization name")
    professional_bio = models.TextField(blank=True, null=True, help_text="Short introduction")
    languages_spoken = models.JSONField(default=list, blank=True, help_text="List of languages spoken")

    # Specializations
    specializations = models.JSONField(default=list, blank=True, help_text="List of specializations selected")

    # Verification Documents (Cloudinary Storage)
    qualification_certificate = models.FileField(upload_to="nutritionist/certificates/", storage=CustomCloudinaryStorage(), blank=True, null=True)
    registration_certificate = models.FileField(upload_to="nutritionist/certificates/", storage=CustomCloudinaryStorage(), blank=True, null=True)
    government_id = models.FileField(upload_to="nutritionist/documents/", storage=CustomCloudinaryStorage(), blank=True, null=True)
    experience_certificate = models.FileField(upload_to="nutritionist/certificates/", storage=CustomCloudinaryStorage(), blank=True, null=True)
    additional_certifications = models.FileField(upload_to="nutritionist/certificates/", storage=CustomCloudinaryStorage(), blank=True, null=True)
    profile_photo = models.ImageField(upload_to="nutritionist/photos/", storage=CustomCloudinaryStorage(), blank=True, null=True)

    custom_commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Custom Commission Cut (%)",
        help_text="Custom commission cut for this specific nutritionist. If null, global category default applies."
    )
    custom_package_commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Custom Package Commission Cut (%)",
        help_text="Custom commission cut for this nutritionist's care packages. If null, global package default applies."
    )

    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        from django.utils import timezone
        if self.is_verified and not self.verified_at:
            self.verified_at = timezone.now()
        elif not self.is_verified:
            self.verified_at = None
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.email} ({self.get_nutritionist_type_display()})"


class InHousePricingConfig(models.Model):
    """
    Central Platform In-House Consultation Pricing Configuration.
    Allows administrators to configure standard online and offline consultation
    fees for all In-House Nutritionists centrally in Django Admin.
    """
    title = models.CharField(
        max_length=120,
        default="Platform In-House Consultation Fees",
        help_text="Policy title (e.g. Standard Platform In-House Rate)"
    )
    online_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=499.00,
        verbose_name="Fixed Online Rate (₹)",
        help_text="Standard consultation fee for all in-house virtual sessions"
    )
    offline_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=499.00,
        verbose_name="Fixed In-Clinic Rate (₹)",
        help_text="Standard consultation fee for all in-house in-clinic sessions"
    )
    auto_apply_to_all = models.BooleanField(
        default=True,
        verbose_name="Sync Rates Immediately to All In-House Nutritionists",
        help_text="When saved, automatically updates all current In-House practitioner profiles with these standard fees."
    )
    platform_commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=5.00,
        verbose_name="Platform Commission Cut (%)",
        help_text="Percentage retained by TrackIntake from online consultation fees (e.g. 5.00 for 5%)"
    )
    expert_commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=5.00,
        verbose_name="Expert Commission Cut (%)",
        help_text="Percentage retained by TrackIntake from expert specialists online consultation fees"
    )
    package_inhouse_commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=10.00,
        verbose_name="In-House Package Commission Cut (%)",
        help_text="Percentage retained by TrackIntake from In-House care package sales"
    )
    package_expert_commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=10.00,
        verbose_name="Expert Package Commission Cut (%)",
        help_text="Percentage retained by TrackIntake from Expert specialist care package sales"
    )
    expert_fixed_pricing_enabled = models.BooleanField(
        default=False,
        verbose_name="Enforce Fixed Consultation Rates for Expert Fixed Slots",
        help_text="When enabled, Expert specialists use the platform-controlled fixed online/offline rates for Fixed Price Slots (Variable Case Slots remain nutritionist-controlled)."
    )
    expert_online_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=999.00,
        verbose_name="Fixed Expert Online Rate (₹)",
        help_text="Enforced consultation fee for expert virtual Fixed Price Slots when enabled"
    )
    expert_offline_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=999.00,
        verbose_name="Fixed Expert In-Clinic Rate (₹)",
        help_text="Enforced consultation fee for expert in-clinic Fixed Price Slots when enabled"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "In-House Consultation Pricing"
        verbose_name_plural = "In-House Consultation Pricing (Fixed Global Rate)"

    def __str__(self):
        return f"{self.title}: Online ₹{self.online_price} | Offline ₹{self.offline_price}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.auto_apply_to_all:
            NutritionistProfile.objects.filter(
                nutritionist_type=NutritionistProfile.NutritionistType.INHOUSE
            ).update(
                online_price=self.online_price,
                offline_price=self.offline_price,
            )


def get_effective_consultation_prices(profile, config=None):
    """
    Returns (online_price, offline_price) as floats for a NutritionistProfile,
    respecting global InHousePricingConfig rules for both In-House and Expert Fixed Slots.
    """
    if not profile:
        return 0.0, 0.0
    if config is None:
        config = InHousePricingConfig.objects.first()

    nutri_type = (getattr(profile, "nutritionist_type", "") or "").lower()
    if nutri_type == "inhouse" and config:
        return float(config.online_price or 0.0), float(config.offline_price or 0.0)
    if nutri_type == "expert" and config and getattr(config, "expert_fixed_pricing_enabled", False):
        return float(config.expert_online_price or 0.0), float(config.expert_offline_price or 0.0)
    return float(profile.online_price or 0.0), float(profile.offline_price or 0.0)


def get_effective_package_commission(profile, config=None):
    """
    Returns the platform commission percentage for care package purchases.
    Precedence: practitioner override -> expert/inhouse global package rate -> 10.0%.
    """
    if config is None:
        config = InHousePricingConfig.objects.first()
    if profile and getattr(profile, "custom_package_commission_percent", None) is not None:
        return float(profile.custom_package_commission_percent)
    nutri_type = (getattr(profile, "nutritionist_type", "") or "").lower()
    if nutri_type == "expert":
        val = getattr(config, "package_expert_commission_percent", None) if config else None
        return float(val) if val is not None else 10.0
    val = getattr(config, "package_inhouse_commission_percent", None) if config else None
    return float(val) if val is not None else 10.0


class NutritionistPackage(models.Model):
    """
    Care package offered by an Expert Nutritionist (nutritionist != None, is_inhouse_static=False)
    or centrally configured by Admin for all In-House Nutritionists (is_inhouse_static=True, nutritionist=None).
    """
    nutritionist = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="care_packages",
        limit_choices_to={"role": "nutritionist"},
    )
    is_inhouse_static = models.BooleanField(
        default=False,
        help_text="When True, this is an Admin-managed static package shared across all In-House clinicians."
    )
    title = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    duration_days = models.PositiveIntegerField(default=30)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    features = models.JSONField(default=list, blank=True)
    included_consultations = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_active", "price", "-created_at"]

    def __str__(self):
        owner = "In-House Static" if self.is_inhouse_static else (getattr(self.nutritionist, "full_name", None) or getattr(self.nutritionist, "email", "Nutritionist"))
        return f"{self.title} (₹{self.price} / {self.duration_days}d - {owner})"


class NutritionistPackagePurchase(models.Model):
    """
    Records a patient's purchase of a NutritionistPackage, its assignment transfer,
    platform commission cut, and practitioner payout settlement status.
    """
    class PaymentStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        FAILED = "FAILED", "Failed"
        REFUNDED = "REFUNDED", "Refunded"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending Payment"
        ACTIVE = "ACTIVE", "Active"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    class PayoutStatus(models.TextChoices):
        NOT_APPLICABLE = "NOT_APPLICABLE", "Not Applicable"
        PENDING = "PENDING", "Pending Settlement"
        PAID = "PAID", "Settled / Paid"
        HOLD = "HOLD", "On Hold"
        CANCELLED = "CANCELLED", "Cancelled"

    patient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="purchased_packages",
    )
    nutritionist = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sold_packages",
    )
    package = models.ForeignKey(
        NutritionistPackage,
        on_delete=models.PROTECT,
        related_name="purchases",
    )
    package_title = models.CharField(max_length=120)
    package_duration_days = models.PositiveIntegerField(default=30)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)

    razorpay_order_id = models.CharField(max_length=100, unique=True)
    razorpay_payment_id = models.CharField(max_length=100, blank=True, null=True)
    payment_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PENDING,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    commission_rate = models.DecimalField(max_digits=5, decimal_places=2, default=10.00)
    commission_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    payout_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    payout_status = models.CharField(
        max_length=20,
        choices=PayoutStatus.choices,
        default=PayoutStatus.PENDING,
    )
    payout_transaction_ref = models.CharField(max_length=120, blank=True, default="")
    payout_marked_at = models.DateTimeField(null=True, blank=True)
    settlement_notes = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"PkgPurchase #{self.id}: {self.package_title} ({self.patient_id} -> {self.nutritionist_id})"

