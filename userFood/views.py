from subscriptions.utils import require_plan_feature
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from userProfile.models import UserProfile
from .models import UserMeal, FoodItem, Allergen, FoodType, MealType, normalize_food_name, display_food_name
from .serializers import UserMealSerializer, UserMealWithAttributesSerializer
from utils.utils import calculate_target_nutrients, get_target_nutrients, send_email_notification_CALORIE, send_sms_notification
import base64
from utils.gemini import fetch_nutrition_from_gemini, GeminiUnavailableError, analyze_meal_photo_gemini
from utils.pagination import StandardResultsSetPagination
from django.db.models import Q
from django.utils.timezone import make_aware
from rest_framework.decorators import api_view, permission_classes, action
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from fuzzywuzzy import process
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status, filters
from django.shortcuts import get_object_or_404
import logging
from datetime import date, timedelta, datetime, time
from django.utils import timezone
from django.utils.timezone import now
from django.utils.dateparse import parse_date
from django.db import transaction
from django.contrib.postgres.search import TrigramSimilarity
from dateutil import parser
import traceback
from django.db.models import Sum

logger = logging.getLogger(__name__)


# FUZZY_MATCH_THRESHOLD = 90

# class UserMealViewSet(viewsets.ModelViewSet):
#     serializer_class = UserMealSerializer
#     permission_classes = [IsAuthenticated]
#     pagination_class = StandardResultsSetPagination
#     filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
#     ordering_fields = ['consumed_at']
#     ordering = ['-consumed_at']
#     filterset_fields = ['date', 'meal_type']

#     def get_queryset(self):

#         return UserMeal.objects.filter(user=self.request.user).order_by('-consumed_at')

#     def create(self, request, *args, **kwargs):
#         def process_meal(item_data):
#             food_name = item_data.get("food_name", "").strip().lower()
#             if not food_name:
#                 raise ValueError("`food_name` cannot be empty.")

#             quantity = float(item_data.get("quantity", 1))
#             unit = item_data.get("unit", "g")
#             meal_type = item_data.get("meal_type", "breakfast")
#             remarks = item_data.get("remarks", "")
#             consumed_at_str = item_data.get("consumed_at")
#             date_str = item_data.get("date")

#             try:
#                 consumed_at = parser.parse(consumed_at_str) if consumed_at_str else timezone.now()
#                 date = parser.parse(date_str).date() if date_str else consumed_at.date()
#             except Exception as e:
#                 raise ValueError(f"Invalid date/time format: {e}")

#             food = FoodItem.objects.filter(name__iexact=food_name).first()
#             if not food:
#                 all_names = list(FoodItem.objects.values_list("name", flat=True))
#                 if all_names:
#                     match_result = process.extractOne(food_name, all_names)
#                     if match_result and match_result[1] >= FUZZY_MATCH_THRESHOLD:
#                         food = FoodItem.objects.get(name=match_result[0])

#             if not food:
#                 try:
#                     print(f"Food '{food_name}' not found. Querying Gemini...")
#                     gemini_data = fetch_nutrition_from_gemini(food_name, quantity, unit)
#                     food = FoodItem.objects.create(**gemini_data)
#                     print(f"Created new food item '{food.name}' via Gemini.")
#                 except Exception as e:
#                     raise ValueError(f"AI nutrition lookup failed for '{food_name}': {e}")

#             return UserMeal.objects.create(
#                 user=request.user,
#                 food_item=food,
#                 food_name=food.name,
#                 quantity=quantity,
#                 unit=unit,
#                 meal_type=meal_type,
#                 remarks=remarks,
#                 calories=food.calories,
#                 protein=food.protein,
#                 carbs=food.carbs,
#                 fats=food.fats,
#                 sugar=food.sugar,
#                 fiber=food.fiber,
#                 estimated_gi=food.estimated_gi,
#                 glycemic_load=food.glycemic_load,
#                 food_type=food.food_type,
#                 consumed_at=consumed_at,
#                 date=date
#             )

#         try:
#             payload = request.data
#             meals = [process_meal(item) for item in payload] if isinstance(payload, list) else [process_meal(payload)]
#             serializer = self.get_serializer(meals, many=True)

#             target_date = meals[0].date
#             start_of_day = make_aware(datetime.combine(target_date, time.min))
#             end_of_day = make_aware(datetime.combine(target_date, time.max))

#             totals = UserMeal.objects.filter(
#                 user=request.user,
#                 consumed_at__range=(start_of_day, end_of_day)
#             ).aggregate(
#                 total_calories=Sum('calories'),
#                 total_protein=Sum('protein'),
#                 total_carbs=Sum('carbs'),
#                 total_fats=Sum('fats'),
#                 total_sugar=Sum('sugar'),
#                 total_fiber=Sum('fiber'),
#             )
#             totals = {k: float(v) if v else 0 for k, v in totals.items()}

#             target_data = get_target_nutrients(request.user)
#             recommended_calories = target_data.get("recommended_calories", 0)

#             messages = []
#             if totals["total_calories"] >= recommended_calories:
#                 messages.append("✅ You've reached your daily calorie target!")


#             if messages and request.user.email:
#                 send_email_notification_CALORIE(
#                     request.user.email,
#                     "🎉 Nutrition Target Met!",
#                     "\n".join(messages),
#                     totals["total_calories"],
#                     recommended_calories,
#                     str(target_date)
#                 )

#             return Response({
#                 "message": "Meal logged successfully.",
#                 "notifications": messages,
#                 "totals": totals,
#                 "data": serializer.data
#             }, status=status.HTTP_201_CREATED)

#         except ValueError as e:
#             return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

#         except Exception as e:
#             import traceback
#             traceback.print_exc()
#             return Response({
#                 "error": "An unexpected error occurred while logging meals.",
#                 "details": str(e)
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     def partial_update(self, request, *args, **kwargs):
#         instance = self.get_object()
#         data = request.data

#         food_name = data.get("food_name", "").strip().lower()

#         if food_name:
#             food = FoodItem.objects.filter(name__iexact=food_name).first()
#             if not food:
#                 all_names = list(FoodItem.objects.values_list("name", flat=True))
#                 if all_names:
#                     match_result = process.extractOne(food_name, all_names)
#                     if match_result and match_result[1] >= FUZZY_MATCH_THRESHOLD:
#                         food = FoodItem.objects.get(name=match_result[0])

#             if not food:
#                 try:
#                     print(f"PATCH: Food '{food_name}' not found. Querying Gemini...")
#                     gemini_data = fetch_nutrition_from_gemini(food_name)
#                     food = FoodItem.objects.create(**gemini_data)
#                     print(f"Created new food '{food.name}' via Gemini in PATCH.")
#                 except Exception as e:
#                     return Response({"error": f"AI lookup failed: {str(e)}"}, status=status.HTTP_400_BAD_REQUEST)

#             instance.food_item = food
#             instance.food_name = food.name

#         if "quantity" in data:
#             instance.quantity = float(data["quantity"])

#         instance.unit = data.get("unit", instance.unit)
#         instance.meal_type = data.get("meal_type", instance.meal_type)
#         instance.remarks = data.get("remarks", instance.remarks)

#         # ✅ Recalculate ALL nutrition proportionally
#         base_quantity = float(instance.food_item.gram_equivalent or 100)
#         factor = instance.quantity / base_quantity

#         def calc(value):
#             return round(value * factor, 2) if value is not None else 0

#         instance.calories = calc(instance.food_item.calories)
#         instance.protein = calc(instance.food_item.protein)
#         instance.carbs = calc(instance.food_item.carbs)
#         instance.fats = calc(instance.food_item.fats)
#         instance.sugar = calc(instance.food_item.sugar)
#         instance.fiber = calc(instance.food_item.fiber)
#         instance.saturated_fat_g = calc(instance.food_item.saturated_fat_g)
#         instance.trans_fat_g = calc(instance.food_item.trans_fat_g)
#         instance.estimated_gi = instance.food_item.estimated_gi
#         instance.glycemic_load = calc(instance.food_item.glycemic_load)
#         instance.sodium_mg = calc(instance.food_item.sodium_mg)
#         instance.potassium_mg = calc(instance.food_item.potassium_mg)
#         instance.iron_mg = calc(instance.food_item.iron_mg)
#         instance.calcium_mg = calc(instance.food_item.calcium_mg)
#         instance.iodine_mcg = calc(instance.food_item.iodine_mcg)
#         instance.zinc_mg = calc(instance.food_item.zinc_mg)
#         instance.magnesium_mg = calc(instance.food_item.magnesium_mg)
#         instance.selenium_mcg = calc(instance.food_item.selenium_mcg)
#         instance.cholesterol_mg = calc(instance.food_item.cholesterol_mg)
#         instance.omega_3_g = calc(instance.food_item.omega_3_g)
#         instance.vitamin_d_mcg = calc(instance.food_item.vitamin_d_mcg)
#         instance.vitamin_b12_mcg = calc(instance.food_item.vitamin_b12_mcg)
#         instance.food_type = instance.food_item.food_type

#         instance.save()

#         serializer = self.get_serializer(instance)
#         return Response({
#             "message": "Meal updated successfully.",
#             "data": serializer.data
#         }, status=status.HTTP_200_OK)


FUZZY_MATCH_THRESHOLD = 0.9


class UserMealViewSet(viewsets.ModelViewSet):
    serializer_class = UserMealWithAttributesSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    ordering_fields = ['consumed_at']
    ordering = ['-consumed_at']
    filterset_fields = ['date', 'meal_type']

    def get_queryset(self):
        qs = UserMeal.objects.filter(user=self.request.user).order_by('-consumed_at')
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')
        date_single = self.request.query_params.get('date')
        if start_date and end_date:
            qs = qs.filter(date__range=(start_date, end_date))
        elif start_date:
            qs = qs.filter(date__gte=start_date)
        elif end_date:
            qs = qs.filter(date__lte=end_date)
        elif date_single:
            qs = qs.filter(date=date_single)
        return qs

    # --- THIS IS THE FIXED FUNCTION ---
# --- THIS IS THE UPDATED FUNCTION ---
    def _find_or_create_food_item(self, food_name: str, quantity: float, unit: str, remarks: str = "") -> 'FoodItem':
        """
        Finds a food item by exact normalized name_key, or creates one via Gemini.
        If remarks contain preparation notes or ingredients (e.g. 'with 3 tbsp bhindi'),
        Gemini calculates accurate composite nutrition.
        """
        raw = food_name.strip()
        if not raw:
            raise ValueError("`food_name` cannot be empty.")

        clean_remarks = (remarks or "").strip()
        display = display_food_name(raw)

        # If user supplied remarks with ingredients or preparation notes:
        if clean_remarks:
            # Check if a composite item already exists in DB
            composite_key = normalize_food_name(f"{raw} {clean_remarks}")
            food = FoodItem.objects.filter(name__iexact=composite_key).first()
            if not food:
                food = FoodItem.objects.filter(name__iexact=f"{raw} with {clean_remarks}").first()
            if food and (food.calories or 0) > 0:
                return food

            # Call Gemini with the dish name + remarks to calculate accurate combined nutrition
            print(f"🔄 Gemini lookup for '{display}' with remarks: '{clean_remarks}'...")
            gemini_food = fetch_nutrition_from_gemini(display, quantity, unit, remarks=clean_remarks)
            if not gemini_food or (gemini_food.calories or 0) <= 0:
                raise ValueError(f"Could not find valid nutrition info for '{display}' with remarks '{clean_remarks}'")

            print(f"✅ Gemini resolved '{display}' + remarks → '{gemini_food.name}'.")
            return gemini_food

        # Standard flow without remarks:
        lookup_key = normalize_food_name(raw)   # e.g. "white rice"

        # Exact match (case-insensitive) on existing FoodItem.name without modifying FoodItem table
        food = FoodItem.objects.filter(name__iexact=lookup_key).first()
        if not food:
            food = FoodItem.objects.filter(name__iexact=raw).first()
        if food and (food.calories or 0) > 0:
            return food

        # No match — call Gemini to collect real nutrition data
        print(f"🔄 Gemini fallback for '{display}' (key='{lookup_key}')...")
        gemini_food = fetch_nutrition_from_gemini(display, quantity, unit)

        if not gemini_food or (gemini_food.calories or 0) <= 0:
            raise ValueError(f"Could not find valid nutrition info for '{display}'")

        print(f"✅ Gemini resolved '{display}' → '{gemini_food.name}'.")
        return gemini_food

    def create(self, request, *args, **kwargs):
        require_plan_feature(self.request.user, "meal_log_allowed")

        def process_meal(item_data):
            raw_name = item_data.get("food_name", "").strip()
            if not raw_name:
                raise ValueError("`food_name` cannot be empty.")

            quantity = float(item_data.get("quantity", 1))
            unit     = item_data.get("unit", "Gram")
            remarks  = item_data.get("remarks", "")

            food = self._find_or_create_food_item(raw_name, quantity, unit, remarks=remarks)

            # Store clean display name: use canonical food.name (correcting any typo)
            clean_name = food.name if food and food.name else display_food_name(raw_name)

            consumed_at_str = item_data.get("consumed_at")
            date_str        = item_data.get("date")
            try:
                consumed_at = parser.parse(consumed_at_str) if consumed_at_str else timezone.now()
                date        = parser.parse(date_str).date() if date_str else consumed_at.date()
            except Exception as e:
                raise ValueError(f"Invalid date/time format: {e}")

            meal = UserMeal(
                user=request.user,
                food_item=food,
                food_name=clean_name,
                quantity=quantity,
                unit=unit,
                portion_size=item_data.get("portion_size", "Medium"),
                meal_type=item_data.get("meal_type", "Breakfast"),
                remarks=item_data.get("remarks", ""),
                consumed_at=consumed_at,
                date=date,
            )
            meal.save()
            return meal

        try:
            payload = request.data
            with transaction.atomic():
                meals = [process_meal(item) for item in payload] if isinstance(
                    payload, list) else [process_meal(payload)]

            serializer = self.get_serializer(meals, many=True)
            if not meals:
                return Response({"message": "No meals to log."}, status=status.HTTP_400_BAD_REQUEST)

            target_date = meals[0].date
            start_of_day = make_aware(datetime.combine(target_date, time.min))
            end_of_day = make_aware(datetime.combine(target_date, time.max))
            totals = UserMeal.objects.filter(user=request.user, consumed_at__range=(start_of_day, end_of_day)).aggregate(
                total_calories=Sum('calories'), total_protein=Sum('protein'),
                total_carbs=Sum('carbs'), total_fats=Sum('fats'),
                total_sugar=Sum('sugar'), total_fiber=Sum('fiber'),
            )
            totals = {k: float(v) if v is not None else 0 for k,
                      v in totals.items()}
            target_data = get_target_nutrients(request.user)
            recommended_calories = target_data.get("recommended_calories", 0)
            messages = []
            if totals.get("total_calories", 0) >= recommended_calories:
                messages.append("✅ You've reached your daily calorie target!")
            if messages and request.user.email:
                send_email_notification_CALORIE(
                    request.user.email, "🎉 Nutrition Target Met!", "\n".join(
                        messages),
                    totals.get("total_calories", 0), recommended_calories, str(
                        target_date)
                )

            return Response({
                "message": "Meal logged successfully.", "notifications": messages,
                "totals": totals, "data": serializer.data
            }, status=status.HTTP_201_CREATED)

        except (ValueError, ValidationError) as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except GeminiUnavailableError:
            return Response(
                {"error": "Nutrition lookup is temporarily unavailable. Your meal was saved without nutrition data."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )
        except Exception:
            traceback.print_exc()
            return Response({"error": "An unexpected error occurred while logging meals."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path='recent')
    def recent(self, request):
        """
        GET /logmeals/recent/
        Returns last 10 distinct foods logged by this user for quick re-log.
        """
        seen_keys = set()
        recent_meals = []
        qs = UserMeal.objects.filter(
            user=request.user
        ).select_related('food_item').order_by('-consumed_at')

        for meal in qs:
            name = meal.food_name or ''
            key  = normalize_food_name(name)
            if key and key not in seen_keys:
                seen_keys.add(key)
                recent_meals.append({
                    'food_name':      name,
                    'food_item_id':   meal.food_item_id,
                    'last_quantity':  meal.quantity,
                    'last_unit':      meal.unit,
                    'last_calories':  meal.calories,
                    'gram_equivalent': meal.food_item.gram_equivalent if meal.food_item else None,
                    'effective_grams': round(meal._get_effective_grams(), 2) if hasattr(meal, '_get_effective_grams') else None,
                })
            if len(recent_meals) >= 10:
                break

        return Response({'recent': recent_meals})

    def update(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        data = request.data
        try:
            with transaction.atomic():
                def _parse_float(val):
                    if val in (None, ""):
                        return None
                    try:
                        f = float(val)
                        return f if f > 0 else None
                    except (TypeError, ValueError):
                        return None

                exact_g = _parse_float(data.get("exact_grams")) if "exact_grams" in data else None
                exact_m = _parse_float(data.get("exact_ml")) if "exact_ml" in data else None

                if exact_g:
                    instance.quantity = exact_g
                    instance.unit = "Gram"
                elif exact_m:
                    instance.quantity = exact_m
                    instance.unit = "Milliliters"
                else:
                    if "quantity" in data:
                        instance.quantity = float(data["quantity"])
                    if "unit" in data:
                        instance.unit = data["unit"]

                if "food_name" in data and data["food_name"].strip():
                    raw_name = data["food_name"].strip()
                    current_food_name = instance.food_item.name if instance.food_item else ""
                    if raw_name.lower() != current_food_name.lower():
                        instance.food_item = self._find_or_create_food_item(
                            raw_name, instance.quantity, instance.unit
                        )
                    instance.food_name = display_food_name(raw_name)

                if "portion_size" in data:
                    instance.portion_size = data["portion_size"]
                if "meal_type" in data:
                    instance.meal_type = data["meal_type"]
                if "remarks" in data:
                    instance.remarks = data["remarks"]

                if "consumed_at" in data:
                    instance.consumed_at = parser.parse(data["consumed_at"])
                if "date" in data:
                    instance.date = parser.parse(data["date"]).date()

                instance.save()

            serializer = self.get_serializer(instance)
            return Response({
                "message": "Meal updated successfully.", "data": serializer.data
            }, status=status.HTTP_200_OK)
        except (ValueError, ValidationError) as e:
            return Response({"error": f"Update failed: {str(e)}"}, status=status.HTTP_400_BAD_REQUEST)
        except Exception:
            traceback.print_exc()
            return Response({"error": "An unexpected error occurred during the update."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# RENAMED and REFACTORED for clarity and correct functionality
# Daily / Multi-day summary endpoint
class DailyUserMealSummaryView(APIView):
    """
    Provides a daily breakdown summary of meals for a date range (or 7-day summary ending on end_date).
    Supports:
      - ?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD (custom range)
      - ?end_date=YYYY-MM-DD (defaults to 7-day range ending on end_date)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        end_date_str = request.query_params.get('end_date')
        start_date_str = request.query_params.get('start_date')

        if not end_date_str and not start_date_str:
            return Response({"error": "An 'end_date' or 'start_date' query parameter is required. Use YYYY-MM-DD format."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if end_date_str and start_date_str:
                start_date = parse_date(start_date_str)
                end_date = parse_date(end_date_str)
                if not start_date or not end_date:
                    raise ValueError
                if start_date > end_date:
                    start_date, end_date = end_date, start_date
            elif end_date_str:
                end_date = parse_date(end_date_str)
                if not end_date:
                    raise ValueError
                start_date = end_date - timedelta(days=6)
            else:
                start_date = parse_date(start_date_str)
                if not start_date:
                    raise ValueError
                end_date = start_date

            meals = UserMeal.objects.filter(
                user=request.user, date__range=(start_date, end_date))

        except (ValueError, TypeError):
            return Response({"error": "Invalid date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)

        summary = (
            meals.values('date')
            .annotate(
                calories=Sum('calories'),
                protein=Sum('protein'),
                carbs=Sum('carbs'),
                fats=Sum('fats'),
                sugar=Sum('sugar'),
                fiber=Sum('fiber')
            )
            .order_by('date')
        )

        date_map = {item['date']: item for item in summary}
        response_data = []
        days_diff = (end_date - start_date).days + 1
        for i in range(days_diff):
            current_date = start_date + timedelta(days=i)
            day_data = date_map.get(current_date, {
                'date': current_date.isoformat(),
                'calories': 0,
                'protein': 0,
                'carbs': 0,
                'fats': 0,
                'sugar': 0,
                'fiber': 0
            })
            response_data.append(day_data)

        return Response(response_data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def targetNutrients(request):
    """
    Get user-specific calorie, macronutrient, water, and weight targets.
    Accepts optional 'current_date' (YYYY-MM-DD) for accurate age calculation.
    """
    try:
        current_date_str = request.query_params.get('current_date')
        today = parse_date(
            current_date_str) if current_date_str else date.today()

        profile = UserProfile.objects.get(user=request.user)
        targets = calculate_target_nutrients(profile, current_date=today)
        return Response(targets, status=status.HTTP_200_OK)

    except UserProfile.DoesNotExist:
        return Response({"error": "User profile not found."}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class targetNutrientsUpdate(APIView):
    """
    Provides a total summary for a single day or custom date range.
    Accepts:
      - ?date=YYYY-MM-DD (single day)
      - ?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD (date range)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        date_str = request.query_params.get('date')
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')

        if not date_str and not (start_date_str and end_date_str):
            return Response(
                {"error": "A 'date' or both 'start_date' and 'end_date' query parameters are required. Use YYYY-MM-DD format."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            if start_date_str and end_date_str:
                start_date = parse_date(start_date_str)
                end_date = parse_date(end_date_str)
                if not start_date or not end_date:
                    raise ValueError()
                if start_date > end_date:
                    start_date, end_date = end_date, start_date
            else:
                target_date = parse_date(date_str)
                if not target_date:
                    raise ValueError()
                start_date = target_date
                end_date = target_date
        except ValueError:
            return Response({"error": "Invalid date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)

        meals_in_range = UserMeal.objects.filter(
            user=request.user,
            date__range=(start_date, end_date)
        )

        totals = meals_in_range.aggregate(
            total_calories=Sum("calories", default=0),
            total_protein=Sum("protein", default=0),
            total_carbs=Sum("carbs", default=0),
            total_fats=Sum("fats", default=0),
            total_sugar=Sum("sugar", default=0),
            total_fiber=Sum("fiber", default=0),
        )

        days_count = (end_date - start_date).days + 1

        return Response({
            "date": start_date.isoformat() if start_date == end_date else None,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "days_count": days_count,
            "calories": totals["total_calories"] or 0,
            "protein": totals["total_protein"] or 0,
            "carbs": totals["total_carbs"] or 0,
            "fats": totals["total_fats"] or 0,
            "sugar": totals["total_sugar"] or 0,
            "fiber": totals["total_fiber"] or 0,
        })


# ================================================================
# ADD THIS to your userFood/views.py
# Step 1: Add these imports to the TOP of userFood/views.py:
#
#   from rest_framework.views import APIView
#   from rest_framework.permissions import IsAuthenticated
#   from rest_framework.response import Response
#   from channels.layers import get_channel_layer
#   from asgiref.sync import async_to_sync
#
# Step 2: Paste the class below at the BOTTOM of userFood/views.py
# ================================================================


class FoodSuggestionView(APIView):
    """
    GET /api/suggest-foods/

    Returns personalised food suggestions based on:
      • Remaining daily macros  (calories, protein, carbs, fats)
      • User's diet type, country, allergies, medical conditions
      • Active nutritionist diet plan (if any)
      • Gemini AI fallback when DB pool < 5 candidates

    Also triggers:
      • WebSocket push  — when protein remaining > 30 % of target
                          OR calories consumed < 60 %
      • Email queue flag — between 7 pm – 8 pm only (daily summary)

    Query params:
      ?meal_type=Lunch    (optional)
      ?limit=5            (optional, default 5, max 10)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from userFood.suggestions import build_suggestions
        from utils.resend_email import send_resend_email
        from django.utils import timezone

        user = request.user
        meal_type = request.query_params.get("meal_type") or None
        slot = request.query_params.get("slot") or None
        limit = min(int(request.query_params.get("limit", 5)), 10)

        # ── Period param (?period=daily or ?period=weekly) ───────
        # Overrides the global SUGGESTION_PERIOD_DAYS setting.
        period_param = request.query_params.get("period") or None
        if period_param not in ("daily", "weekly", None):
            period_param = None  # ignore invalid values

        result = build_suggestions(
            user=user, meal_type=meal_type, limit=limit, period=period_param, slot=slot)

        if "error" in result:
            return Response({"detail": result["error"]}, status=400)

        # ── WebSocket push ───────────────────────────────────────
        delivery = result.get("delivery", {})
        ws_pushed = False
        email_q = False

        if delivery.get("ws_should_push") and result.get("suggestions"):
            try:
                channel_layer = get_channel_layer()
                if channel_layer:
                    top = result["suggestions"][0]
                    remaining = result["remaining_nutrients"]
                    async_to_sync(channel_layer.group_send)(
                        f"user_{user.id}",
                        {
                            "type":           "send_suggestion",
                            "message":        result.get("overall_advice") or f"💡 You still need {remaining['protein_g']:.0f}g protein today",
                            "top_suggestion": top["food_name"],
                            "reason":         top["reasons"][0] if top.get("reasons") else "",
                            "calories_left":  remaining["calories"],
                            "slot":           result.get("slot"),
                        },
                    )
                    ws_pushed = True
            except Exception:
                pass  # No active WS connection — normal on Render, skip silently

        # ── Daily summary email (7 pm – 8 pm) ───────────────────
        # Dispatched in a background daemon thread so the HTTP response returns immediately
        # without waiting on external email network roundtrips.
        if delivery.get("email_should_queue"):
            try:
                import threading
                threading.Thread(
                    target=_send_daily_suggestion_email,
                    args=(user, result, send_resend_email),
                    daemon=True,
                ).start()
                email_q = True
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning(
                    f"Suggestion email thread dispatch failed: {exc}")

        return Response({
            "remaining_nutrients": result["remaining_nutrients"],
            "consumed":            result["consumed"],
            "targets":             result["targets"],
            "goal":                result["goal"],
            "suggestions":         result["suggestions"],
            "plan_reminder":       result["plan_reminder"],
            "overall_advice":      result.get("overall_advice", ""),
            "slot":                result.get("slot", "daily"),
            "health_context":      result.get("health_context", {}),
            "period":              result.get("period", "daily"),
            "delivery": {
                "ws_pushed":    ws_pushed,
                "email_queued": email_q,
            },
        })


class ScanMealPhotoView(APIView):
    """
    POST /api/userFood/scan-meal-photo/

    Scans a food or meal image using Gemini 2.5 Flash multimodal vision.
    Accepts:
      - Multipart/form-data with file field 'image'
      - JSON body with 'image_base64' (data URL or raw base64 string)
    Returns:
      {
        "success": True,
        "overall_description": "...",
        "suggested_meal_type": "...",
        "items": [
           {
             "food_name": "...",
             "quantity": 1.0,
             "unit": "Piece",
             "portion_size": "Medium",
             "gram_equivalent": 80.0,
             "calories": 120.0,
             "protein": 3.0,
             "carbs": 22.0,
             "fats": 1.5,
             "fiber": 2.0,
             "sugar": 0.5,
             "food_type": "Vegetarian",
             "confidence": 0.95,
             "description": "...",
             "matched_db_id": 123
           }
        ],
        "totals": { "calories": 450, "protein": 18, ... }
      }
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        image_bytes = None
        mime_type = "image/jpeg"

        # 1. Check if image file was uploaded via multipart/form-data
        if "image" in request.FILES:
            uploaded_file = request.FILES["image"]
            if uploaded_file.size > 15 * 1024 * 1024:
                return Response({"error": "Image file too large (max 15MB)."}, status=status.HTTP_400_BAD_REQUEST)
            image_bytes = uploaded_file.read()
            mime_type = uploaded_file.content_type or "image/jpeg"

        # 2. Check if image was sent as base64 string
        elif "image_base64" in request.data:
            b64_str = request.data["image_base64"]
            if not b64_str or not isinstance(b64_str, str):
                return Response({"error": "Invalid base64 image data provided."}, status=status.HTTP_400_BAD_REQUEST)
            if "," in b64_str:
                header, b64_data = b64_str.split(",", 1)
                if "image/png" in header:
                    mime_type = "image/png"
                elif "image/webp" in header:
                    mime_type = "image/webp"
                elif "image/heic" in header:
                    mime_type = "image/heic"
                else:
                    mime_type = "image/jpeg"
            else:
                b64_data = b64_str
            try:
                image_bytes = base64.b64decode(b64_data)
            except Exception as e:
                return Response({"error": f"Invalid base64 image data: {str(e)}"}, status=status.HTTP_400_BAD_REQUEST)

        if not image_bytes:
            return Response(
                {"error": "Please provide an image file ('image') or base64 data ('image_base64')."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            result = analyze_meal_photo_gemini(image_bytes=image_bytes, mime_type=mime_type)
            return Response(result, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"ScanMealPhotoView error: {e}", exc_info=True)
            return Response(
                {"error": f"Failed to analyze meal photo: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


def _send_daily_suggestion_email(user, result, send_resend_email):
    """Sends the 7 pm daily nutrition-summary email."""
    from django.utils import timezone

    today = timezone.now().date()
    remaining = result["remaining_nutrients"]
    suggestions = result["suggestions"][:3]
    goal = result["goal"]

    rows_html = "".join([
        f"""
        <tr>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9">{s['food_name']}</td>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9;text-align:center">{s['calories']:.0f} kcal</td>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#00ff88;text-align:center">{s['protein']:.1f}g</td>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9">{', '.join(s['reasons'][:2])}</td>
        </tr>"""
        for s in suggestions
    ])

    plan_html = ""
    pr = result.get("plan_reminder")
    if pr:
        plan_html = f"""
        <div style="background:#0d1117;border-left:3px solid #00d4ff;
                    border-radius:6px;padding:14px;margin:20px 0">
          <p style="color:#00d4ff;margin:0;font-size:13px;font-weight:600">
            📋 Diet Plan Reminder
          </p>
          <p style="color:#c9d1d9;margin:6px 0 0;font-size:13px">{pr['message']}</p>
        </div>"""

    html = f"""
    <html><body style="background:#080c10;font-family:sans-serif;padding:30px">
    <div style="max-width:600px;margin:auto;background:#0d1117;
                border:1px solid #1e2d3d;border-radius:12px;padding:30px">

      <h2 style="color:#00d4ff;margin:0 0 4px">🥗 Daily Nutrition Summary</h2>
      <p style="color:#6e7d8f;font-size:12px;margin:0 0 24px">{today} · Goal: {goal}</p>

      <table style="width:100%;border-collapse:collapse;margin-bottom:16px">
        <tr style="background:#111820">
          <th style="padding:8px;border:1px solid #1e2d3d;color:#6e7d8f;text-align:left">Nutrient</th>
          <th style="padding:8px;border:1px solid #1e2d3d;color:#6e7d8f">Remaining</th>
        </tr>
        <tr>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9">Calories</td>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#00d4ff;text-align:center">
            {remaining['calories']:.0f} kcal</td>
        </tr>
        <tr>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9">Protein</td>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#00ff88;text-align:center">
            {remaining['protein_g']:.1f}g</td>
        </tr>
        <tr>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9">Carbs</td>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9;text-align:center">
            {remaining['carbs_g']:.1f}g</td>
        </tr>
        <tr>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9">Fats</td>
          <td style="padding:10px;border:1px solid #1e2d3d;color:#c9d1d9;text-align:center">
            {remaining['fats_g']:.1f}g</td>
        </tr>
      </table>

      {plan_html}

      <h3 style="color:#fff;margin:20px 0 12px">💡 Suggested Foods for Tonight</h3>
      <table style="width:100%;border-collapse:collapse">
        <tr style="background:#111820">
          <th style="padding:8px;border:1px solid #1e2d3d;color:#6e7d8f;text-align:left">Food</th>
          <th style="padding:8px;border:1px solid #1e2d3d;color:#6e7d8f">Cal</th>
          <th style="padding:8px;border:1px solid #1e2d3d;color:#6e7d8f">Protein</th>
          <th style="padding:8px;border:1px solid #1e2d3d;color:#6e7d8f;text-align:left">Why</th>
        </tr>
        {rows_html}
      </table>

      <p style="color:#6e7d8f;font-size:11px;margin-top:28px;text-align:center">
        TrackIntake · Stay consistent, hit your goals 💪
      </p>
    </div></body></html>"""

    send_resend_email(
        to=user.email,
        subject=f"🥗 Your Daily Nutrition Summary – {today}",
        html=html,
    )
