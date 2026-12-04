
import sys
import random
import logging
from datetime import timedelta
from django.utils import timezone
from django.core.cache import cache  # <-- THIS IS THE FIX
from django.shortcuts import render
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from django.utils.encoding import force_bytes, DjangoUnicodeDecodeError, smart_str # <-- Add smart_str
from django.conf import settings
from rest_framework import generics, permissions, status, views
import secrets
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework.permissions import AllowAny
from rest_framework.decorators import api_view, permission_classes, authentication_classes
from dj_rest_auth.registration.views import SocialLoginView
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
from allauth.socialaccount.providers.facebook.views import FacebookOAuth2Adapter
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter as GoogleOAuth2AdapterV2
from rest_framework_simplejwt.tokens import RefreshToken
from django.conf import settings
from .models import User, EmailOTP # Make sure to import your User model
from rest_framework.permissions import IsAuthenticated

logger = logging.getLogger(__name__)
from diet.models import DietRecommendation,DietFeedback
from user.models import User
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
from rest_framework import serializers
from user.serializers import DietFeedbackSerializer, FeedbackSerializer, ForgotPasswordSerializer, MyTokenObtainPairSerializer, RegisterSerializer, ResetPasswordSerializer, UserDetailSerializer,EmailSerializer,VerifyOTPSerializer
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
from allauth.socialaccount.providers.oauth2.client import OAuth2Client
from dj_rest_auth.registration.views import SocialLoginView

from allauth.socialaccount.providers.facebook.views import FacebookOAuth2Adapter
# Create your views here.
from utils.resend_email import send_resend_email
import razorpay
import hmac, hashlib
from subscriptions.models import Payment
from subscriptions.services import activate_plan_for_user

class MyTokenObtainPairView(TokenObtainPairView):
    serializer_class = MyTokenObtainPairSerializer




class SendOTPView(views.APIView):
    """
    Step 1: Send OTP using Resend (non-blocking, safe for Render)
    Stores OTP in persistent Database (EmailOTP) and cache for cross-worker reliability.
    """
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = EmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email'].strip().lower()

        phone_number = request.data.get("phone_number")
        if phone_number:
            from .blocking import is_contact_blocked
            blocked, block_msg = is_contact_blocked(phone_number=phone_number)
            if blocked:
                return Response(
                    {"phone_number": [block_msg], "error": block_msg},
                    status=status.HTTP_403_FORBIDDEN,
                )

        otp = f"{random.randint(100000, 999999)}"
        expires_at = timezone.now() + timedelta(minutes=10)

        # 1. Store in Database for cross-worker, multi-dyno persistence on Render
        EmailOTP.objects.update_or_create(
            email=email,
            defaults={
                "otp": str(otp).strip(),
                "verification_token": None,
                "is_verified": False,
                "expires_at": expires_at,
            }
        )

        # 2. Clear any existing verification token on new OTP request & store in cache for 10 min
        cache.delete(f"verification_token_{email}")
        cache.set(f"otp_{email}", str(otp).strip(), timeout=600)

        # 3. Explicit console log for Render server logs (flush=True ensures immediate stdout visibility)
        print("\n" + "=" * 60, flush=True)
        print(f"🔑 [RENDER OTP] Email: {email} | OTP: {otp}", flush=True)
        print(f"🔑 [RENDER OTP] Copy OTP code: {otp}", flush=True)
        print("=" * 60 + "\n", flush=True)
        logger.info(f"🔑 [RENDER OTP] Email: {email} | OTP: {otp}")
        sys.stdout.flush()

        # RESEND SEND
        from utils.resend_email import send_resend_email_async, send_resend_email

        html = f"""
            <h2>Your TrackIntake OTP</h2>
            <p>Your OTP is: <strong>{otp}</strong></p>
            <p>It is valid for 10 minutes.</p>
        """

        try:
            send_resend_email_async(
                to=email,
                subject="Your TrackIntake OTP Code",
                html=html,
            )
        except Exception as email_err:
            print(f"WARNING: Failed to send OTP email via Resend: {email_err}", flush=True)

        return Response({"message": "OTP sent."}, status=status.HTTP_200_OK)

class VerifyOTPView(views.APIView):
    """
    Step 2: Client sends the email and OTP. If valid, issue a verification token.
    Checks persistent Database first to ensure cross-worker consistency on Render.
    """
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = VerifyOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data['email'].strip().lower()
        otp = str(serializer.validated_data['otp']).strip()

        # Check DB first (shared across all Gunicorn workers)
        db_record = EmailOTP.objects.filter(email=email).first()
        cached_otp = cache.get(f"otp_{email}")
        cached_token = cache.get(f"verification_token_{email}")

        expected_otp = (db_record.otp if db_record else None) or cached_otp
        is_expired = db_record.is_expired() if db_record else False

        print(f"🔍 [RENDER OTP VERIFY] Email: '{email}' | Submitted: '{otp}' | Expected: '{expected_otp}' | DB Record Exists: {bool(db_record)} | Expired: {is_expired}", flush=True)
        logger.info(f"🔍 [RENDER OTP VERIFY] Email: '{email}' | Submitted: '{otp}' | Expected: '{expected_otp}'")

        # If already verified and token exists, return it
        valid_token = cached_token or (db_record.verification_token if db_record and db_record.is_verified and not is_expired else None)
        if valid_token and (not expected_otp or str(expected_otp).strip() == otp):
            print(f"✅ [RENDER OTP] Already verified with token: {valid_token}", flush=True)
            return Response(
                {"message": "Email verified successfully.", "verification_token": valid_token},
                status=status.HTTP_200_OK
            )

        if is_expired or not expected_otp or str(expected_otp).strip() != otp:
            print(f"❌ [RENDER OTP FAILED] Invalid or expired OTP for {email}. Entered: '{otp}', Expected: '{expected_otp}'", flush=True)
            return Response({"error": "Invalid or expired OTP."}, status=status.HTTP_400_BAD_REQUEST)

        # Issue a secure, short-lived verification token
        verification_token = secrets.token_urlsafe(32)

        # Save to DB and cache
        if db_record:
            db_record.is_verified = True
            db_record.verification_token = verification_token
            db_record.save(update_fields=["is_verified", "verification_token"])
        else:
            EmailOTP.objects.create(
                email=email,
                otp=otp,
                verification_token=verification_token,
                is_verified=True,
                expires_at=timezone.now() + timedelta(minutes=15)
            )

        cache.set(f"verification_token_{email}", verification_token, timeout=900)

        print(f"✅ [RENDER OTP VERIFIED SUCCESS] Email: {email} | Token: {verification_token}", flush=True)
        logger.info(f"✅ [RENDER OTP VERIFIED SUCCESS] Email: {email}")

        return Response(
            {"message": "Email verified successfully.", "verification_token": verification_token},
            status=status.HTTP_200_OK
        )




from rest_framework.parsers import MultiPartParser, FormParser, JSONParser

class RegisterView(views.APIView):
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request):
        role = request.data.get("role")
        razorpay_order_id = request.data.get("razorpay_order_id")
        razorpay_payment_id = request.data.get("razorpay_payment_id")
        razorpay_signature = request.data.get("razorpay_signature")

        # Optional payment verification if payment fields provided
        payment = None
        if all([razorpay_order_id, razorpay_payment_id, razorpay_signature]):
            from subscriptions.utils import verify_razorpay_payment_signature
            if verify_razorpay_payment_signature(razorpay_order_id, razorpay_payment_id, razorpay_signature):
                try:
                    payment = Payment.objects.get(
                        razorpay_order_id=razorpay_order_id,
                        status__in=["pending", "success"],
                    )
                    if payment.status == "pending":
                        payment.status = "success"
                        payment.save(update_fields=["status"])
                except Payment.DoesNotExist:
                    pass

        # ── Step 1: Verify OTP token ──────────────────────────────────────────
        email = request.data.get("email", "").strip().lower()
        verification_token = request.data.get("verification_token")
        cached_token = cache.get(f"verification_token_{email}")

        # Check DB for cross-worker token validity on Render
        db_valid = False
        if verification_token:
            db_valid = EmailOTP.objects.filter(
                email=email,
                verification_token=verification_token,
                is_verified=True,
                expires_at__gte=timezone.now()
            ).exists()

        if not (cached_token == verification_token or db_valid):
            print(f"❌ [RENDER REGISTRATION TOKEN MISMATCH] Email: {email} | Submitted: {verification_token} | Cached: {cached_token} | DB Valid: {db_valid}", flush=True)
            return Response(
                {"message": "Invalid or expired verification token. Please verify your email again."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        print(f"✅ [RENDER REGISTRATION TOKEN VERIFIED] Email: {email}", flush=True)

        # ── Step 2: Validate & create user via RegisterSerializer ─────────────
        from django.db import transaction
        serializer = RegisterSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            user = serializer.save()

            # ── Step 3: Link payment & activate plan if payment exists ──────────
            if payment and payment.user is None:
                payment.user = user
                if razorpay_payment_id:
                    payment.razorpay_payment_id = razorpay_payment_id
                payment.status = "success"
                payment.save()

                from subscriptions.models import UserSubscription
                already_active = UserSubscription.objects.filter(user=user, is_active=True).exists()
                if not already_active:
                    activate_plan_for_user(user=user, plan=payment.plan)

        # Clear the verification token and OTP cache + DB after atomic commit
        cache.delete(f"verification_token_{email}")
        cache.delete(f"otp_{email}")
        EmailOTP.objects.filter(email=email).delete()

        from user.serializers import sanitize_json_string_list

        response_data = {
            "message": "Registration successful. Please log in.",
            "user": {
                "id": user.id,
                "email": user.email,
                "full_name": user.full_name,
                "phone_number": user.phone_number or "",
                "role": user.role,
            }
        }

        if user.role == "nutritionist":
            from nutritionist.models import NutritionistProfile
            nutri_profile = NutritionistProfile.objects.filter(user=user).first()
            if nutri_profile:
                response_data["nutritionist_profile"] = {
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
                    "online_price": float(nutri_profile.online_price or 0),
                    "offline_price": float(nutri_profile.offline_price or 0),
                    "offline_payment_required": nutri_profile.offline_payment_required,
                    "is_verified": nutri_profile.is_verified,
                }

        return Response(
            response_data,
            status=status.HTTP_201_CREATED,
        )







class CustomSocialLoginView(SocialLoginView):
    """
    This is the custom base class that now generates the exact "flat"
    JSON response you want for both Google and Facebook logins.
    """
    client_class = OAuth2Client
    callback_url = 'https://track-eats.onrender.com/dashboard'

    def get_response(self):
        """
        This method is overridden to create a custom response format.
        It's called after the user is successfully logged in.
        """
        from .blocking import format_blocked_message, is_contact_blocked
        blocked, block_msg = is_contact_blocked(email=getattr(self.user, "email", None))
        if getattr(self.user, "is_blocked", False) or not getattr(self.user, "is_active", True) or blocked:
            msg = block_msg or format_blocked_message(getattr(self.user, "blocked_reason", ""))
            return Response({"detail": msg, "error": msg}, status=status.HTTP_403_FORBIDDEN)

        # self.user will contain the authenticated user instance.
        
        # 1. Generate the JWT tokens for the user.
        refresh = RefreshToken.for_user(self.user)

        # 2. Manually construct the response dictionary with the desired flat structure.
        response_data = {
            'refresh': str(refresh),
            'access': str(refresh.access_token),
            'role': self.user.role,
            'email': self.user.email,
            'full_name': self.user.full_name
        }
        
        # 3. Return the response with a 200 OK status.
        return Response(response_data, status=status.HTTP_200_OK)


# ✅ FIX: Inherit from CustomSocialLoginView
class GoogleLogin(CustomSocialLoginView):
    """
    This view now correctly uses your custom logic to return JWTs.
    """
    adapter_class = GoogleOAuth2AdapterV2
    # The callback_url and client_class are inherited from the parent


# ✅ FIX: Inherit from CustomSocialLoginView
class FacebookLogin(CustomSocialLoginView):
    """
    This view now also uses the same custom logic.
    """
    adapter_class = FacebookOAuth2Adapter
    # The callback_url and client_class are inherited from the parent



    
    
    
    
#Forgot Password
class ForgotPasswordView(generics.GenericAPIView):
    serializer_class = ForgotPasswordSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email'].lower()
        try:
            user = User.objects.get(email=email)
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = PasswordResetTokenGenerator().make_token(user)
            frontend_url = "https://trackintake.co.in/reset-password"
            reset_url = f"{frontend_url}/{uid}/{token}/"

            reset_text = f"Hi {user.full_name or user.email},\n\nClick the link to reset your password:\n{reset_url}\n\nIf you didn’t request this, please ignore it."
            reset_html = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 12px;">
                <h2 style="color: #2e7d32; margin-bottom: 16px;">Password Reset Request</h2>
                <p>Hi <strong>{user.full_name or user.email}</strong>,</p>
                <p style="color: #4a5568; line-height: 1.6;">We received a request to reset your password for your TrackIntake account. Click the button below to proceed:</p>
                <div style="margin: 28px 0; text-align: center;">
                    <a href="{reset_url}" style="background-color: #2e7d32; color: #ffffff; padding: 12px 28px; text-decoration: none; border-radius: 8px; font-weight: bold; display: inline-block;">Reset Password</a>
                </div>
                <p style="color: #718096; font-size: 13px;">Or copy and paste this link in your browser:<br><a href="{reset_url}" style="color: #2e7d32;">{reset_url}</a></p>
                <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 24px 0;">
                <p style="color: #a0aec0; font-size: 12px;">If you didn't request a password reset, you can safely ignore this email.</p>
            </div>
            """
            send_resend_email(
                to=email,
                subject="🔐 TrackIntake - Password Reset Request",
                html=reset_html,
                text=reset_text,
            )
            return Response({'message': 'Password reset link has been sent.'}, status=status.HTTP_200_OK)
        except User.DoesNotExist:
            # Return 200 to avoid user enumeration
            return Response({'message': 'If this email exists, a password reset link will be sent.'}, status=status.HTTP_200_OK)

class ResetPasswordView(generics.GenericAPIView):
    serializer_class = ResetPasswordSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uidb64 = serializer.validated_data['uidb64']
        token = serializer.validated_data['token']
        new_password = serializer.validated_data['new_password']

        try:
            uid = smart_str(urlsafe_base64_decode(uidb64))
            user = User.objects.get(pk=uid)
            if not PasswordResetTokenGenerator().check_token(user, token):
                return Response({'error': 'Invalid or expired token.'}, status=status.HTTP_400_BAD_REQUEST)

            user.set_password(new_password)
            user.save()
            return Response({'message': 'Password has been reset successfully.'}, status=status.HTTP_200_OK)
        except (DjangoUnicodeDecodeError, User.DoesNotExist):
            return Response({'error': 'Invalid or expired link.'}, status=status.HTTP_400_BAD_REQUEST)
        

class FeedbackCreateView(generics.CreateAPIView):
    serializer_class = FeedbackSerializer
    permission_classes = [permissions.IsAuthenticated]

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def submit_diet_feedback(request):
    serializer = DietFeedbackSerializer(data=request.data)
    if serializer.is_valid():
        serializer.save(user=request.user)
        return Response({"message": "Feedback submitted successfully."}, status=status.HTTP_201_CREATED)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_feedback_for_recommendation(request, recommendation_id):

    feedbacks = DietFeedback.objects.filter(recommendation_id=recommendation_id, user=request.user)
    serializer = DietFeedbackSerializer(feedbacks, many=True)
    return Response(serializer.data)