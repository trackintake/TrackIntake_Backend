from datetime import date, timedelta
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from nutritionist.models import PatientAssignment
from subscriptions.models import Plan, UserSubscription
from userProfile.models import LabReport, UserProfile

User = get_user_model()


class NutritionistLabReportTests(TestCase):
    """
    Integration tests for Nutritionist managing patient lab reports:
    - Listing reports (empty & populated)
    - Creating/uploading lab report with biomarker fields & file
    - Updating existing report
    - Deleting report
    - Authorization & patient assignment checks
    """

    def setUp(self):
        self.client = APIClient()

        # Create practitioner plan
        self.plan = Plan.objects.create(
            name="Practitioner Pro",
            plan_type="nutritionist",
            price=1999.00,
            duration_days=30,
            nutri_lab_reports_allowed=True,
            nutri_max_patients=50,
        )

        # 1. Nutritionist user
        self.nutritionist = User.objects.create_user(
            email="nutritionist@example.com",
            full_name="Dr. Sarah Nutrition",
            password="Password123!",
            role="nutritionist",
        )
        UserSubscription.objects.create(
            user=self.nutritionist,
            plan=self.plan,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=30),
            is_active=True,
        )

        # 2. Patient user
        self.patient = User.objects.create_user(
            email="patient@example.com",
            full_name="John Patient",
            password="Password123!",
            role="user",
        )
        self.patient_profile, _ = UserProfile.objects.get_or_create(user=self.patient)

        # 3. Patient Assignment (nutritionist <-> patient)
        PatientAssignment.objects.get_or_create(
            nutritionist=self.nutritionist,
            patient=self.patient,
        )

        # 4. Other (unassigned) nutritionist
        self.other_nutritionist = User.objects.create_user(
            email="other_nutri@example.com",
            full_name="Dr. Other",
            password="Password123!",
            role="nutritionist",
        )
        UserSubscription.objects.create(
            user=self.other_nutritionist,
            plan=self.plan,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=30),
            is_active=True,
        )

    def test_get_patient_lab_reports_empty(self):
        """Nutritionist can list lab reports for patient; returns empty list if none exist."""
        self.client.force_authenticate(user=self.nutritionist)
        url = f"/api/nutritionist/patients/{self.patient.id}/lab-reports/"
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get("results", response.data)
        self.assertEqual(len(results), 0)

    def test_create_lab_report_with_biomarkers(self):
        """Nutritionist can create a lab report with biomarker measurements."""
        self.client.force_authenticate(user=self.nutritionist)
        url = f"/api/nutritionist/patients/{self.patient.id}/lab-reports/"

        payload = {
            "report_date": "2026-10-10",
            "weight_kg": "75.5",
            "height_cm": "178",
            "blood_pressure_systolic": "120",
            "blood_pressure_diastolic": "80",
            "fasting_blood_sugar": "95.5",
            "hba1c": "5.4",
            "ldl_cholesterol": "110",
            "hdl_cholesterol": "50",
            "triglycerides": "140",
            "vitamin_d3": "35",
        }

        response = self.client.post(url, data=payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Verify created in DB
        created_report = LabReport.objects.filter(user=self.patient).first()
        self.assertIsNotNone(created_report)
        self.assertEqual(str(created_report.report_date), "2026-10-10")
        self.assertEqual(created_report.weight_kg, 75.5)
        self.assertEqual(created_report.blood_pressure_systolic, 120)
        self.assertEqual(created_report.blood_pressure_diastolic, 80)
        self.assertEqual(created_report.fasting_blood_sugar, 95.5)
        self.assertEqual(created_report.hba1c, 5.4)

    def test_create_lab_report_with_file_upload(self):
        """Nutritionist can upload a PDF/Image document with the lab report."""
        self.client.force_authenticate(user=self.nutritionist)
        url = f"/api/nutritionist/patients/{self.patient.id}/lab-reports/"

        mock_file = SimpleUploadedFile(
            "sample_lab_report.pdf",
            b"%PDF-1.4 mock content for testing lab report",
            content_type="application/pdf"
        )

        payload = {
            "report_date": "2026-10-09",
            "fasting_blood_sugar": "100",
            "report_file": mock_file,
        }

        response = self.client.post(url, data=payload, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        report = LabReport.objects.filter(user=self.patient, report_date="2026-10-09").first()
        self.assertIsNotNone(report)
        self.assertTrue(bool(report.report_file))

    def test_update_lab_report(self):
        """Nutritionist can update an existing lab report."""
        self.client.force_authenticate(user=self.nutritionist)
        report = LabReport.objects.create(
            user=self.patient,
            report_date=date(2026, 10, 1),
            fasting_blood_sugar=120,
            blood_pressure_systolic=135,
        )

        url = f"/api/nutritionist/patients/{self.patient.id}/lab-reports/{report.id}/"
        update_payload = {
            "fasting_blood_sugar": "99.0",
            "blood_pressure_systolic": "118",
        }

        response = self.client.patch(url, data=update_payload)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        report.refresh_from_db()
        self.assertEqual(report.fasting_blood_sugar, 99.0)
        self.assertEqual(report.blood_pressure_systolic, 118)

    def test_delete_lab_report(self):
        """Nutritionist can delete a lab report for their assigned patient."""
        self.client.force_authenticate(user=self.nutritionist)
        report = LabReport.objects.create(
            user=self.patient,
            report_date=date(2026, 10, 5),
            fasting_blood_sugar=110,
        )

        url = f"/api/nutritionist/patients/{self.patient.id}/lab-reports/{report.id}/"
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(LabReport.objects.filter(id=report.id).exists())

    def test_unassigned_nutritionist_cannot_access_or_add_report(self):
        """Nutritionist not assigned to patient is forbidden from accessing or creating reports."""
        self.client.force_authenticate(user=self.other_nutritionist)
        url = f"/api/nutritionist/patients/{self.patient.id}/lab-reports/"

        # GET forbidden
        get_res = self.client.get(url)
        self.assertEqual(get_res.status_code, status.HTTP_403_FORBIDDEN)

        # POST forbidden
        post_res = self.client.post(url, data={"report_date": "2026-10-10", "fasting_blood_sugar": "100"})
        self.assertEqual(post_res.status_code, status.HTTP_403_FORBIDDEN)

    def test_regular_user_cannot_access_nutritionist_lab_reports_endpoint(self):
        """Non-practitioner users are forbidden from accessing nutritionist-scoped lab report endpoint."""
        self.client.force_authenticate(user=self.patient)
        url = f"/api/nutritionist/patients/{self.patient.id}/lab-reports/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class NutritionistPackagesAndCommissionsTests(APITestCase):
    def setUp(self):
        from decimal import Decimal
        from nutritionist.models import (
            NutritionistProfile,
            InHousePricingConfig,
            NutritionistPackage,
            PatientAssignment,
        )

        self.Decimal = Decimal
        self.NutritionistProfile = NutritionistProfile
        self.InHousePricingConfig = InHousePricingConfig
        self.NutritionistPackage = NutritionistPackage
        self.PatientAssignment = PatientAssignment

        self.config = InHousePricingConfig.objects.create(
            platform_commission_percent=Decimal("5.00"),
            expert_commission_percent=Decimal("10.00"),
            package_inhouse_commission_percent=Decimal("12.00"),
            package_expert_commission_percent=Decimal("15.00"),
        )

        self.expert_user = User.objects.create_user(
            email="expert.pkg@test.com",
            full_name="Dr. Expert Pkg",
            password="Password123!",
            role="nutritionist",
        )
        self.expert_profile, _ = NutritionistProfile.objects.update_or_create(
            user=self.expert_user,
            defaults={"nutritionist_type": "expert", "is_verified": True},
        )

        self.inhouse_user = User.objects.create_user(
            email="inhouse.pkg@test.com",
            full_name="Secret Inhouse Name",
            password="Password123!",
            role="nutritionist",
        )
        self.inhouse_profile, _ = NutritionistProfile.objects.update_or_create(
            user=self.inhouse_user,
            defaults={"nutritionist_type": "inhouse", "is_verified": True},
        )

        self.patient = User.objects.create_user(
            email="patient.pkg@test.com",
            full_name="Pkg Patient",
            password="Password123!",
            role="user",
        )

    def test_expert_package_crud_and_inhouse_403_guard(self):
        self.client.force_authenticate(user=self.expert_user)
        create_res = self.client.post(
            "/api/nutritionist/packages/",
            {
                "title": "1 Month Transformation",
                "duration_days": 30,
                "price": 8000,
                "description": "Full coaching",
                "features": ["Weekly check-ins", "Meal plan"],
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        pkg_id = create_res.data["id"]

        patch_res = self.client.patch(
            f"/api/nutritionist/packages/{pkg_id}/",
            {"price": 8500},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(float(patch_res.data["price"]), 8500.0)

        # In-house cannot create custom packages
        static_pkg = self.NutritionistPackage.objects.create(
            is_inhouse_static=True,
            title="In-House Static 1M",
            duration_days=30,
            price=4000,
            is_active=True,
        )
        self.client.force_authenticate(user=self.inhouse_user)
        blocked = self.client.post(
            "/api/nutritionist/packages/",
            {"title": "Illegal", "duration_days": 30, "price": 1000},
            format="json",
        )
        self.assertEqual(blocked.status_code, status.HTTP_403_FORBIDDEN)

        inhouse_list = self.client.get("/api/nutritionist/packages/")
        self.assertEqual(inhouse_list.status_code, status.HTTP_200_OK)
        self.assertTrue(inhouse_list.data["is_readonly"])
        self.assertEqual([p["id"] for p in inhouse_list.data["packages"]], [static_pkg.id])

    def test_separate_commission_and_override(self):
        from nutritionist.models import get_effective_package_commission

        self.assertEqual(get_effective_package_commission(self.inhouse_profile), 12.0)
        self.assertEqual(get_effective_package_commission(self.expert_profile), 15.0)

        self.expert_profile.custom_package_commission_percent = self.Decimal("18.50")
        self.expert_profile.save()
        self.assertEqual(get_effective_package_commission(self.expert_profile), 18.5)

    def test_package_purchase_assigns_patient_and_updates_billing_and_payouts(self):
        from nutritionist.models import NutritionistPackagePurchase
        from nutritionist.utils import complete_package_purchase
        from subscriptions.models import Payment

        pkg = self.NutritionistPackage.objects.create(
            nutritionist=self.expert_user,
            title="30 Day Fat Loss",
            duration_days=30,
            price=self.Decimal("5000.00"),
            is_active=True,
        )
        # Assign patient initially to inhouse_user to verify transfer
        self.PatientAssignment.objects.create(
            patient=self.patient,
            nutritionist=self.inhouse_user,
        )

        purchase = NutritionistPackagePurchase.objects.create(
            patient=self.patient,
            package=pkg,
            nutritionist=self.expert_user,
            package_title=pkg.title,
            package_duration_days=30,
            amount=self.Decimal("5000.00"),
            commission_rate=self.Decimal("15.00"),
            commission_amount=self.Decimal("750.00"),
            payout_amount=self.Decimal("4250.00"),
            payment_status="PENDING",
            status="PENDING",
            payout_status="PENDING",
            razorpay_order_id="order_pkg_test_123",
        )
        Payment.objects.create(
            user=self.patient,
            plan=None,
            package_purchase=purchase,
            amount=self.Decimal("5000.00"),
            razorpay_order_id="order_pkg_test_123",
            status="pending",
        )

        complete_package_purchase(purchase, razorpay_payment_id="pay_pkg_test_123")
        purchase.refresh_from_db()
        self.assertEqual(purchase.payment_status, "PAID")
        self.assertEqual(purchase.status, "ACTIVE")

        # PatientAssignment transferred to expert_user
        active_assignments = self.PatientAssignment.objects.filter(patient=self.patient)
        self.assertEqual(active_assignments.count(), 1)
        self.assertEqual(active_assignments.first().nutritionist_id, self.expert_user.id)

        # Billing history shows package
        self.client.force_authenticate(user=self.patient)
        billing_res = self.client.get("/api/subscriptions/billing-history/")
        self.assertEqual(billing_res.status_code, status.HTTP_200_OK)
        pkg_rows = [r for r in billing_res.data if r.get("payment_type") == "package"]
        self.assertEqual(len(pkg_rows), 1)
        self.assertIn("30 Day Fat Loss", pkg_rows[0]["plan_name"])
        self.assertEqual(pkg_rows[0]["status"], "success")

        # Nutritionist payouts shows package earning
        self.client.force_authenticate(user=self.expert_user)
        payout_res = self.client.get("/api/appointments/nutritionist/payouts/?source=PACKAGE")
        self.assertEqual(payout_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(payout_res.data["payouts"]), 1)
        self.assertEqual(payout_res.data["payouts"][0]["source_type"], "PACKAGE")
        self.assertEqual(float(payout_res.data["summary"]["packages_earned"]), 4250.0)

    def test_inhouse_name_masking_on_assigned_nutritionist(self):
        self.PatientAssignment.objects.create(
            patient=self.patient,
            nutritionist=self.inhouse_user,
        )
        self.client.force_authenticate(user=self.patient)
        res = self.client.get("/api/patient/my-nutritionist/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["full_name"], "Clinical Nutritionist")
        self.assertEqual(res.data["email"], "")
        self.assertTrue(res.data["is_inhouse_masked"])

