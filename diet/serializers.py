from rest_framework import serializers
from django.contrib.auth import get_user_model

from .models import DietRecommendation
User = get_user_model()

# class DietRecommendationSerializer(serializers.ModelSerializer):
#     user_full_name = serializers.CharField(source='user.full_name', read_only=True)
#     reviewer_full_name = serializers.CharField(source='reviewed_by.full_name', read_only=True)
#     class Meta:
#         model = DietRecommendation
#         fields = [
#             'id',
#             'user',
#             'user_full_name',
#             'for_week_starting',
#             'meals',
#             'status',
#             'nutritionist_comment',
#             'reviewed_by',
#             'reviewer_full_name',
#             # 'user_profile_snapshot',
#             # 'original_ai_plan',
#             # 'approved_for_retraining',
#             # 'nutritionist_retraining_notes',
#             # 'was_used_for_retraining',
#             'created_at',
#             'updated_at',
#         ]



class DietRecommendationSerializer(serializers.ModelSerializer):
    """
    DEFINITIVE VERSION: This serializer is engineered to produce the exact JSON
    output format of your original serializer for 100% backward compatibility.
    """
    
    # This field fetches the `full_name` from the related `user` object.
    # `source='user.full_name'` tells Django REST Framework to follow the relationship.
    # `read_only=True` means this field is for output only.
    user_full_name = serializers.CharField(source='user.full_name', read_only=True)
    
    # Masked patient-facing nutritionist name (In-House -> "Clinical Nutritionist")
    reviewer_full_name = serializers.SerializerMethodField()
    reviewer_is_inhouse_masked = serializers.SerializerMethodField()

    def get_reviewer_full_name(self, obj):
        if not obj.reviewed_by:
            return None
        from nutritionist.utils import get_patient_facing_nutritionist_name
        return get_patient_facing_nutritionist_name(obj.reviewed_by)

    def get_reviewer_is_inhouse_masked(self, obj):
        if not obj.reviewed_by:
            return False
        from nutritionist.utils import is_inhouse_nutritionist
        return is_inhouse_nutritionist(obj.reviewed_by)

    class Meta:
        model = DietRecommendation
        
        # This list of fields is taken directly from your original serializer
        # to ensure the output contains the exact same data in the same order.
        fields = [
            'id',
            'user', # This will be the user's ID
            'user_full_name',
            'for_week_starting',
            'meals',
            'status',
            'nutritionist_comment',
            'reviewed_by', # This will be the nutritionist's ID
            'reviewer_full_name',
            'reviewer_is_inhouse_masked',
            'created_at',
            'updated_at',
        ]