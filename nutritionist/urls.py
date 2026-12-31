from django.urls import path
from .views import (
    AllAssignedDietPlansListView,
    ApproveOrRejectDietView,
    AssignPatientAPIView,
    AssignedPatientsView,
    EditDietPlanView,
    GeneratePlanForPatientView,
    MyAssignedNutritionistView,
    NutritionistCreatePatientView,
    DownloadPatientTemplateView,
    BulkUploadPatientsView,
    NutritionistPatientDietRecommendationsView,
    PatientDailySummaryView,
    PatientLabReportDetailView,
    PatientLabReportListCreateView,
    PatientLabReportsView, # Note: This might be redundant now with ListCreateView
    PatientMealLogView,
    PatientProfileDetailView,
    PatientWeightLogView,
    PatientWaterLogView,
    TargetNutrientsForPatientView,
    UpdateRetrainingFlagsView,
    UserListForNutritionistView,
    ArchiveDietPlanView,
    RestoreDietPlanView,
    NutritionistSelfProfileView,
    NutritionistChangePasswordView,
    PlatformPricingConfigView,
    AdminNutritionistPricingListView,
    AdminNutritionistPricingApproveView,
    AdminNutritionistVerifyView,
)
from .package_views import (
    NutritionistPackageListCreateView,
    NutritionistPackageDetailView,
    NutritionistPackageBuyersView,
    PublicNutritionistPackagesView,
    CreatePackageOrderView,
)

urlpatterns = [
    # ===================================================================
    # Nutritionist - General & Patient Management
    # ===================================================================
    path('pricing-config/', PlatformPricingConfigView.as_view(), name='platform-pricing-config'),
    path('nutritionist/me/profile/', NutritionistSelfProfileView.as_view(), name='nutritionist-self-profile'),
    path('nutritionist/me/change-password/', NutritionistChangePasswordView.as_view(), name='nutritionist-change-password'),
    path('admin/nutritionist-pricing/', AdminNutritionistPricingListView.as_view(), name='admin-nutritionist-pricing-list'),
    path('admin/nutritionist-pricing/<int:profile_id>/approve/', AdminNutritionistPricingApproveView.as_view(), name='admin-nutritionist-pricing-approve'),
    path('admin/nutritionist-verify/<int:profile_id>/', AdminNutritionistVerifyView.as_view(), name='admin-nutritionist-verify'),
    path('nutritionist/users/', UserListForNutritionistView.as_view(), name='nutritionist-user-list'),
    path('nutritionist/assign-patient/', AssignPatientAPIView.as_view(), name='nutritionist-assign-patient'),
    path('nutritionist/patients/', AssignedPatientsView.as_view(), name='nutritionist-assigned-patients'),
    path('nutritionist/create-patient/', NutritionistCreatePatientView.as_view(), name='nutritionist-create-patient'),
    path('nutritionist/download-patient-template/', DownloadPatientTemplateView.as_view(), name='nutritionist-download-patient-template'),
    path('nutritionist/bulk-upload-patients/', BulkUploadPatientsView.as_view(), name='nutritionist-bulk-upload-patients'),

    # ===================================================================
    # Nutritionist - Specific Patient Actions
    # ===================================================================
    path('nutritionist/patients/<int:patient_id>/profile/', PatientProfileDetailView.as_view(), name='nutritionist-patient-profile'),
    path('nutritionist/patients/<int:patient_id>/meals/', PatientMealLogView.as_view(), name='nutritionist-patient-meals'),
    path('nutritionist/patients/<int:patient_id>/weight-logs/', PatientWeightLogView.as_view(), name='nutritionist-patient-weight-logs'),
    path('nutritionist/patients/<int:patient_id>/water-logs/', PatientWaterLogView.as_view(), name='nutritionist-patient-water-logs'),
    path('nutritionist/patients/<int:patient_id>/daily-summary/', PatientDailySummaryView.as_view(), name='nutritionist-patient-summary'),
    path('nutritionist/patients/<int:patient_id>/target-nutrients/', TargetNutrientsForPatientView.as_view(), name='nutritionist-patient-targets'),
    path('nutritionist/patients/<int:patient_id>/generate-plan/', GeneratePlanForPatientView.as_view(), name='nutritionist-generate-patient-plan'),
    # path('nutritionist/patients/<int:patient_id>/generate-plan/', generate_plan_for_patient, name='generate-plan'),

    # ===================================================================
    # Nutritionist - Lab Report Management for a Patient
    # ===================================================================
    path('nutritionist/patients/<int:patient_id>/lab-reports/', PatientLabReportListCreateView.as_view(), name='patient-lab-report-list-create'),
    path('nutritionist/patients/<int:patient_id>/lab-reports/<int:pk>/', PatientLabReportDetailView.as_view(), name='patient-lab-report-detail'),

    # ===================================================================
    # Nutritionist - Diet Plan Management
    # ===================================================================
    # List all plans for all assigned patients
    path('nutritionist/diet-plans/', AllAssignedDietPlansListView.as_view(), name='nutritionist-all-diet-plans'),
    # List all plans for a specific patient
    path('nutritionist/patients/<int:patient_id>/diet-plans/', NutritionistPatientDietRecommendationsView.as_view(), name='nutritionist-patient-diet-plans'),

    # Actions on a specific diet plan
    path('nutritionist/diet-plans/<int:pk>/review/', ApproveOrRejectDietView.as_view(), name='review-diet-plan'),
    path('nutritionist/diet-plans/<int:pk>/feedback/', UpdateRetrainingFlagsView.as_view(), name='feedback-diet-plan'),
    path('nutritionist/diet-plans/<int:pk>/edit/', EditDietPlanView.as_view(), name='edit-diet-plan'),
    path('nutritionist/diet-plans/<int:pk>/archive/', ArchiveDietPlanView.as_view(), name='archive-diet-plan'),
    path('nutritionist/diet-plans/<int:pk>/restore/', RestoreDietPlanView.as_view(), name='restore-diet-plan'),

    # ===================================================================
    # Patient APIs
    # ===================================================================
    path('patient/my-nutritionist/', MyAssignedNutritionistView.as_view(), name='my-assigned-nutritionist'),

    # ===================================================================
    # Nutritionist Care Packages & Patient Package Checkout
    # ===================================================================
    path('nutritionist/packages/', NutritionistPackageListCreateView.as_view(), name='nutritionist-packages'),
    path('nutritionist/packages/<int:pk>/', NutritionistPackageDetailView.as_view(), name='nutritionist-package-detail'),
    path('nutritionist/package-buyers/', NutritionistPackageBuyersView.as_view(), name='nutritionist-package-buyers'),
    path('nutritionist/public-packages/', PublicNutritionistPackagesView.as_view(), name='public-nutritionist-packages'),
    path('nutritionist/packages/<int:package_id>/create-order/', CreatePackageOrderView.as_view(), name='create-package-order'),
]