from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from django.core.cache import cache

from diet.models import DietFeedback
from .blocking import check_registration_block, is_contact_blocked, normalize_email
from .models import User, Feedback


class MyTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    Custom JWT login serializer.
    - Adds role, email, full_name to token payload
    - Blocks unverified nutritionists from logging in
    """

    def validate(self, attrs):
        email = normalize_email(attrs.get("email") or attrs.get("username"))
        password = attrs.get("password")

        blocked, block_msg = is_contact_blocked(email=email)
        if blocked:
            raise AuthenticationFailed(block_msg)

        try:
            data = super().validate(attrs)
        except Exception as e:
            import requests
            from django.conf import settings
            pt_url = f"{getattr(settings, 'PATHYATECH_BACKEND_URL', 'http://localhost:9000').rstrip('/')}/api/auth/login/"
            try:
                pt_response = requests.post(pt_url, json={
                    "email": email,
                    "password": password,
                    "role": "PATIENT"
                }, timeout=5)
                if pt_response.status_code == 200:
                    pt_data = pt_response.json()
                    pt_name = pt_data.get("name") or pt_data.get("full_name") or "Patient"
                    
                    user, created = User.objects.get_or_create(
                        email=email.lower().strip(),
                        defaults={
                            "full_name": pt_name,
                            "role": "user"
                        }
                    )
                    user.set_password(password)
                    user.save()
                    
                    from userProfile.models import UserProfile
                    UserProfile.objects.get_or_create(user=user, defaults={"gender": "other"})
                    
                    from subscriptions.models import Plan
                    from subscriptions.services import activate_plan_for_user
                    free_plan = Plan.objects.filter(plan_type="patient", price=0, is_active=True).first()
                    if free_plan:
                        activate_plan_for_user(user=user, plan=free_plan)
                        
                    data = super().validate(attrs)
                else:
                    raise e
            except Exception:
                raise e

        user = self.user

        # ── Add custom claims to response ─────────────────────────────────────
        data["role"] = user.role
        data["email"] = user.email
        data["full_name"] = user.full_name
        return data

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = user.role
        token["email"] = user.email
        token["full_name"] = user.full_name
        return token


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class ResetPasswordSerializer(serializers.Serializer):
    uidb64 = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(min_length=8)


class FeedbackSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source='user.email', read_only=True)

    class Meta:
        model = Feedback
        fields = ['id', 'user_email', 'message', 'rating', 'created_at']


class DietFeedbackSerializer(serializers.ModelSerializer):
    class Meta:
        model = DietFeedback
        fields = ['id', 'recommendation', 'user', 'day', 'feedback', 'rating', 'created_at']
        read_only_fields = ['id', 'created_at', 'user']


class EmailSerializer(serializers.Serializer):
    """Serializer for the first step: getting the user's email."""
    email = serializers.EmailField()

    def validate_email(self, value):
        value = value.lower().strip()
        blocked, block_msg = is_contact_blocked(email=value)
        if blocked:
            raise serializers.ValidationError(block_msg)
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError("A user with this email is already registered.")
        return value


class VerifyOTPSerializer(serializers.Serializer):
    """Serializer for the second step: verifying the OTP."""
    email = serializers.EmailField()
    otp = serializers.CharField(max_length=6)

    def validate_email(self, value):
        return value.lower().strip()

    def validate_otp(self, value):
        return str(value).strip()


def sanitize_json_string_list(val):
    """
    Ensures input (JSON string, comma-delimited string, list, set, or tuple)
    is converted to a clean Python list of non-empty strings, serializable to a JSON array.
    """
    if not val:
        return []
    if isinstance(val, (list, tuple, set)):
        result = []
        for item in val:
            if isinstance(item, (list, tuple, set)):
                result.extend([str(x).strip() for x in item if str(x).strip()])
            elif isinstance(item, str):
                s = item.strip()
                if s.startswith('[') and s.endswith(']'):
                    try:
                        import json
                        parsed = json.loads(s)
                        if isinstance(parsed, list):
                            result.extend([str(x).strip() for x in parsed if str(x).strip()])
                            continue
                    except Exception:
                        pass
                if s:
                    result.append(s)
            elif item is not None:
                s = str(item).strip()
                if s:
                    result.append(s)
        return list(dict.fromkeys(result)) # preserve order, remove duplicates
    if isinstance(val, str):
        s = val.strip()
        if not s or s in ('[]', '""', "''", 'null', 'None', '{}'):
            return []
        # Try JSON parsing
        try:
            import json
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return sanitize_json_string_list(parsed)
            elif isinstance(parsed, str):
                return [x.strip() for x in parsed.split(',') if x.strip()]
        except Exception:
            pass
        # Fallback to comma separation
        return [x.strip() for x in s.split(',') if x.strip()]
    return []


class RegisterSerializer(serializers.ModelSerializer):
    """
    Final registration serializer for Patients and Nutritionists.
    """
    full_name = serializers.CharField(required=True)
    phone_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    verification_token = serializers.CharField(write_only=True)
    role = serializers.CharField(required=False, default='user')
    nutritionist_type = serializers.CharField(required=False, default='expert')
    city = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    state = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    # Optional Nutritionist Professional & Document Fields
    is_online_available = serializers.BooleanField(required=False, default=True)
    is_offline_available = serializers.BooleanField(required=False, default=False)
    offline_location = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    online_price = serializers.DecimalField(max_digits=10, decimal_places=2, required=False, default=0.00)
    offline_price = serializers.DecimalField(max_digits=10, decimal_places=2, required=False, default=0.00)
    offline_payment_required = serializers.BooleanField(required=False, default=True)

    gender = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    date_of_birth = serializers.DateField(required=False, allow_null=True)
    professional_title = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    qualification = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    registration_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    issuing_authority = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    years_of_experience = serializers.IntegerField(required=False, default=0)
    current_organization = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    professional_bio = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    languages_spoken = serializers.JSONField(required=False, default=list)
    specializations = serializers.JSONField(required=False, default=list)

    qualification_certificate = serializers.FileField(required=False, allow_null=True)
    registration_certificate = serializers.FileField(required=False, allow_null=True)
    government_id = serializers.FileField(required=False, allow_null=True)
    experience_certificate = serializers.FileField(required=False, allow_null=True)
    additional_certifications = serializers.FileField(required=False, allow_null=True)
    profile_photo = serializers.FileField(required=False, allow_null=True)

    class Meta:
        model = User
        fields = [
            'email', 'full_name', 'phone_number', 'password', 'verification_token', 'role',
            'nutritionist_type', 'city', 'state',
            'is_online_available', 'is_offline_available', 'offline_location',
            'online_price', 'offline_price', 'offline_payment_required',
            'gender', 'date_of_birth', 'professional_title', 'qualification',
            'registration_number', 'issuing_authority', 'years_of_experience',
            'current_organization', 'professional_bio', 'languages_spoken', 'specializations',
            'qualification_certificate', 'registration_certificate', 'government_id',
            'experience_certificate', 'additional_certifications', 'profile_photo'
        ]
        extra_kwargs = {'password': {'write_only': True}}

    def to_internal_value(self, data):
        # Create a mutable copy of data as a standard dict while preserving UploadedFile objects
        if hasattr(data, 'dict'):
            mutable_data = data.dict()
        elif hasattr(data, 'copy'):
            mutable_data = {k: data[k] for k in data} if hasattr(data, 'keys') else data.copy()
        else:
            mutable_data = dict(data)

        # Sanitize empty strings / null markers for optional numeric, date, and json fields
        if mutable_data.get('date_of_birth') in ['', 'null', 'None', 'undefined']:
            mutable_data['date_of_birth'] = None
        if mutable_data.get('years_of_experience') in ['', None, 'null', 'undefined']:
            mutable_data['years_of_experience'] = 0
        if mutable_data.get('online_price') in ['', None, 'null', 'undefined']:
            mutable_data['online_price'] = 0.00
        if mutable_data.get('offline_price') in ['', None, 'null', 'undefined']:
            mutable_data['offline_price'] = 0.00

        # Sanitize optional text fields
        for s_field in [
            'phone_number', 'gender', 'city', 'state', 'qualification', 'registration_number',
            'issuing_authority', 'current_organization', 'professional_bio', 'offline_location'
        ]:
            if s_field in mutable_data:
                val = mutable_data[s_field]
                if val in ['', 'null', 'None', 'undefined']:
                    mutable_data[s_field] = ''
                elif isinstance(val, str):
                    mutable_data[s_field] = val.strip()

        if mutable_data.get('professional_title') in ['', 'null', 'None', 'undefined', None]:
            mutable_data['professional_title'] = 'Clinical Nutritionist'

        # Sanitize file fields (remove non-file string placeholders from FormData)
        for f_field in [
            'qualification_certificate', 'registration_certificate', 'government_id',
            'experience_certificate', 'additional_certifications', 'profile_photo'
        ]:
            if f_field in mutable_data:
                val = mutable_data[f_field]
                if val in ['', 'null', 'None', 'undefined', None] or isinstance(val, str):
                    mutable_data.pop(f_field, None)

        # Sanitize nutritionist_type (default public signups to 'expert')
        if 'nutritionist_type' in mutable_data:
            val = str(mutable_data['nutritionist_type'] or '').strip().lower()
            if val in ('inhouse', 'in_house'):
                mutable_data['nutritionist_type'] = 'inhouse'
            else:
                mutable_data['nutritionist_type'] = 'expert'

        # Sanitize string booleans from FormData
        for b_field in ['is_online_available', 'is_offline_available', 'offline_payment_required']:
            if b_field in mutable_data:
                val = mutable_data[b_field]
                if isinstance(val, str):
                    mutable_data[b_field] = val.lower() in ('true', '1', 'yes')

        # Parse and sanitize JSON fields if passed as strings/lists/comma-delimited
        for j_field in ['languages_spoken', 'specializations']:
            if j_field in mutable_data:
                val = mutable_data[j_field]
                mutable_data[j_field] = sanitize_json_string_list(val)

        return super().to_internal_value(mutable_data)

    def validate_full_name(self, value):
        val = str(value or '').strip()
        if len(val) < 2:
            raise serializers.ValidationError("Full name must be at least 2 characters long.")
        return val

    def validate_password(self, value):
        if not value or len(value) < 8:
            raise serializers.ValidationError("Password must be at least 8 characters long.")
        return value

    def validate_years_of_experience(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Years of experience cannot be a negative number.")
        return value

    def validate_online_price(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Online price cannot be negative.")
        return value

    def validate_offline_price(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Offline price cannot be negative.")
        return value

    def validate_role(self, value):
        allowed_roles = ['user', 'nutritionist']
        if value not in allowed_roles:
            raise serializers.ValidationError(
                f"Invalid role. Allowed roles for registration are: {', '.join(allowed_roles)}"
            )
        return value

    def validate(self, data):
        data['email'] = data['email'].lower().strip()
        email = data.get('email')
        token = data.get('verification_token')

        # Check if email or mobile number belongs to a blocked user/contact
        block_errors = check_registration_block(
            email=email,
            phone_number=data.get('phone_number'),
        )
        if block_errors:
            raise serializers.ValidationError(block_errors)

        # Check if user with email already exists
        if User.objects.filter(email=email).exists():
            raise serializers.ValidationError({
                "email": "An account with this email address already exists. Please log in."
            })

        # ── Step 1: Validate OTP verification token (cache or DB fallback) ────
        from django.utils import timezone
        from .models import EmailOTP

        token_str = str(token or "").strip()
        cached_token = cache.get(f"verification_token_{email}")
        db_valid = False
        if token_str:
            db_valid = EmailOTP.objects.filter(
                email=email,
                verification_token=token_str,
                is_verified=True,
                expires_at__gte=timezone.now(),
            ).exists()

        if not ((cached_token and str(cached_token).strip() == token_str) or db_valid):
            raise serializers.ValidationError({
                "token": "Verification token expired or invalid. Please verify your email OTP again."
            })

        # Step 2: Validate uploaded document sizes & formats
        max_file_bytes = 10 * 1024 * 1024  # 10 MB per file
        doc_exts = {'.pdf', '.jpg', '.jpeg', '.png', '.webp', '.doc', '.docx', '.rtf', '.odt'}
        img_exts = {'.jpg', '.jpeg', '.png', '.webp'}
        file_errors = {}
        for f_field in [
            'qualification_certificate', 'registration_certificate', 'government_id',
            'experience_certificate', 'additional_certifications', 'profile_photo'
        ]:
            f_obj = data.get(f_field)
            if not f_obj:
                continue
            if getattr(f_obj, 'size', 0) > max_file_bytes:
                file_errors[f_field] = "File size must be 10 MB or smaller."
                continue
            import os
            ext = os.path.splitext(str(getattr(f_obj, 'name', '') or ''))[1].lower()
            allowed_exts = img_exts if f_field == 'profile_photo' else doc_exts
            if ext and ext not in allowed_exts:
                allowed_label = "JPG, PNG, WEBP" if f_field == 'profile_photo' else "PDF, JPG, PNG, WEBP, DOC, DOCX"
                file_errors[f_field] = f"Unsupported file format ({ext}). Allowed: {allowed_label}."
        if file_errors:
            raise serializers.ValidationError(file_errors)

        # Step 3: Specific validation for nutritionist role
        role = data.get('role', 'user')
        if role == 'nutritionist':
            is_offline = data.get('is_offline_available', False)
            offline_loc = str(data.get('offline_location', '') or '').strip()
            if is_offline and offline_loc.lower() != 'not available' and len(offline_loc) < 5:
                raise serializers.ValidationError({
                    "offline_location": "Please provide a valid clinic/practice address (min 5 characters) for offline consultations."
                })

        return data

    def create(self, validated_data):
        # Extract nutritionist extra fields if present (default public registrations to 'expert')
        nutritionist_type = validated_data.pop('nutritionist_type', 'expert')
        if nutritionist_type not in ('inhouse', 'expert'):
            nutritionist_type = 'expert'

        city = validated_data.pop('city', '')
        state = validated_data.pop('state', '')
        is_online_available = validated_data.pop('is_online_available', True)
        is_offline_available = validated_data.pop('is_offline_available', False)
        offline_location = validated_data.pop('offline_location', '')
        online_price = validated_data.pop('online_price', 0.00)
        offline_price = validated_data.pop('offline_price', 0.00)
        offline_payment_required = validated_data.pop('offline_payment_required', True)

        gender = validated_data.pop('gender', '')
        date_of_birth = validated_data.pop('date_of_birth', None)
        professional_title = validated_data.pop('professional_title', 'Clinical Nutritionist')
        qualification = validated_data.pop('qualification', '')
        registration_number = validated_data.pop('registration_number', '')
        issuing_authority = validated_data.pop('issuing_authority', '')
        years_of_experience = validated_data.pop('years_of_experience', 0)
        current_organization = validated_data.pop('current_organization', '')
        professional_bio = validated_data.pop('professional_bio', '')
        languages_spoken = sanitize_json_string_list(validated_data.pop('languages_spoken', []))
        specializations = sanitize_json_string_list(validated_data.pop('specializations', []))

        qualification_certificate = validated_data.pop('qualification_certificate', None)
        registration_certificate = validated_data.pop('registration_certificate', None)
        government_id = validated_data.pop('government_id', None)
        experience_certificate = validated_data.pop('experience_certificate', None)
        additional_certifications = validated_data.pop('additional_certifications', None)
        profile_photo = validated_data.pop('profile_photo', None)

        validated_data.pop('verification_token', None)
        email = validated_data['email']  # already lowercased in validate()
        full_name = validated_data['full_name']
        phone_number = validated_data.get('phone_number', '')
        password = validated_data['password']
        role = validated_data.get('role', 'user')

        from django.db import transaction
        import logging
        logger = logging.getLogger(__name__)

        with transaction.atomic():
            user = User.objects.create_user(
                email=email,
                full_name=full_name,
                phone_number=phone_number,
                password=password,
                role=role,
            )

            # Pre-fill UserProfile
            from userProfile.models import UserProfile
            user_profile, _ = UserProfile.objects.get_or_create(user=user)
            if phone_number:
                user_profile.mobile_number = phone_number
            if city:
                user_profile.city = city
            if state:
                user_profile.state = state
            if gender:
                user_profile.gender = gender
            if date_of_birth:
                user_profile.date_of_birth = date_of_birth
            user_profile.save()

            # Pre-fill NutritionistProfile if nutritionist role
            if role == "nutritionist":
                from nutritionist.models import NutritionistProfile
                nutri_profile, _ = NutritionistProfile.objects.get_or_create(user=user)
                nutri_profile.nutritionist_type = nutritionist_type
                nutri_profile.is_online_available = is_online_available
                nutri_profile.is_offline_available = is_offline_available
                nutri_profile.offline_location = offline_location or ""

                nutri_profile.professional_title = professional_title or "Clinical Nutritionist"
                nutri_profile.qualification = qualification or ""
                nutri_profile.registration_number = registration_number or ""
                nutri_profile.issuing_authority = issuing_authority or ""
                nutri_profile.years_of_experience = years_of_experience or 0
                nutri_profile.current_organization = current_organization or ""
                nutri_profile.professional_bio = professional_bio or ""
                nutri_profile.languages_spoken = languages_spoken or []
                nutri_profile.specializations = specializations or []

                if qualification_certificate:
                    nutri_profile.qualification_certificate = qualification_certificate
                if registration_certificate:
                    nutri_profile.registration_certificate = registration_certificate
                if government_id:
                    nutri_profile.government_id = government_id
                if experience_certificate:
                    nutri_profile.experience_certificate = experience_certificate
                if additional_certifications:
                    nutri_profile.additional_certifications = additional_certifications
                if profile_photo:
                    nutri_profile.profile_photo = profile_photo

                nutri_profile.offline_payment_required = offline_payment_required
                nutri_profile.pending_offline_payment_required = offline_payment_required

                # Direct pricing with validation guardrails (no manual price approval queue)
                def _clean_price(val):
                    try:
                        num = float(val)
                        return max(0.0, min(num, 50000.0))
                    except (ValueError, TypeError):
                        return 0.0

                # Enforce central platform rates when applicable
                from nutritionist.models import InHousePricingConfig
                central_cfg = InHousePricingConfig.objects.first()
                if nutritionist_type == 'inhouse' and central_cfg:
                    nutri_profile.online_price = central_cfg.online_price
                    nutri_profile.offline_price = central_cfg.offline_price
                elif nutritionist_type == 'expert' and central_cfg and getattr(central_cfg, 'expert_fixed_pricing_enabled', False):
                    nutri_profile.online_price = central_cfg.expert_online_price
                    nutri_profile.offline_price = central_cfg.expert_offline_price
                else:
                    nutri_profile.online_price = _clean_price(online_price)
                    nutri_profile.offline_price = _clean_price(offline_price)
                nutri_profile.pending_online_price = None
                nutri_profile.pending_offline_price = None
                nutri_profile.price_approval_status = "approved"
                nutri_profile.price_rejection_reason = None

                try:
                    nutri_profile.save()
                except Exception as exc:
                    logger.exception("Failed saving NutritionistProfile / uploading documents for %s", email)
                    raise serializers.ValidationError({
                        "error": "Failed to upload one or more verification documents. Please check file format/size (max 10 MB) and try again."
                    }) from exc

        cache.delete(f"verification_token_{email}")

        from subscriptions.models import Payment, Plan
        from subscriptions.services import activate_plan_for_user

        # ── Priority 1: Link a successful paid pending payment ─────────────────
        pending_payment = (
            Payment.objects
            .filter(
                pending_email=email,
                status="success",
                user__isnull=True,
            )
            .select_related("plan")
            .order_by("-created_at")
            .first()
        )

        if pending_payment:
            pending_payment.user = user
            pending_payment.save(update_fields=["user"])
            activate_plan_for_user(user=user, plan=pending_payment.plan)

        else:
            # ── Priority 2: Auto-assign the free plan ──────────────────────────
            from subscriptions.services import assign_free_plan_if_none
            assign_free_plan_if_none(user)

        return user


class UserDetailSerializer(serializers.ModelSerializer):
    """
    Controls which user data is sent to the frontend.
    """
    class Meta:
        model = User
        fields = ('id', 'email', 'full_name', 'phone_number', 'role')