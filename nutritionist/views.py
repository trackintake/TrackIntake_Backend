from datetime import date, datetime, time
from concurrent.futures import ThreadPoolExecutor
import copy
import traceback

from django.contrib.auth import get_user_model
from django.contrib.postgres.search import TrigramSimilarity
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.timezone import now

from django.http import HttpResponse
from rest_framework import filters, generics, permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from django_filters.rest_framework import DjangoFilterBackend

from subscriptions.models import Plan, UserSubscription
from subscriptions.services import activate_plan_for_user, check_patient_ai_diet_access

from nutritionist.models import PatientAssignment, NutritionistProfile
from nutritionist.permissions import IsVerifiedNutritionist

from diet.models import DietRecommendation
from diet.serializers import DietRecommendationSerializer
from diet.tasks import generate_ai_diet_task

from userProfile.models import LabReport, UserProfile
from userProfile.serializers import UserProfileSerializer

from userFood.models import FoodItem, UserMeal
from features.models import WeightLog, WaterIntakeLog
from features.serializers import WeightLogSerializer, WaterIntakeLogSerializer
from userProfile.views import sync_weight_log_from_profile

from user.models import User
from user.serializers import sanitize_json_string_list

from utils.gemini import fetch_nutrition_from_gemini, food_search_gemini
from utils.utils import calculate_target_nutrients
from utils.generative import (
    generate_ai_plan_for_patient,
    calculate_single_meal_nutrition_gemini,
    _serialize_user_profile,
    _serialize_lab_report,
    _calculate_target_nutrients,
)
from utils.pagination import StandardResultsSetPagination

# from ml_model.src.generator import generate_diet_plan

from .models import PatientAssignment
from .serializers import (
    CreatePatientSerializer,
    DietRecommendationDetailSerializer,
    UserSerializer1,
    PatientProfileSerializer1,
    UserMealSerializer1,
    DietRecommendationWithPatientSerializer1,
    LabReportSerializer,
)
from .bulk_upload import generate_patient_template_excel, process_patient_bulk_upload

User = get_user_model()
executor = ThreadPoolExecutor(max_workers=2)
FUZZY_MATCH_THRESHOLD = 0.9


# ==============================================================================
# Permission Classes
# ==============================================================================

class IsNutritionist(permissions.BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'nutritionist'


class IsPatient(permissions.BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'user'


# ==============================================================================
# Nutritionist — User & Patient Management
# ==============================================================================

class UserListForNutritionistView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = UserSerializer1
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['is_active']
    search_fields = ['email', 'full_name']
    ordering_fields = ['date_joined', 'full_name']

    def get_queryset(self):
        return User.objects.filter(role='user').select_related('userprofile').order_by('-date_joined')


class AssignPatientAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def post(self, request, *args, **kwargs):
        patient_id = request.data.get('patient_id')
        if not patient_id:
            return Response({'error': 'patient_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

        # Check practitioner active capacity limit
        from subscriptions.permissions import check_nutritionist_patient_capacity
        can_add, current_count, max_limit, err_msg = check_nutritionist_patient_capacity(request.user)
        if not can_add:
            return Response({
                'error': err_msg,
                'detail': err_msg,
                'upgrade_required': True,
                'current_count': current_count,
                'max_limit': max_limit
            }, status=status.HTTP_403_FORBIDDEN)

        try:
            patient = User.objects.get(id=patient_id, role='user')
            assignment, created = PatientAssignment.objects.get_or_create(
                nutritionist=request.user,
                patient=patient
            )
            message = 'Patient assigned successfully.' if created else 'Patient was already assigned.'
            return Response({'message': message}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
        except User.DoesNotExist:
            return Response({'error': 'Patient with the given ID not found.'}, status=status.HTTP_404_NOT_FOUND)


class AssignedPatientsView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = UserSerializer1
    pagination_class = None
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ['email']
    search_fields = ['full_name', 'email']

    def get_queryset(self):
        assigned_patient_ids = PatientAssignment.objects.filter(
            nutritionist=self.request.user
        ).values_list('patient_id', flat=True)
        return User.objects.filter(id__in=assigned_patient_ids).select_related('userprofile', 'nutritionist_profile').order_by('-id')

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(queryset, many=True)
        data = list(serializer.data)

        from .models import NutritionistPackagePurchase
        from appointments.models import Appointment
        today = timezone.localdate()
        NutritionistPackagePurchase.objects.filter(
            nutritionist=request.user,
            status=NutritionistPackagePurchase.Status.ACTIVE,
            end_date__lt=today,
        ).update(status=NutritionistPackagePurchase.Status.EXPIRED)

        purchases = NutritionistPackagePurchase.objects.filter(
            nutritionist=request.user,
            payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
        ).order_by("-created_at")

        appt_patient_ids = set(
            Appointment.objects.filter(nutritionist=request.user)
            .exclude(status="CANCELLED")
            .values_list("patient_id", flat=True)
        )

        pkg_by_patient = {}
        for p in purchases:
            if p.patient_id not in pkg_by_patient:
                rem_days = max(0, (p.end_date - today).days) if p.end_date and p.end_date >= today else 0
                pkg_by_patient[p.patient_id] = {
                    "id": p.id,
                    "package_id": p.package_id,
                    "package_title": p.package_title,
                    "amount": float(p.amount or 0),
                    "duration_days": p.package_duration_days,
                    "status": p.status,
                    "start_date": str(p.start_date) if p.start_date else None,
                    "end_date": str(p.end_date) if p.end_date else None,
                    "remaining_days": rem_days,
                }

        for item in data:
            pid = item.get("id")
            pkg_info = pkg_by_patient.get(pid)
            has_pkg = bool(pkg_info)
            has_appt = pid in appt_patient_ids
            item["active_package"] = pkg_info
            item["has_purchased_package"] = has_pkg
            item["has_appointment"] = has_appt
            if has_pkg and has_appt:
                item["client_source"] = "BOTH"
            elif has_pkg:
                item["client_source"] = "PACKAGE"
            elif has_appt:
                item["client_source"] = "APPOINTMENT"
            else:
                item["client_source"] = "ASSIGNED"

        return Response(data)


class NutritionistCreatePatientView(generics.GenericAPIView):
    serializer_class = CreatePatientSerializer
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, *args, **kwargs):
        if request.user.role != "nutritionist":
            return Response({"detail": "Only nutritionists can create patients."}, status=403)

        # Check practitioner active capacity limit
        from subscriptions.permissions import check_nutritionist_patient_capacity
        can_add, current_count, max_limit, err_msg = check_nutritionist_patient_capacity(request.user)
        if not can_add:
            return Response({
                'error': err_msg,
                'detail': err_msg,
                'upgrade_required': True,
                'current_count': current_count,
                'max_limit': max_limit
            }, status=status.HTTP_403_FORBIDDEN)

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            with transaction.atomic():
                user = serializer.save()
                PatientAssignment.objects.update_or_create(
                    patient=user,
                    defaults={'nutritionist': request.user}
                )
                from subscriptions.services import assign_free_plan_if_none
                assign_free_plan_if_none(user)

                user_data = UserSerializer1(user).data
                return Response(
                    {
                        "detail": "Patient created and assigned successfully.",
                        "message": "Patient created and assigned successfully.",
                        **user_data
                    },
                    status=201
                )
        except Exception as e:
            err_str = str(e)
            if "value too long" in err_str.lower() or "varying(255)" in err_str:
                err_str = "One or more patient details exceed the maximum allowed length (255 characters). Please shorten your input."
            return Response({"detail": err_str, "error": err_str}, status=400)


class DownloadPatientTemplateView(APIView):
    """
    Downloads the pre-filled Excel template (.xlsx) with column headers,
    required field markers, and 10 realistic example patient records.
    """
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def get(self, request, *args, **kwargs):
        from subscriptions.permissions import check_nutritionist_feature
        allowed, err_msg, plan_name = check_nutritionist_feature(request.user, "nutri_bulk_upload_allowed")
        if not allowed:
            return Response({"detail": err_msg, "error": err_msg, "upgrade_required": True, "feature": "nutri_bulk_upload_allowed", "current_plan": plan_name}, status=status.HTTP_403_FORBIDDEN)

        try:
            excel_content = generate_patient_template_excel()
            response = HttpResponse(
                excel_content,
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = 'attachment; filename="trackintake_patient_import_template.xlsx"'
            response['Access-Control-Expose-Headers'] = 'Content-Disposition'
            return response
        except Exception as e:
            return Response({"detail": f"Failed to generate template: {str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class BulkUploadPatientsView(APIView):
    """
    Accepts an Excel (.xlsx/.xls) file and bulk creates up to 1000s of patients,
    attaches profiles & lab reports, and links them to the requesting nutritionist.
    """
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def post(self, request, *args, **kwargs):
        from subscriptions.permissions import check_nutritionist_feature
        allowed, err_msg, plan_name = check_nutritionist_feature(request.user, "nutri_bulk_upload_allowed")
        if not allowed:
            return Response({"detail": err_msg, "error": err_msg, "upgrade_required": True, "feature": "nutri_bulk_upload_allowed", "current_plan": plan_name}, status=status.HTTP_403_FORBIDDEN)

        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response(
                {"detail": "No file uploaded. Please upload a valid .xlsx Excel file."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not uploaded_file.name.lower().endswith(('.xlsx', '.xls')):
            return Response(
                {"detail": "Invalid file format. Only .xlsx or .xls files are supported."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            result = process_patient_bulk_upload(uploaded_file, request.user)
            if not result.get("success", True):
                return Response(result, status=status.HTTP_400_BAD_REQUEST)

            status_code = status.HTTP_201_CREATED if result["created_count"] > 0 else status.HTTP_200_OK
            return Response(result, status=status_code)
        except Exception as e:
            return Response(
                {"detail": f"An error occurred while processing bulk upload: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


# ==============================================================================
# Nutritionist — Patient Profile & Lab Reports
# ==============================================================================

class PatientProfileDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    class PatientProfileSerializer1(serializers.ModelSerializer):
        email = serializers.EmailField(source='user.email', read_only=True)
        full_name = serializers.CharField(source='user.full_name', read_only=True)
        bmi = serializers.FloatField(read_only=True)

        class Meta:
            model = UserProfile
            fields = [
                'email', 'full_name', 'mobile_number', 'date_of_birth', 'gender', 'occupation',
                'height_cm', 'weight_kg', 'bmi', 'activity_level', 'goal',
                'diet_type', 'allergies', 'is_diabetic', 'is_hypertensive',
                'has_heart_condition', 'has_thyroid_disorder', 'has_arthritis',
                'has_gastric_issues', 'other_chronic_condition', 'family_history'
            ]
            read_only_fields = ['email', 'full_name', 'bmi']

        def to_representation(self, instance):
            ret = super().to_representation(instance)
            if not ret.get('mobile_number'):
                user_phone = getattr(instance.user, 'phone_number', None)
                if user_phone:
                    ret['mobile_number'] = user_phone
            return ret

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

            # Map common goal representations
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

            # Map common activity_level representations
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

            # Map diet_type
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

    def get(self, request, patient_id):
        if not PatientAssignment.objects.filter(nutritionist=request.user, patient_id=patient_id).exists():
            return Response({'error': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            user_profile = UserProfile.objects.select_related('user').get(user_id=patient_id)
        except UserProfile.DoesNotExist:
            try:
                patient_user = User.objects.get(pk=patient_id)
                user_profile, _ = UserProfile.objects.get_or_create(user=patient_user)
            except User.DoesNotExist:
                return Response({'error': 'Patient profile not found.'}, status=status.HTTP_404_NOT_FOUND)

        profile_serializer = self.PatientProfileSerializer1(user_profile)

        lab_report_data = None
        latest_lab_report = LabReport.objects.filter(user_id=patient_id).order_by('-report_date').first()
        if latest_lab_report:
            lab_report_data = LabReportSerializer(latest_lab_report).data

        return Response({
            'profile': profile_serializer.data,
            'latest_lab_report': lab_report_data,
            'diet_access': {
                'allowed': True,
                'reason': None,
            }
        }, status=status.HTTP_200_OK)

    def put(self, request, patient_id):
        if not PatientAssignment.objects.filter(nutritionist=request.user, patient_id=patient_id).exists():
            return Response({'error': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            user_profile = UserProfile.objects.get(user_id=patient_id)
        except UserProfile.DoesNotExist:
            return Response({'error': 'Patient profile not found.'}, status=status.HTTP_404_NOT_FOUND)

        serializer = self.PatientProfileSerializer1(instance=user_profile, data=request.data, partial=True)
        if serializer.is_valid():
            profile_obj = serializer.save()
            if 'weight_kg' in request.data and profile_obj.weight_kg is not None:
                sync_weight_log_from_profile(user_profile.user, profile_obj.weight_kg)
            return Response(self.PatientProfileSerializer1(profile_obj).data, status=status.HTTP_200_OK)
        return Response({"detail": "Failed to update profile.", "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


class PatientLabReportsView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = LabReportSerializer
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['report_date']
    ordering_fields = ['report_date']

    def get_queryset(self):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        return LabReport.objects.filter(user_id=patient_id).order_by('-report_date')


class PatientLabReportListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = LabReportSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['report_date']
    ordering_fields = ['report_date']

    def get_queryset(self):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        return LabReport.objects.filter(user_id=patient_id).order_by('-report_date')

    def create(self, request, *args, **kwargs):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=request.user, patient_id=patient_id).exists():
            return Response({'error': 'You are not assigned to this patient.', 'detail': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)
        from subscriptions.permissions import check_nutritionist_feature
        allowed, err_msg, plan_name = check_nutritionist_feature(request.user, "nutri_lab_reports_allowed")
        if not allowed:
            return Response({
                "error": err_msg,
                "detail": err_msg,
                "upgrade_required": True,
                "feature": "nutri_lab_reports_allowed",
                "current_plan": plan_name
            }, status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        try:
            patient_user = User.objects.get(pk=patient_id)
        except User.DoesNotExist:
            raise NotFound("Patient not found.")
        serializer.save(user=patient_user)


class PatientLabReportDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = LabReportSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    lookup_field = 'pk'

    def get_queryset(self):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        return LabReport.objects.filter(user_id=patient_id)

    def update(self, request, *args, **kwargs):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=request.user, patient_id=patient_id).exists():
            return Response({'error': 'You are not assigned to this patient.', 'detail': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)
        from subscriptions.permissions import check_nutritionist_feature
        allowed, err_msg, plan_name = check_nutritionist_feature(request.user, "nutri_lab_reports_allowed")
        if not allowed:
            return Response({
                "error": err_msg,
                "detail": err_msg,
                "upgrade_required": True,
                "feature": "nutri_lab_reports_allowed",
                "current_plan": plan_name
            }, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=request.user, patient_id=patient_id).exists():
            return Response({'error': 'You are not assigned to this patient.', 'detail': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)
        from subscriptions.permissions import check_nutritionist_feature
        allowed, err_msg, plan_name = check_nutritionist_feature(request.user, "nutri_lab_reports_allowed")
        if not allowed:
            return Response({
                "error": err_msg,
                "detail": err_msg,
                "upgrade_required": True,
                "feature": "nutri_lab_reports_allowed",
                "current_plan": plan_name
            }, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


# ==============================================================================
# Nutritionist — Meal Logs & Nutrition Summary
# ==============================================================================

class PatientMealLogView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = UserMealSerializer1
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter, filters.SearchFilter]
    filterset_fields = ['consumed_at', 'date']
    ordering_fields = ['consumed_at']
    ordering = ['-consumed_at']

    def get_queryset(self):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        return UserMeal.objects.filter(user_id=patient_id).select_related('food_item')


class PatientWeightLogView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = WeightLogSerializer
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['date']
    ordering_fields = ['date', 'time_logged']
    ordering = ['-date', '-time_logged']

    def get_queryset(self):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        qs = WeightLog.objects.filter(user_id=patient_id)
        date_param = self.request.query_params.get('date')
        if date_param:
            qs = qs.filter(date=date_param)
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')
        if start_date:
            qs = qs.filter(date__gte=start_date)
        if end_date:
            qs = qs.filter(date__lte=end_date)
        return qs


class PatientWaterLogView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = WaterIntakeLogSerializer
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['date']
    ordering_fields = ['date']
    ordering = ['-date']

    def get_queryset(self):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        qs = WaterIntakeLog.objects.filter(user_id=patient_id)
        date_param = self.request.query_params.get('date')
        if date_param:
            qs = qs.filter(date=date_param)
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')
        if start_date:
            qs = qs.filter(date__gte=start_date)
        if end_date:
            qs = qs.filter(date__lte=end_date)
        return qs




class PatientDailySummaryView(APIView):
    permission_classes = [IsAuthenticated, IsNutritionist]

    def get(self, request, patient_id):
        if not PatientAssignment.objects.filter(nutritionist=request.user, patient_id=patient_id).exists():
            return Response({'error': 'Not assigned to this patient.'}, status=403)

        date_str = request.query_params.get('date')
        if not date_str:
            return Response({"error": "A 'date' query parameter is required."}, status=400)

        target_date = parse_date(date_str)
        if not target_date:
            return Response({"error": "Invalid date format. Use YYYY-MM-DD"}, status=400)

        start_of_day = datetime.combine(target_date, time.min)
        end_of_day = datetime.combine(target_date, time.max)

        meals = UserMeal.objects.filter(user_id=patient_id, consumed_at__range=(start_of_day, end_of_day))
        totals = meals.aggregate(
            total_calories=Sum("calories", default=0),
            total_protein=Sum("protein", default=0),
            total_carbs=Sum("carbs", default=0),
            total_fats=Sum("fats", default=0),
            total_sugar=Sum("sugar", default=0),
            total_fiber=Sum("fiber", default=0),
        )

        water_logs = WaterIntakeLog.objects.filter(user_id=patient_id, date=target_date)
        total_water_ml = water_logs.aggregate(total=Sum("amount_ml"))["total"] or 0

        return Response({
            "patient_id": patient_id,
            "date": target_date,
            "water_ml": total_water_ml,
            **{k.replace("total_", ""): v for k, v in totals.items()}
        })


class TargetNutrientsForPatientView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def get(self, request, patient_id):
        if not PatientAssignment.objects.filter(nutritionist=request.user, patient_id=patient_id).exists():
            return Response({'error': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            current_date_str = request.query_params.get('current_date')
            today = parse_date(current_date_str) if current_date_str else date.today()

            profile = UserProfile.objects.get(user_id=patient_id)
            targets = calculate_target_nutrients(profile, current_date=today)
            return Response(targets, status=status.HTTP_200_OK)

        except UserProfile.DoesNotExist:
            return Response({'error': 'Patient profile not found.'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ==============================================================================
# Nutritionist — Diet Plan Management
# ==============================================================================

class NutritionistPatientDietRecommendationsView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = DietRecommendationWithPatientSerializer1

    def get_queryset(self):
        patient_id = self.kwargs['patient_id']
        if not PatientAssignment.objects.filter(nutritionist=self.request.user, patient_id=patient_id).exists():
            raise PermissionDenied("You are not assigned to this patient.")
        return DietRecommendation.objects.filter(user_id=patient_id).select_related('user', 'reviewed_by').order_by('-created_at')


class AllAssignedDietPlansListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = DietRecommendationWithPatientSerializer1
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['status']
    search_fields = ['user__full_name', 'user__email']
    ordering_fields = ['created_at', 'for_week_starting']
    ordering = ['-created_at']

    def get_queryset(self):
        assigned_patient_ids = PatientAssignment.objects.filter(
            nutritionist=self.request.user
        ).values_list('patient_id', flat=True)
        return DietRecommendation.objects.filter(user_id__in=assigned_patient_ids).select_related('user', 'reviewed_by')


class ApproveOrRejectDietView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def post(self, request, pk=None, *args, **kwargs):
        action = request.data.get("action")
        comment = request.data.get("comment", "")

        if action not in ["approved", "rejected"]:
            return Response({'error': 'Invalid action. Use "approved" or "rejected".'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            recommendation = DietRecommendation.objects.get(id=pk)
            if not PatientAssignment.objects.filter(nutritionist=request.user, patient=recommendation.user).exists():
                return Response({'error': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)

            recommendation.status = action
            recommendation.reviewed_by = request.user
            recommendation.nutritionist_comment = comment
            recommendation.save()
            return Response({'message': f'Diet plan has been {action}.'}, status=status.HTTP_200_OK)
        except DietRecommendation.DoesNotExist:
            return Response({'error': 'Recommendation not found'}, status=status.HTTP_404_NOT_FOUND)


class UpdateRetrainingFlagsView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def post(self, request, pk=None, recommendation_id=None, *args, **kwargs):
        plan_id = pk or recommendation_id
        notes = request.data.get("notes") or request.data.get("feedback") or request.data.get("comment", "")
        approved_raw = request.data.get("approved_for_retraining")
        if approved_raw is None:
            approved_raw = request.data.get("approved", True)

        if isinstance(approved_raw, str):
            approved_for_retraining = approved_raw.strip().lower() in ["true", "1", "yes"]
        else:
            approved_for_retraining = bool(approved_raw)

        try:
            recommendation = DietRecommendation.objects.get(id=plan_id)
            if not PatientAssignment.objects.filter(nutritionist=request.user, patient=recommendation.user).exists() and recommendation.reviewed_by != request.user:
                return Response({'error': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)

            recommendation.nutritionist_retraining_notes = notes
            recommendation.approved_for_retraining = approved_for_retraining
            recommendation.save(update_fields=['nutritionist_retraining_notes', 'approved_for_retraining', 'updated_at'])
            return Response({'message': 'Retraining feedback submitted successfully.'}, status=status.HTTP_200_OK)
        except DietRecommendation.DoesNotExist:
            return Response({'error': 'Recommendation not found.'}, status=status.HTTP_404_NOT_FOUND)


class EditDietPlanView(generics.GenericAPIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]
    serializer_class = DietRecommendationDetailSerializer
    queryset = DietRecommendation.objects.select_related('user', 'reviewed_by').all()

    def _extract_weight_or_quantity(self, text: str) -> float | None:
        if not text:
            return None
        import re
        # Match "100g", "100 gram", "100 grams", "100 gm", "100ml"
        m = re.search(r'(\d+(?:\.\d+)?)\s*(?:g|gram|grams|gm|ml)\b', text, re.IGNORECASE)
        if m:
            try:
                return float(m.group(1))
            except (ValueError, TypeError):
                pass
        # Match leading count e.g. "2 roti", "3 parathas"
        m = re.search(r'^\s*(\d+(?:\.\d+)?)\b', text)
        if m:
            try:
                return float(m.group(1))
            except (ValueError, TypeError):
                pass
        return None

    def _get_or_create_food_item(self, food_name: str):
        original_food_name = food_name.strip()
        if not original_food_name:
            return None

        # 1. Exact match in DB
        food = FoodItem.objects.filter(name__iexact=original_food_name).first()
        if food:
            return food

        # 2. Fuzzy match in DB
        if len(original_food_name.split()) > 1:
            try:
                food = FoodItem.objects.annotate(
                    similarity=TrigramSimilarity('name', original_food_name)
                ).filter(similarity__gt=0.65).order_by('-similarity').first()
                if food:
                    return food
            except Exception:
                pass

        # 3. Gemini Food Search
        try:
            gemini_food_item = food_search_gemini(original_food_name)
            if not gemini_food_item:
                return None

            if gemini_food_item.name.lower() != original_food_name.lower():
                existing_food = FoodItem.objects.filter(name__iexact=original_food_name).first()
                if existing_food:
                    try:
                        gemini_food_item.delete()
                    except Exception:
                        pass
                    return existing_food
                else:
                    try:
                        gemini_food_item.name = original_food_name[:150]
                        gemini_food_item.save(update_fields=['name'])
                    except Exception as save_err:
                        print(f"Warning saving gemini_food_item name: {save_err}")

            return gemini_food_item
        except Exception as e:
            print(f"❌ Error processing '{original_food_name}': {e}")
            return None

    def _format_food_for_plan(self, food: FoodItem, original_query: str = None) -> dict:
        return {
            "food_name": (original_query or food.name).strip(),
            "Gram_Equivalent": float(food.gram_equivalent or 100.0),
            "Calories": float(food.calories or 0.0),
            "Protein": float(food.protein or 0.0),
            "Carbs": float(food.carbs or 0.0),
            "Fats": float(food.fats or 0.0),
            "Fiber": float(food.fiber or 0.0),
            "Sugar": float(food.sugar or 0.0),
        }

    @transaction.atomic
    def patch(self, request, pk=None, recommendation_id=None, *args, **kwargs):
        from subscriptions.permissions import check_nutritionist_feature
        new_meals_data = request.data.get('meals')
        if new_meals_data and isinstance(new_meals_data, dict):
            allowed, err_msg, plan_name = check_nutritionist_feature(request.user, "nutri_manual_diet_allowed")
            if not allowed:
                return Response({
                    "error": err_msg,
                    "detail": err_msg,
                    "upgrade_required": True,
                    "feature": "nutri_manual_diet_allowed",
                    "current_plan": plan_name
                }, status=status.HTTP_403_FORBIDDEN)

        plan_id = pk or recommendation_id
        try:
            recommendation = DietRecommendation.objects.select_for_update().get(pk=plan_id)
        except DietRecommendation.DoesNotExist:
            return Response({'error': 'Recommendation not found.'}, status=status.HTTP_404_NOT_FOUND)

        new_meals_data = request.data.get('meals')
        if new_meals_data and isinstance(new_meals_data, dict):
            db_meals = copy.deepcopy(recommendation.meals or {})
            for day_key, meals_for_day in new_meals_data.items():
                if not isinstance(meals_for_day, dict):
                    continue
                normalized_day_key = day_key.strip().title()
                existing_key = next((k for k in db_meals if k.strip().title() == normalized_day_key), normalized_day_key)
                db_meals.setdefault(existing_key, {})

                for meal_slot, meal_info in meals_for_day.items():
                    food_name = meal_info.get("item") if isinstance(meal_info, dict) else (meal_info if isinstance(meal_info, str) else None)

                    # Find existing slot in db_meals (handling hyphen vs space differences)
                    existing_slot = next(
                        (k for k in db_meals[existing_key] if k.lower().replace("-", " ") == meal_slot.lower().replace("-", " ")),
                        meal_slot
                    )
                    existing_meal_data = db_meals[existing_key].get(existing_slot) or db_meals[existing_key].get(meal_slot) or {}

                    # Only pop/delete if the user explicitly submitted an empty string or clear
                    if food_name is None or (isinstance(food_name, str) and not food_name.strip()):
                        db_meals[existing_key].pop(existing_slot, None)
                        db_meals[existing_key].pop(meal_slot, None)
                        continue

                    food_name = food_name.strip()

                    # 1. Send this particular edited item to Gemini to calculate complete nutrition and portions
                    ai_meal = calculate_single_meal_nutrition_gemini(food_name, meal_context=existing_meal_data)

                    if ai_meal:
                        formatted = ai_meal
                    else:
                        food_item_obj = self._get_or_create_food_item(food_name)
                        if food_item_obj:
                            formatted = self._format_food_for_plan(food_item_obj, original_query=food_name)
                        else:
                            # Fallback: NEVER delete the meal! Intelligently preserve or scale portion
                            old_food_name = existing_meal_data.get("food_name") or ""
                            old_weight = self._extract_weight_or_quantity(old_food_name) or existing_meal_data.get("Gram_Equivalent")
                            new_weight = self._extract_weight_or_quantity(food_name)

                            ratio = 1.0
                            if old_weight and new_weight and old_weight > 0:
                                ratio = new_weight / old_weight

                            new_meal = copy.deepcopy(existing_meal_data)
                            new_meal["food_name"] = food_name

                            if 0.05 <= ratio <= 10.0 and ratio != 1.0:
                                if new_weight:
                                    new_meal["Gram_Equivalent"] = round(new_weight)
                                elif "Gram_Equivalent" in new_meal:
                                    new_meal["Gram_Equivalent"] = round(float(new_meal["Gram_Equivalent"] or 100) * ratio)

                                if "Calories" in new_meal:
                                    new_meal["Calories"] = max(5.0, round(float(new_meal["Calories"] or 0) * ratio, 1))
                                if "Protein" in new_meal:
                                    new_meal["Protein"] = round(float(new_meal["Protein"] or 0) * ratio, 1)
                                if "Carbs" in new_meal:
                                    new_meal["Carbs"] = round(float(new_meal["Carbs"] or 0) * ratio, 1)
                                if "Fats" in new_meal:
                                    new_meal["Fats"] = round(float(new_meal["Fats"] or 0) * ratio, 1)
                                if "Sugar" in new_meal:
                                    new_meal["Sugar"] = round(float(new_meal["Sugar"] or 0) * ratio, 1)
                                if "Fiber" in new_meal:
                                    new_meal["Fiber"] = round(float(new_meal["Fiber"] or 0) * ratio, 1)
                            elif not new_meal.get("Calories"):
                                new_meal.update({
                                    "Gram_Equivalent": new_weight or 100.0,
                                    "Calories": 200.0,
                                    "Protein": 10.0,
                                    "Carbs": 30.0,
                                    "Fats": 5.0,
                                    "Sugar": 3.0,
                                    "Fiber": 3.0,
                                })
                            formatted = new_meal

                    if existing_slot != meal_slot and existing_slot in db_meals[existing_key]:
                        db_meals[existing_key].pop(existing_slot, None)
                    db_meals[existing_key][meal_slot] = formatted

            recommendation.meals = db_meals

        new_suggestions = request.data.get('suggestions')
        if new_suggestions is not None and isinstance(new_suggestions, list):
            db_meals = copy.deepcopy(recommendation.meals or {})
            db_meals['suggestions'] = new_suggestions
            recommendation.meals = db_meals

        update_fields = ['meals', 'updated_at']

        if 'nutritionist_comment' in request.data:
            recommendation.nutritionist_comment = request.data['nutritionist_comment']
            update_fields.append('nutritionist_comment')

        if 'status' in request.data:
            recommendation.status = request.data['status']
            update_fields.append('status')
        elif new_meals_data:
            recommendation.status = 'pending'
            update_fields.append('status')

        if 'approved_for_retraining' in request.data:
            recommendation.approved_for_retraining = request.data['approved_for_retraining']
            update_fields.append('approved_for_retraining')

        if 'nutritionist_retraining_notes' in request.data:
            recommendation.nutritionist_retraining_notes = request.data['nutritionist_retraining_notes']
            update_fields.append('nutritionist_retraining_notes')

        recommendation.reviewed_by = request.user
        update_fields.append('reviewed_by')

        recommendation.save(update_fields=update_fields)

        serializer = self.get_serializer(recommendation)
        return Response({
            'message': 'Diet plan updated successfully.',
            'data': serializer.data
        }, status=status.HTTP_200_OK)


class ArchiveDietPlanView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def patch(self, request, pk=None, *args, **kwargs):
        return self._archive(request, pk)

    def post(self, request, pk=None, *args, **kwargs):
        return self._archive(request, pk)

    def _archive(self, request, pk):
        try:
            plan = DietRecommendation.objects.get(id=pk)
            if not PatientAssignment.objects.filter(nutritionist=request.user, patient=plan.user).exists() and plan.reviewed_by != request.user:
                return Response({'error': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)
            plan.is_deleted = True
            plan.status = 'disabled'
            plan.save(update_fields=['is_deleted', 'status', 'updated_at'])
            return Response({
                "message": "The diet plan has been successfully disabled.",
                "status": "disabled",
                "is_deleted": True
            }, status=status.HTTP_200_OK)
        except DietRecommendation.DoesNotExist:
            return Response({'error': 'Diet plan not found.'}, status=status.HTTP_404_NOT_FOUND)


class RestoreDietPlanView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsNutritionist]

    def patch(self, request, pk=None, *args, **kwargs):
        return self._restore(request, pk)

    def post(self, request, pk=None, *args, **kwargs):
        return self._restore(request, pk)

    def _restore(self, request, pk):
        try:
            plan = DietRecommendation.objects.get(id=pk)
            if not PatientAssignment.objects.filter(nutritionist=request.user, patient=plan.user).exists() and plan.reviewed_by != request.user:
                return Response({'error': 'You are not assigned to this patient.'}, status=status.HTTP_403_FORBIDDEN)
            plan.is_deleted = False
            plan.status = 'approved'
            plan.save(update_fields=['is_deleted', 'status', 'updated_at'])
            return Response({
                "message": "The diet plan has been successfully restored.",
                "status": "approved",
                "is_deleted": False
            }, status=status.HTTP_200_OK)
        except DietRecommendation.DoesNotExist:
            return Response({'error': 'Diet plan not found.'}, status=status.HTTP_404_NOT_FOUND)


# ==============================================================================
# Nutritionist — AI Plan Generation
# ==============================================================================

class GeneratePlanForPatientView(APIView):
    permission_classes = [
        permissions.IsAuthenticated,
        IsNutritionist,
        IsVerifiedNutritionist
    ]

    def post(self, request, patient_id):
        from subscriptions.permissions import check_nutritionist_feature
        allowed, err_msg, plan_name = check_nutritionist_feature(request.user, "nutri_ai_diet_allowed")
        if not allowed:
            return Response({
                "error": err_msg,
                "detail": err_msg,
                "upgrade_required": True,
                "feature": "nutri_ai_diet_allowed",
                "current_plan": plan_name
            }, status=status.HTTP_403_FORBIDDEN)

        try:
            patient = User.objects.get(id=patient_id, role="user")
        except User.DoesNotExist:
            return Response({"error": "Patient not found."}, status=404)

        if not PatientAssignment.objects.filter(nutritionist=request.user, patient=patient).exists():
            return Response({"error": "Not assigned."}, status=403)

        if DietRecommendation.objects.filter(user=patient, status__in=["pending", "generating"]).exists():
            return Response({"error": "Plan already generating or pending."}, status=409)

        start_date_str = request.data.get("start_date") or request.data.get("for_week_starting")
        today = timezone.localdate()
        if start_date_str:
            parsed_date = parse_date(str(start_date_str).strip())
            if not parsed_date:
                return Response(
                    {"error": "Invalid date format. Expected YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if parsed_date < today:
                return Response(
                    {"error": "Start date cannot be in the past. Please select today or a future date."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            plan_start_date = parsed_date
        else:
            plan_start_date = today

        placeholder = DietRecommendation.objects.create(
            user=patient,
            for_week_starting=plan_start_date,
            meals={},
            original_ai_plan={},
            status="generating",
            reviewed_by=request.user
        )

        executor.submit(self._generate_and_finalize_plan, placeholder.id, request.user.id)

        serializer = DietRecommendationSerializer(placeholder)
        return Response(serializer.data, status=201)

    def _generate_and_finalize_plan(self, plan_id, nutritionist_id):
        try:
            plan = DietRecommendation.objects.get(id=plan_id)
            patient = plan.user

            profile = UserProfile.objects.get(user=patient)
            report = LabReport.objects.filter(user=patient).order_by("-report_date").first()

            profile_dict = _serialize_user_profile(profile)
            report_dict = _serialize_lab_report(report)
            targets_dict = calculate_target_nutrients(profile)

            plan_json, error = generate_ai_plan_for_patient(profile_dict, report_dict, targets_dict)

            if error:
                plan.status = "failed"
                plan.save(update_fields=["status"])
                return

            plan.meals = plan_json
            plan.original_ai_plan = plan_json
            plan.status = "pending"
            plan.save(update_fields=["meals", "original_ai_plan", "status"])

        except Exception as e:
            print("Background AI Error:", e)
            try:
                plan = DietRecommendation.objects.get(id=plan_id)
                plan.status = "failed"
                plan.save(update_fields=["status"])
            except Exception:
                pass


# ==============================================================================
# Patient Views
# ==============================================================================

class MyAssignedNutritionistView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsPatient]

    def get(self, request, *args, **kwargs):
        assignments = list(
            PatientAssignment.objects.filter(patient=request.user)
            .select_related("nutritionist", "nutritionist__nutritionist_profile")
            .order_by("-assigned_at", "-id")
        )
        if not assignments:
            return Response(
                {'error': 'You have not been assigned a nutritionist yet.'},
                status=status.HTTP_404_NOT_FOUND
            )
        from .utils import is_inhouse_nutritionist
        from .models import NutritionistPackagePurchase
        from appointments.models import Appointment

        pkg_nutri_ids = set(
            NutritionistPackagePurchase.objects.filter(
                patient=request.user,
                payment_status=NutritionistPackagePurchase.PaymentStatus.PAID,
            ).values_list("nutritionist_id", flat=True)
        )
        appt_nutri_ids = set(
            Appointment.objects.filter(patient=request.user)
            .exclude(status="CANCELLED")
            .values_list("nutritionist_id", flat=True)
        )

        def serialize_nutri(nutri_user):
            d = dict(UserSerializer1(nutri_user).data)
            if is_inhouse_nutritionist(nutri_user):
                d["full_name"] = "Clinical Nutritionist"
                d["email"] = ""
                d["mobile_number"] = ""
                d["is_inhouse_masked"] = True
            else:
                d["is_inhouse_masked"] = False
            in_pkg = nutri_user.id in pkg_nutri_ids
            in_appt = nutri_user.id in appt_nutri_ids
            if in_pkg and in_appt:
                d["relationship"] = "Care Package & Appointment"
            elif in_pkg:
                d["relationship"] = "Care Package"
            elif in_appt:
                d["relationship"] = "Appointment"
            else:
                d["relationship"] = "Assigned Care Team"
            return d

        nutritionists_list = [serialize_nutri(a.nutritionist) for a in assignments if a.nutritionist]
        primary_data = dict(nutritionists_list[0])
        primary_data["nutritionists"] = nutritionists_list
        return Response(primary_data, status=status.HTTP_200_OK)


from rest_framework.parsers import MultiPartParser, FormParser, JSONParser

class NutritionistSelfProfileView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        user = request.user
        nutri_profile, _ = NutritionistProfile.objects.get_or_create(user=user)
        user_profile = UserProfile.objects.filter(user=user).first()

        assigned_patients_count = PatientAssignment.objects.filter(nutritionist=user).count()
        from django.db.models import Count, Q
        diet_stats = DietRecommendation.objects.filter(reviewed_by=user).aggregate(
            total=Count('id'),
            active=Count('id', filter=Q(status="approved", is_deleted=False))
        )
        total_diet_plans = diet_stats['total']
        active_diet_plans = diet_stats['active']

        from appointments.models import AvailabilitySlot
        upcoming_slots_count = AvailabilitySlot.objects.filter(
            nutritionist=user,
            date__gte=timezone.localdate()
        ).count()

        sub = UserSubscription.objects.filter(user=user, is_active=True).select_related("plan").order_by("-created_at").first()
        sub_data = None
        if sub:
            rem_days = max(0, (sub.end_date - timezone.now().date()).days) if sub.end_date else 0
            is_valid = sub.is_active and (sub.end_date >= timezone.now().date() if sub.end_date else True)
            sub_data = {
                "has_plan": True,
                "plan_name": sub.plan.name if sub.plan else "Active Plan",
                "price": sub.plan.price if sub.plan else 0,
                "duration_days": sub.plan.duration_days if sub.plan else 30,
                "start_date": sub.start_date,
                "expires_at": sub.end_date,
                "remaining_days": rem_days,
                "is_active": is_valid,
            }
        else:
            sub_data = {
                "has_plan": False,
                "plan_name": "No Active Subscription",
                "price": 0,
                "duration_days": 0,
                "start_date": None,
                "expires_at": None,
                "remaining_days": 0,
                "is_active": False,
            }

        from .models import InHousePricingConfig, get_effective_consultation_prices
        central_cfg = InHousePricingConfig.objects.first()
        eff_online, eff_offline = get_effective_consultation_prices(nutri_profile, central_cfg)
        pricing_config = {
            "inhouse_online_price": float(central_cfg.online_price) if central_cfg else 499.0,
            "inhouse_offline_price": float(central_cfg.offline_price) if central_cfg else 499.0,
            "expert_fixed_pricing_enabled": bool(getattr(central_cfg, "expert_fixed_pricing_enabled", False)) if central_cfg else False,
            "expert_online_price": float(getattr(central_cfg, "expert_online_price", 999.0)) if central_cfg else 999.0,
            "expert_offline_price": float(getattr(central_cfg, "expert_offline_price", 999.0)) if central_cfg else 999.0,
        }

        return Response({
            "user": {
                "id": user.id,
                "email": user.email,
                "full_name": user.full_name,
                "phone_number": user.phone_number or "",
                "role": user.role,
                "date_joined": user.date_joined,
                "is_active": user.is_active,
            },
            "nutritionist_profile": {
                "nutritionist_type": nutri_profile.nutritionist_type,
                "is_virtual_enabled": nutri_profile.is_virtual_enabled,
                "is_verified": nutri_profile.is_verified,
                "verified_at": nutri_profile.verified_at,
                "professional_title": nutri_profile.professional_title or "Clinical Nutritionist",
                "qualification": nutri_profile.qualification or "",
                "registration_number": nutri_profile.registration_number or "",
                "issuing_authority": nutri_profile.issuing_authority or "",
                "years_of_experience": nutri_profile.years_of_experience or 0,
                "current_organization": nutri_profile.current_organization or "",
                "professional_bio": nutri_profile.professional_bio or "",
                "languages_spoken": sanitize_json_string_list(nutri_profile.languages_spoken),
                "specializations": sanitize_json_string_list(nutri_profile.specializations),
                "is_online_available": nutri_profile.is_online_available,
                "is_offline_available": nutri_profile.is_offline_available,
                "offline_location": nutri_profile.offline_location or "",
                "online_price": eff_online,
                "offline_price": eff_offline,
                "expert_fixed_pricing_enabled": pricing_config["expert_fixed_pricing_enabled"],
                "expert_online_price": pricing_config["expert_online_price"],
                "expert_offline_price": pricing_config["expert_offline_price"],
                "offline_payment_required": nutri_profile.offline_payment_required,
                "pending_online_price": nutri_profile.pending_online_price,
                "pending_offline_price": nutri_profile.pending_offline_price,
                "pending_offline_payment_required": nutri_profile.pending_offline_payment_required,
                "price_approval_status": nutri_profile.price_approval_status,
                "price_rejection_reason": nutri_profile.price_rejection_reason or "",
                "qualification_certificate": nutri_profile.qualification_certificate.url if nutri_profile.qualification_certificate else None,
                "registration_certificate": nutri_profile.registration_certificate.url if nutri_profile.registration_certificate else None,
                "government_id": nutri_profile.government_id.url if nutri_profile.government_id else None,
                "experience_certificate": nutri_profile.experience_certificate.url if nutri_profile.experience_certificate else None,
                "additional_certifications": nutri_profile.additional_certifications.url if nutri_profile.additional_certifications else None,
                "profile_photo": nutri_profile.profile_photo.url if nutri_profile.profile_photo else None,
            },
            "contact_details": {
                "mobile_number": user_profile.mobile_number if user_profile else (user.phone_number or ""),
                "gender": user_profile.gender if user_profile else "",
                "date_of_birth": user_profile.date_of_birth if user_profile else None,
                "city": user_profile.city if user_profile else "",
                "state": user_profile.state if user_profile else "",
                "country": user_profile.country if user_profile else "",
            },
            "practice_metrics": {
                "assigned_patients_count": assigned_patients_count,
                "total_diet_plans": total_diet_plans,
                "active_diet_plans": active_diet_plans,
                "upcoming_slots_count": upcoming_slots_count,
            },
            "subscription": sub_data,
        }, status=status.HTTP_200_OK)

    def patch(self, request):
        user = request.user
        data = request.data

        # Update User model
        user_fields_to_update = []
        if "full_name" in data and data.get("full_name") is not None:
            user.full_name = str(data.get("full_name")).strip()
            user_fields_to_update.append("full_name")
        if "phone_number" in data and data.get("phone_number") is not None:
            user.phone_number = str(data.get("phone_number")).strip()
            user_fields_to_update.append("phone_number")

        if user_fields_to_update:
            user.save(update_fields=user_fields_to_update)

        # Update or create UserProfile
        user_profile, _ = UserProfile.objects.get_or_create(user=user)
        if "mobile_number" in data:
            user_profile.mobile_number = str(data.get("mobile_number") or "").strip()
        elif "phone_number" in data:
            user_profile.mobile_number = str(data.get("phone_number") or "").strip()

        if "gender" in data:
            user_profile.gender = str(data.get("gender") or "").strip()
        if "date_of_birth" in data:
            dob_raw = data.get("date_of_birth")
            user_profile.date_of_birth = parse_date(str(dob_raw)) if dob_raw else None
        if "city" in data:
            user_profile.city = str(data.get("city") or "").strip()
        if "state" in data:
            user_profile.state = str(data.get("state") or "").strip()
        if "country" in data:
            user_profile.country = str(data.get("country") or "").strip()
        user_profile.save()

        # Update NutritionistProfile
        nutri_profile, _ = NutritionistProfile.objects.get_or_create(user=user)
        nutri_fields_to_update = []

        # Professional info
        if "professional_title" in data:
            nutri_profile.professional_title = str(data.get("professional_title") or "").strip()
            nutri_fields_to_update.append("professional_title")
        if "qualification" in data:
            nutri_profile.qualification = str(data.get("qualification") or "").strip()
            nutri_fields_to_update.append("qualification")
        if "registration_number" in data:
            nutri_profile.registration_number = str(data.get("registration_number") or "").strip()
            nutri_fields_to_update.append("registration_number")
        if "issuing_authority" in data:
            nutri_profile.issuing_authority = str(data.get("issuing_authority") or "").strip()
            nutri_fields_to_update.append("issuing_authority")
        if "years_of_experience" in data:
            try:
                nutri_profile.years_of_experience = int(data.get("years_of_experience") or 0)
                nutri_fields_to_update.append("years_of_experience")
            except (ValueError, TypeError):
                pass
        if "current_organization" in data:
            nutri_profile.current_organization = str(data.get("current_organization") or "").strip()
            nutri_fields_to_update.append("current_organization")
        if "professional_bio" in data:
            nutri_profile.professional_bio = str(data.get("professional_bio") or "").strip()
            nutri_fields_to_update.append("professional_bio")

        from user.serializers import sanitize_json_string_list

        # Languages Spoken (Handle string, JSON string, or list)
        if "languages_spoken" in data:
            nutri_profile.languages_spoken = sanitize_json_string_list(data.get("languages_spoken"))
            nutri_fields_to_update.append("languages_spoken")

        # Specializations (Handle string, JSON string, or list)
        if "specializations" in data:
            nutri_profile.specializations = sanitize_json_string_list(data.get("specializations"))
            nutri_fields_to_update.append("specializations")

        # Availability & Location
        if "is_virtual_enabled" in data:
            val = data.get("is_virtual_enabled")
            nutri_profile.is_virtual_enabled = val in [True, "true", "True", 1, "1"]
            nutri_fields_to_update.append("is_virtual_enabled")
        if "is_online_available" in data:
            val = data.get("is_online_available")
            nutri_profile.is_online_available = val in [True, "true", "True", 1, "1"]
            nutri_fields_to_update.append("is_online_available")
        if "is_offline_available" in data:
            val = data.get("is_offline_available")
            nutri_profile.is_offline_available = val in [True, "true", "True", 1, "1"]
            nutri_fields_to_update.append("is_offline_available")
        if "offline_location" in data:
            nutri_profile.offline_location = str(data.get("offline_location") or "").strip()
            nutri_fields_to_update.append("offline_location")

        # Handle Document & File Attachments (from request.FILES or request.data)
        file_fields = [
            "qualification_certificate",
            "registration_certificate",
            "government_id",
            "experience_certificate",
            "additional_certifications",
            "profile_photo",
        ]
        has_file_uploaded = False
        for f_name in file_fields:
            if f_name in request.FILES:
                setattr(nutri_profile, f_name, request.FILES[f_name])
                nutri_fields_to_update.append(f_name)
                has_file_uploaded = True
            elif f_name in request.data and hasattr(request.data[f_name], 'read'):
                setattr(nutri_profile, f_name, request.data[f_name])
                nutri_fields_to_update.append(f_name)
                has_file_uploaded = True

        # Consultation Rates Updates:
        # - Specialist Experts can customize their consultation rates unless platform fixed expert pricing is enforced.
        # - In-House Nutritionists are governed by central platform rates and cannot change fees.
        from .models import InHousePricingConfig
        central_cfg = InHousePricingConfig.objects.first()
        is_expert = (nutri_profile.nutritionist_type == NutritionistProfile.NutritionistType.EXPERT)
        expert_fixed_enforced = bool(central_cfg and getattr(central_cfg, "expert_fixed_pricing_enabled", False))

        if is_expert and not expert_fixed_enforced:
            if "online_price" in data and data.get("online_price") not in [None, ""]:
                try:
                    p = float(data.get("online_price"))
                    nutri_profile.online_price = max(0.0, min(p, 50000.0))
                    nutri_profile.pending_online_price = None
                    nutri_fields_to_update.extend(["online_price", "pending_online_price"])
                except (ValueError, TypeError):
                    pass
            if "offline_price" in data and data.get("offline_price") not in [None, ""]:
                try:
                    p = float(data.get("offline_price"))
                    nutri_profile.offline_price = max(0.0, min(p, 50000.0))
                    nutri_profile.pending_offline_price = None
                    nutri_fields_to_update.extend(["offline_price", "pending_offline_price"])
                except (ValueError, TypeError):
                    pass
        elif is_expert and expert_fixed_enforced:
            nutri_profile.online_price = central_cfg.expert_online_price
            nutri_profile.offline_price = central_cfg.expert_offline_price
            nutri_fields_to_update.extend(["online_price", "offline_price"])
        else:
            # Enforce central in-house platform rates for in-house practitioners
            if central_cfg:
                nutri_profile.online_price = central_cfg.online_price
                nutri_profile.offline_price = central_cfg.offline_price
                nutri_fields_to_update.extend(["online_price", "offline_price"])

        # Offline Payment Settlement Option:
        # Both In-House and Expert practitioners can choose whether clinic appointments require upfront online payment or pay-at-clinic.
        if "offline_payment_required" in data and data.get("offline_payment_required") not in [None, ""]:
            val = data.get("offline_payment_required")
            is_req = val in [True, "true", "True", 1, "1"]
            nutri_profile.offline_payment_required = is_req
            nutri_profile.pending_offline_payment_required = None
            nutri_fields_to_update.extend(["offline_payment_required", "pending_offline_payment_required"])

        nutri_profile.price_approval_status = "approved"
        nutri_profile.price_rejection_reason = None
        nutri_fields_to_update.extend(["price_approval_status", "price_rejection_reason"])

        if has_file_uploaded:
            nutri_profile.save()
        elif nutri_fields_to_update:
            nutri_profile.save(update_fields=list(set(nutri_fields_to_update)))

        return Response({"message": "Profile and consultation rates updated successfully."}, status=status.HTTP_200_OK)


class PlatformPricingConfigView(APIView):
    """
    Publicly readable endpoint exposing central consultation pricing policy
    so Registration, Profile, and Availability UIs can reflect enforced rates.
    """
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        from .models import InHousePricingConfig
        cfg = InHousePricingConfig.objects.first()
        return Response({
            "inhouse_online_price": float(cfg.online_price) if cfg else 499.0,
            "inhouse_offline_price": float(cfg.offline_price) if cfg else 499.0,
            "expert_fixed_pricing_enabled": bool(getattr(cfg, "expert_fixed_pricing_enabled", False)) if cfg else False,
            "expert_online_price": float(getattr(cfg, "expert_online_price", 999.0)) if cfg else 999.0,
            "expert_offline_price": float(getattr(cfg, "expert_offline_price", 999.0)) if cfg else 999.0,
        }, status=status.HTTP_200_OK)


class AdminNutritionistPricingListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        if not (request.user.is_admin or request.user.role in ['admin', 'owner']):
            return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)

        status_filter = request.query_params.get("status", "pending")
        queryset = NutritionistProfile.objects.select_related("user").all()

        if status_filter != "all":
            queryset = queryset.filter(price_approval_status=status_filter)

        data = []
        for profile in queryset:
            data.append({
                "id": profile.id,
                "user_id": profile.user.id,
                "email": profile.user.email,
                "full_name": profile.user.full_name,
                "is_online_available": profile.is_online_available,
                "is_offline_available": profile.is_offline_available,
                "offline_location": profile.offline_location,
                "current_online_price": profile.online_price,
                "current_offline_price": profile.offline_price,
                "current_offline_payment_required": profile.offline_payment_required,
                "pending_online_price": profile.pending_online_price,
                "pending_offline_price": profile.pending_offline_price,
                "pending_offline_payment_required": profile.pending_offline_payment_required,
                "price_approval_status": profile.price_approval_status,
                "price_rejection_reason": profile.price_rejection_reason,
            })

        return Response(data, status=status.HTTP_200_OK)


class AdminNutritionistPricingApproveView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, profile_id):
        if not (request.user.is_admin or request.user.role in ['admin', 'owner']):
            return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)

        try:
            profile = NutritionistProfile.objects.select_related("user").get(id=profile_id)
        except NutritionistProfile.DoesNotExist:
            return Response({"detail": "Nutritionist profile not found."}, status=status.HTTP_404_NOT_FOUND)

        action = request.data.get("action") # 'approve' or 'reject'
        reason = request.data.get("reason", "")

        from features.models import Message
        from features.tasks import send_message_notification

        if action == "approve":
            if profile.pending_online_price is not None:
                profile.online_price = profile.pending_online_price
            if profile.pending_offline_price is not None:
                profile.offline_price = profile.pending_offline_price
            if profile.pending_offline_payment_required is not None:
                profile.offline_payment_required = profile.pending_offline_payment_required

            profile.pending_online_price = None
            profile.pending_offline_price = None
            profile.pending_offline_payment_required = None
            profile.price_approval_status = "approved"
            profile.price_rejection_reason = None
            profile.save()

            # Create notification message for nutritionist
            msg_text = (
                f"🎉 Your appointment pricing has been APPROVED by Admin! "
                f"Online Price: ₹{profile.online_price}, Offline Price: ₹{profile.offline_price}."
            )
            message_obj = Message.objects.create(
                sender=request.user,
                receiver=profile.user,
                text=msg_text
            )
            try:
                send_message_notification(message_obj)
            except Exception as e:
                print(f"Failed to trigger WebSocket notification: {e}")

            return Response({"message": "Pricing approved successfully and nutritionist notified."}, status=status.HTTP_200_OK)

        elif action == "reject":
            profile.price_approval_status = "rejected"
            profile.price_rejection_reason = reason
            profile.pending_online_price = None
            profile.pending_offline_price = None
            profile.pending_offline_payment_required = None
            profile.save()

            # Create notification message for nutritionist
            msg_text = f"⚠️ Your appointment pricing request was REJECTED by Admin. Reason: {reason or 'Not specified'}"
            message_obj = Message.objects.create(
                sender=request.user,
                receiver=profile.user,
                text=msg_text
            )
            try:
                send_message_notification(message_obj)
            except Exception as e:
                print(f"Failed to trigger WebSocket notification: {e}")

            return Response({"message": "Pricing rejected and nutritionist notified."}, status=status.HTTP_200_OK)

        else:
            return Response({"detail": "Invalid action. Use 'approve' or 'reject'."}, status=status.HTTP_400_BAD_REQUEST)


class NutritionistChangePasswordView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        user = request.user
        old_password = request.data.get("old_password")
        new_password = request.data.get("new_password")
        confirm_password = request.data.get("confirm_password")

        if not old_password or not new_password or not confirm_password:
            return Response(
                {"error": "Current password, new password, and confirmation are required."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not user.check_password(old_password):
            return Response(
                {"error": "Incorrect current password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if new_password != confirm_password:
            return Response(
                {"error": "New password and confirmation do not match."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if len(new_password) < 8:
            return Response(
                {"error": "Password must be at least 8 characters long."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if old_password == new_password:
            return Response(
                {"error": "New password must be different from current password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        user.set_password(new_password)
        user.save()

        return Response(
            {"message": "Your password has been changed successfully."},
            status=status.HTTP_200_OK
        )


class AdminNutritionistVerifyView(APIView):
    """
    Admin-only endpoint to verify or unverify a nutritionist.
    Creates a persistent Message in the database, sends email & WebSocket push.
    """
    permission_classes = [permissions.IsAdminUser]

    def post(self, request, profile_id):
        from features.models import Message
        from features.tasks import send_message_notification

        profile = get_object_or_404(NutritionistProfile, id=profile_id)
        action = request.data.get("action", "verify")  # "verify" or "unverify"

        if action == "verify":
            profile.is_verified = True
            profile.verified_at = timezone.now()
            profile.save()

            msg_text = (
                "🎉 Congratulations! Your practitioner profile has been officially VERIFIED & APPROVED by TrackIntake Admin. "
                "Your clinical credentials and consultation services are now active and live for patients."
            )
            message_obj = Message.objects.create(
                sender=request.user,
                receiver=profile.user,
                text=msg_text
            )
            try:
                send_message_notification(message_obj)
            except Exception as e:
                print(f"Failed to trigger verification notification: {e}")

            return Response({"message": "Nutritionist verified successfully and notification dispatched."}, status=status.HTTP_200_OK)

        elif action == "unverify":
            profile.is_verified = False
            profile.verified_at = None
            profile.save()

            msg_text = (
                "⚠️ Your practitioner account verification status has been revoked by Admin. "
                "Please check your uploaded verification documents or contact support."
            )
            message_obj = Message.objects.create(
                sender=request.user,
                receiver=profile.user,
                text=msg_text
            )
            try:
                send_message_notification(message_obj)
            except Exception as e:
                print(f"Failed to trigger unverify notification: {e}")

            return Response({"message": "Nutritionist unverified and notification dispatched."}, status=status.HTTP_200_OK)

        else:
            return Response({"detail": "Invalid action. Use 'verify' or 'unverify'."}, status=status.HTTP_400_BAD_REQUEST)