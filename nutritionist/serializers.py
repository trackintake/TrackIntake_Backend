from rest_framework import serializers
from user.models import User
from userProfile.models import UserProfile,LabReport
from userFood.models import UserMeal
from diet.models import DietRecommendation


#############------------------------------------------nutritonist serializer----------------------------######################
class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'email', 'full_name', 'role', 'date_joined']  # ✅ Add full_name here
        read_only_fields = ['email', 'role', 'date_joined']  # Prevents accidental changes to email/role/date


class UserSerializer1(serializers.ModelSerializer):
    """
    Serializer for the custom User model with profile data attached.
    """
    goal = serializers.CharField(source='userprofile.goal', read_only=True, default='Not Set')
    date_of_birth = serializers.DateField(source='userprofile.date_of_birth', read_only=True, default=None)
    gender = serializers.CharField(source='userprofile.gender', read_only=True, default='')
    diet_type = serializers.CharField(source='userprofile.diet_type', read_only=True, default='')
    activity_level = serializers.CharField(source='userprofile.activity_level', read_only=True, default='')
    bmi = serializers.FloatField(source='userprofile.bmi', read_only=True, default=None)
    is_diabetic = serializers.BooleanField(source='userprofile.is_diabetic', read_only=True, default=False)
    is_hypertensive = serializers.BooleanField(source='userprofile.is_hypertensive', read_only=True, default=False)
    has_heart_condition = serializers.BooleanField(source='userprofile.has_heart_condition', read_only=True, default=False)
    has_thyroid_disorder = serializers.BooleanField(source='userprofile.has_thyroid_disorder', read_only=True, default=False)
    has_arthritis = serializers.BooleanField(source='userprofile.has_arthritis', read_only=True, default=False)
    has_gastric_issues = serializers.BooleanField(source='userprofile.has_gastric_issues', read_only=True, default=False)
    allergies = serializers.CharField(source='userprofile.allergies', read_only=True, default='')
    mobile_number = serializers.CharField(source='userprofile.mobile_number', read_only=True, default='')
    specializations = serializers.SerializerMethodField()
    languages_spoken = serializers.SerializerMethodField()
    professional_title = serializers.CharField(source='nutritionist_profile.professional_title', read_only=True, default='Clinical Nutritionist')
    qualification = serializers.CharField(source='nutritionist_profile.qualification', read_only=True, default='')

    class Meta:
        model = User
        fields = [
            'id', 'email', 'full_name', 'role', 'date_joined', 'is_active', 'goal', 'date_of_birth',
            'gender', 'diet_type', 'activity_level', 'bmi', 'is_diabetic', 'is_hypertensive',
            'has_heart_condition', 'has_thyroid_disorder', 'has_arthritis', 'has_gastric_issues',
            'allergies', 'mobile_number',
            'specializations', 'languages_spoken', 'professional_title', 'qualification'
        ]

    def get_specializations(self, obj):
        from user.serializers import sanitize_json_string_list
        nutri_profile = getattr(obj, 'nutritionist_profile', None)
        return sanitize_json_string_list(nutri_profile.specializations) if nutri_profile else []

    def get_languages_spoken(self, obj):
        from user.serializers import sanitize_json_string_list
        nutri_profile = getattr(obj, 'nutritionist_profile', None)
        return sanitize_json_string_list(nutri_profile.languages_spoken) if nutri_profile else []


class LabReportSerializer1(serializers.ModelSerializer):
    """
    Serializer for the LabReport model.
    """
    class Meta:
        model = LabReport
        # List all fields you want to expose from the lab report
        fields = [
            'id', 'report_date', 'weight_kg', 'height_cm', 'waist_circumference_cm',
            'blood_pressure_systolic', 'blood_pressure_diastolic',
            'fasting_blood_sugar', 'postprandial_sugar', 'hba1c',
            'ldl_cholesterol', 'hdl_cholesterol', 'triglycerides', 'crp', 'esr',
            'uric_acid', 'creatinine', 'urea', 'alt', 'ast', 'vitamin_d3',
            'vitamin_b12', 'tsh','report_file'
        ]


class PatientProfileSerializer1(serializers.ModelSerializer):
    """
    Serializer for the UserProfile model, designed for nutritionist view.
    """
    # Nest the user's basic info directly
    email = serializers.EmailField(source='user.email', read_only=True)
    full_name = serializers.CharField(source='user.full_name', read_only=True)
    bmi = serializers.FloatField(read_only=True)

    class Meta:
        model = UserProfile
        # List all fields from UserProfile you want to show
        fields = [
            'email', 'full_name', 'date_of_birth', 'gender', 'occupation',
            'height_cm', 'weight_kg', 'bmi', 'activity_level', 'goal',
            'diet_type', 'allergies', 'is_diabetic', 'is_hypertensive',
            'has_heart_condition', 'has_thyroid_disorder', 'has_arthritis',
            'has_gastric_issues', 'other_chronic_condition', 'family_history'
        ]
        read_only_fields = ['email', 'full_name', 'bmi']

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            mutable_data = data.copy()
        elif hasattr(data, 'dict'):
            mutable_data = data.dict()
        else:
            mutable_data = dict(data)

        # Clean empty strings and null-like strings for nullable fields
        nullable_fields = ['date_of_birth', 'height_cm', 'weight_kg', 'country', 'state', 'city', 'mobile_number', 'occupation']
        for f in nullable_fields:
            if f in mutable_data and mutable_data[f] in ['', 'null', 'None', 'undefined']:
                mutable_data[f] = None

        # Convert numeric strings
        if mutable_data.get('weight_kg') is not None and str(mutable_data.get('weight_kg')).strip() != '':
            try:
                mutable_data['weight_kg'] = float(mutable_data['weight_kg'])
            except (ValueError, TypeError):
                pass

        if mutable_data.get('height_cm') is not None and str(mutable_data.get('height_cm')).strip() != '':
            try:
                mutable_data['height_cm'] = float(mutable_data['height_cm'])
            except (ValueError, TypeError):
                pass

        # Normalize choices
        if 'gender' in mutable_data and mutable_data['gender']:
            mutable_data['gender'] = str(mutable_data['gender']).strip().lower()
        elif 'gender' in mutable_data and not mutable_data['gender']:
            mutable_data.pop('gender', None)

        if 'goal' in mutable_data and mutable_data['goal']:
            goal_val = str(mutable_data['goal']).strip().lower().replace('_', ' ')
            if 'loss' in goal_val or 'lose' in goal_val or 'decrease' in goal_val or 'cut' in goal_val:
                mutable_data['goal'] = 'Lose Weight'
            elif 'gain' in goal_val or 'increase' in goal_val or 'bulk' in goal_val:
                mutable_data['goal'] = 'Gain Weight'
            elif 'maintain' in goal_val or 'maintenance' in goal_val or 'keep' in goal_val:
                mutable_data['goal'] = 'Maintain Weight'
            else:
                for valid_choice in [
                    'Maintain Weight', 'Lose Weight', 'Gain Weight',
                    'Control Blood Sugar', 'Control Blood Pressure',
                    'Improve Heart Health', 'Thyroid & Hormonal Balance',
                    'Improve Gut & Digestion', 'PCOS / PCOD Management',
                    'General Wellness',
                ]:
                    if goal_val == valid_choice.lower():
                        mutable_data['goal'] = valid_choice
                        break
        elif 'goal' in mutable_data and not mutable_data['goal']:
            mutable_data['goal'] = None

        if 'activity_level' in mutable_data and mutable_data['activity_level']:
            act_val = str(mutable_data['activity_level']).strip().lower().replace('_', ' ')
            if 'sedentary' in act_val:
                mutable_data['activity_level'] = 'Sedentary'
            elif 'light' in act_val:
                mutable_data['activity_level'] = 'Lightly Active'
            elif 'mod' in act_val:
                mutable_data['activity_level'] = 'Moderately Active'
            elif 'extra' in act_val:
                mutable_data['activity_level'] = 'Extra Active'
            elif 'very' in act_val:
                mutable_data['activity_level'] = 'Very Active'
            elif 'active' in act_val:
                mutable_data['activity_level'] = 'Moderately Active'
            else:
                for valid_choice in ['Sedentary', 'Lightly Active', 'Moderately Active', 'Very Active', 'Extra Active']:
                    if act_val == valid_choice.lower():
                        mutable_data['activity_level'] = valid_choice
                        break
        elif 'activity_level' in mutable_data and not mutable_data['activity_level']:
            mutable_data['activity_level'] = None

        if 'diet_type' in mutable_data and mutable_data['diet_type']:
            dt_val = str(mutable_data['diet_type']).strip().lower().replace('_', ' ')
            if 'non' in dt_val:
                mutable_data['diet_type'] = 'Non Vegetarian'
            elif 'veg' in dt_val and 'non' not in dt_val:
                mutable_data['diet_type'] = 'Vegetarian'
            elif 'vegan' in dt_val:
                mutable_data['diet_type'] = 'Vegan'
            elif 'eggetarian' in dt_val:
                mutable_data['diet_type'] = 'Eggetarian'
            elif 'keto' in dt_val:
                mutable_data['diet_type'] = 'Keto'
        elif 'diet_type' in mutable_data and not mutable_data['diet_type']:
            mutable_data.pop('diet_type', None)

        return super().to_internal_value(mutable_data)

class UserMealSerializer1(serializers.ModelSerializer):
    """
    Serializer for patient's meal logs.
    """
    food_item_name = serializers.CharField(source='food_item.name', read_only=True, default='')

    class Meta:
        model = UserMeal
        fields = [
            'id', 'food_item_name', 'food_name', 'quantity', 'unit', 'meal_type',
            'consumed_at', 'date', 'calories', 'protein', 'carbs', 'fats'
        ]


class DietRecommendationWithPatientSerializer1(serializers.ModelSerializer):
    """
    Serializer for DietRecommendation that includes patient details and status.
    """
    patient_info = UserSerializer(source='user', read_only=True)
    
    class Meta:
        model = DietRecommendation
        fields = [
            'id', 'for_week_starting', 'status', 'is_deleted', 'created_at', 'updated_at',
            'patient_info', 'meals', 'nutritionist_comment', 'approved_for_retraining',
            'nutritionist_retraining_notes', 'reviewed_by'
        ]
####################################################################----------------------------------------##########################



####--------patient Create Serializer-----------------######

class LabReportSerializer(serializers.ModelSerializer):
    report_file = serializers.FileField(required=False, allow_null=True)

    class Meta:
        model = LabReport
        exclude = ['user']

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            mutable_data = data.copy()
        elif hasattr(data, 'dict'):
            mutable_data = data.dict()
        else:
            mutable_data = dict(data)

        # Sanitize report_date
        if mutable_data.get('report_date') in ['', 'null', 'None', 'undefined', None]:
            mutable_data.pop('report_date', None)

        # Sanitize report_file
        rf = mutable_data.get('report_file')
        if rf in ['', 'null', 'None', 'undefined', None] or isinstance(rf, str):
            mutable_data.pop('report_file', None)

        # Sanitize all numeric fields
        int_fields = ['blood_pressure_systolic', 'blood_pressure_diastolic']
        for int_f in int_fields:
            if int_f in mutable_data:
                val = mutable_data[int_f]
                if val in ['', 'null', 'None', 'undefined', None]:
                    mutable_data.pop(int_f, None)
                else:
                    try:
                        mutable_data[int_f] = int(round(float(val)))
                    except (ValueError, TypeError):
                        mutable_data.pop(int_f, None)

        num_fields = [
            'weight_kg', 'height_cm', 'waist_circumference_cm',
            'fasting_blood_sugar', 'postprandial_sugar', 'hba1c',
            'ldl_cholesterol', 'hdl_cholesterol', 'triglycerides', 'crp', 'esr',
            'uric_acid', 'creatinine', 'urea', 'alt', 'ast', 'vitamin_d3',
            'vitamin_b12', 'tsh'
        ]
        for nf in num_fields:
            if nf in mutable_data:
                val = mutable_data[nf]
                if val in ['', 'null', 'None', 'undefined', None]:
                    mutable_data.pop(nf, None)
                else:
                    try:
                        mutable_data[nf] = float(val)
                    except (ValueError, TypeError):
                        mutable_data.pop(nf, None)

        return super().to_internal_value(mutable_data)


class CreatePatientSerializer(serializers.Serializer):
    # User fields
    email = serializers.EmailField(
        max_length=254,
        error_messages={'max_length': 'Email address cannot exceed 254 characters.'}
    )
    full_name = serializers.CharField(
        max_length=255,
        error_messages={'max_length': 'Full name cannot exceed 255 characters.'}
    )
    password = serializers.CharField(
        write_only=True, required=False, default="Default@123",
        max_length=128,
        error_messages={'max_length': 'Password cannot exceed 128 characters.'}
    )

    # Profile fields
    date_of_birth = serializers.DateField(required=False)
    gender = serializers.ChoiceField(choices=[("male", "Male"), ("female", "Female"), ("other", "Other")], required=False)
    mobile_number = serializers.CharField(
        required=False, allow_blank=True, max_length=15,
        error_messages={'max_length': 'Mobile number cannot exceed 15 characters.'}
    )
    country = serializers.CharField(
        required=False, allow_blank=True, max_length=100,
        error_messages={'max_length': 'Country cannot exceed 100 characters.'}
    )
    state = serializers.CharField(
        required=False, allow_blank=True, max_length=100,
        error_messages={'max_length': 'State cannot exceed 100 characters.'}
    )
    occupation = serializers.CharField(
        required=False, allow_blank=True, max_length=100,
        error_messages={'max_length': 'Occupation cannot exceed 100 characters.'}
    )
    height_cm = serializers.FloatField(required=False)
    weight_kg = serializers.FloatField(required=False)
    activity_level = serializers.ChoiceField(choices=[
        ("sedentary", "Sedentary (little or no exercise)"),
        ("lightly_active", "Lightly Active (light exercise/sports 1-3 days/week)"),
        ("moderately_active", "Moderately Active (moderate exercise/sports 3-5 days/week)"),
        ("very_active", "Very Active (hard exercise/sports 6-7 days a week)"),
        ("extra_active", "Extra Active (very hard exercise/physical job)"),
    ], required=False)
    goal = serializers.ChoiceField(choices=[
        ("lose_weight", "Lose Weight"),
        ("maintain", "Maintain Weight"),
        ("gain_weight", "Gain Weight")
    ], required=False)
    diet_type = serializers.ChoiceField(choices=[
        ("vegetarian", "Vegetarian"), ("non_vegetarian", "Non-Vegetarian"),
        ("vegan", "Vegan"), ("eggetarian", "Eggetarian"),
        ("keto", "Keto"), ("other", "Other"),
    ], required=False, default="other")
    allergies = serializers.CharField(required=False, allow_blank=True)
    is_diabetic = serializers.BooleanField(required=False)
    is_hypertensive = serializers.BooleanField(required=False)
    has_heart_condition = serializers.BooleanField(required=False)
    has_thyroid_disorder = serializers.BooleanField(required=False)
    has_arthritis = serializers.BooleanField(required=False)
    has_gastric_issues = serializers.BooleanField(required=False)
    other_chronic_condition = serializers.CharField(required=False, allow_blank=True)
    family_history = serializers.CharField(required=False, allow_blank=True)

    # Optional nested LabReport
    lab_report = LabReportSerializer(required=False)

    def validate_email(self, value):
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("A user with this email address already exists.")
        return normalized

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            mutable_data = data.copy()
        elif hasattr(data, 'dict'):
            mutable_data = data.dict()
        else:
            mutable_data = dict(data)

        # Flatten nested profile dict if supplied
        if 'profile' in mutable_data and isinstance(mutable_data['profile'], dict):
            prof = mutable_data.pop('profile')
            for k, v in prof.items():
                if k not in mutable_data:
                    mutable_data[k] = v

        # Flatten latest_lab_report key if supplied
        if 'latest_lab_report' in mutable_data and isinstance(mutable_data['latest_lab_report'], dict):
            mutable_data['lab_report'] = mutable_data.pop('latest_lab_report')

        # Collect dot-notation keys for lab_report (e.g. from FormData)
        lab_report_dict = mutable_data.get('lab_report')
        if not isinstance(lab_report_dict, dict):
            lab_report_dict = {}

        dot_keys = [k for k in mutable_data.keys() if k.startswith('lab_report.')]
        for dk in dot_keys:
            sub_k = dk.split('lab_report.', 1)[1]
            lab_report_dict[sub_k] = mutable_data.pop(dk)

        if lab_report_dict:
            # Clean empty strings from lab_report_dict
            cleaned_lr = {}
            for lrk, lrv in lab_report_dict.items():
                if lrv not in ['', 'null', 'None', 'undefined', None]:
                    cleaned_lr[lrk] = lrv
            if cleaned_lr:
                mutable_data['lab_report'] = cleaned_lr
            else:
                mutable_data.pop('lab_report', None)

        if mutable_data.get('date_of_birth') in ['', 'null', 'None', 'undefined']:
            mutable_data.pop('date_of_birth', None)
        if mutable_data.get('height_cm') in ['', 'null', 'None', 'undefined', None]:
            mutable_data.pop('height_cm', None)
        if mutable_data.get('weight_kg') in ['', 'null', 'None', 'undefined', None]:
            mutable_data.pop('weight_kg', None)

        for b_field in [
            'is_diabetic', 'is_hypertensive', 'has_heart_condition',
            'has_thyroid_disorder', 'has_arthritis', 'has_gastric_issues'
        ]:
            if b_field in mutable_data:
                val = mutable_data[b_field]
                if isinstance(val, str):
                    mutable_data[b_field] = val.lower() in ('true', '1', 'yes')

        return super().to_internal_value(mutable_data)

    def create(self, validated_data):
        lab_data = validated_data.pop("lab_report", None)
        password = validated_data.pop("password", "Default@123")

        # Split user and profile fields
        user_fields = {
            "email": validated_data.pop("email"),
            "full_name": validated_data.pop("full_name"),
        }

        profile_fields = validated_data

        # Create User
        user = User.objects.create_user(**user_fields, password=password)

        # Create Profile
        UserProfile.objects.create(user=user, **profile_fields)

        # Optional Lab Report
        if lab_data and any(v is not None for v in lab_data.values()):
            LabReport.objects.create(user=user, **lab_data)

        return user
    


























class UserInfoSerializer(serializers.ModelSerializer):
    """
    A simple serializer to represent user information in nested responses.
    """
    class Meta:
        model = User
        fields = ['id', 'email', 'full_name', 'role']

class DietRecommendationDetailSerializer(serializers.ModelSerializer):
    """
    Provides a complete, detailed representation of a DietRecommendation,
    including nested user information and human-readable choices.
    """
    # Use the nested serializer for the 'user' field
    user = UserInfoSerializer(read_only=True)
    
    # Use a method field to show the display name of the status (e.g., "Pending Review")
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    
    # Use the nested serializer for the 'reviewed_by' field for clarity
    reviewed_by = UserInfoSerializer(read_only=True)

    class Meta:
        model = DietRecommendation
        fields = [
            # Core Fields
            'id',
            'user',
            'for_week_starting',
            'meals',
            
            # Review & Workflow Fields
            'status',
            'status_display', # Human-readable status
            'is_deleted',
            'nutritionist_comment',
            'reviewed_by',
            
            # Retraining Pipeline Fields
            'user_profile_snapshot',
            'original_ai_plan',
            'approved_for_retraining',
            'nutritionist_retraining_notes',
            'was_used_for_retraining',
            
            # Timestamps
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'user', 'user_profile_snapshot', 'original_ai_plan',
            'was_used_for_retraining', 'created_at', 'updated_at'
        ]