import dotenv
from userFood.models import FoodItem, FoodType, MealType, Allergen, LEVEL_CHOICES, normalize_food_name, display_food_name
from google import genai
from google.genai import types
from django.db import transaction
from django.utils import timezone
import json
import traceback
import time
import logging
import os
from pathlib import Path

# Attribute imports kept for backward compat but no longer called in main flow
try:
    from userFood.services.attribute_matcher import link_food_attributes as _link_food_attributes
except ImportError:
    _link_food_attributes = None

try:
    from userFood.gemini_attributes import apply_gemini_attributes_to_food_if_missing as _apply_gemini_attrs
except ImportError:
    _apply_gemini_attrs = None


class GeminiUnavailableError(Exception):
    """Raised when Gemini returns a transient error (503, 429, network timeout)."""
    pass


# Load .env BEFORE anything else
env_path = Path(__file__).resolve().parent.parent / '.env'
if env_path.exists():
    dotenv.load_dotenv(env_path, override=True)


def get_gemini_api_key():
    if env_path.exists():
        dotenv.load_dotenv(env_path, override=True)
    return os.getenv("GEMINI_API_KEY")


def get_gemini_models():
    """Retrieve primary model and fallback model from environment variables."""
    if env_path.exists():
        dotenv.load_dotenv(env_path, override=True)
    primary = os.getenv("GEMINI_MODEL")
    fallback = os.getenv("GEMINI_FALLBACK_MODEL")

    models = []
    if primary and primary.strip():
        models.append(primary.strip())
    if fallback and fallback.strip() and fallback.strip() not in models:
        models.append(fallback.strip())
    return models


GEMINI_API_KEY = get_gemini_api_key()
GEMINI_MODEL = os.getenv("GEMINI_MODEL")
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL")


def get_client():
    api_key = get_gemini_api_key()
    if not api_key:
        raise RuntimeError("❌ GEMINI_API_KEY not found in environment variables.")
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=35000),
    )


client = None
try:
    if GEMINI_API_KEY:
        client = get_client()
except Exception:
    pass

logger = logging.getLogger(__name__)


def generate_content_with_fallback(contents, config=None):
    """Try primary model from env first; if it fails, retry with fallback model from env."""
    models_to_try = get_gemini_models()
    if not models_to_try:
        raise RuntimeError("❌ No GEMINI_MODEL configured in environment variables.")

    current_client = get_client()

    last_err = None
    for m in models_to_try:
        try:
            kwargs = {"model": m, "contents": contents}
            if config is not None:
                kwargs["config"] = config
            return current_client.models.generate_content(**kwargs)
        except Exception as e:
            last_err = e
            logger.warning("Gemini model %s failed: %s. Trying fallback if available...", m, e)
    raise last_err

# Import Django models AFTER env is loaded


def get_nullable_float(data: dict, key: str):
    """
    Safely extracts a float value from a dictionary.
    Returns None if the key is missing, the value is null, or it cannot be converted to a float.
    """
    value = data.get(key)
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


@transaction.atomic
def fetch_nutrition_from_gemini(food_name: str, quantity: float, unit: str, remarks: str = "") -> FoodItem:
    """
    Fetches nutritional data from Gemini for a food not found in the DB.
    Saves/updates the FoodItem permanently (Gemini as data collector, not generator).

    Rules:
    - name_key is used for all DB lookups (normalized lowercase exact match)
    - Never overwrites is_verified=True records
    - Enforces gram_equivalent > 0
    - If remarks contain ingredients, additions, or cooking method, adjusts nutrition and name accordingly
    """
    # Build clean names for lookup and prompt
    lookup_key   = normalize_food_name(food_name)    # e.g. "white rice"
    display_name = display_food_name(food_name)      # e.g. "White Rice"

    clean_remarks = (remarks or "").strip()
    if clean_remarks:
        food_query = f"{quantity} {unit} of {display_name} (Preparation / additions / ingredients: {clean_remarks})"
    else:
        food_query = f"{quantity} {unit} of {display_name}"

    prompt = f"""
Return nutrition data for: "{food_query}"


Rules:
- Match the exact serving size specified.
- Use reliable nutrition data (USDA-style).
- If additional preparation notes, ingredients, or cooking specifications are provided in parentheses/remarks (e.g. 'with mixed vegetables, 3 tbsp bhindi', 'cooked in 1 tsp olive oil', 'no sugar'), accurately calculate and adjust the nutrition (calories, protein, carbs, fats, fiber, etc.) to reflect the base food plus all specified additions and cooking methods, and reflect the dish name in "food_item.name" (e.g. "Oats with Mixed Vegetables and Bhindi").
- If the remarks are purely non-dietary or situational notes (e.g. 'ate at desk', 'had it at 9am'), calculate standard nutrition for the base food and do not alter the dish name.
- In the "food_item.name" field, use the standard, correct English/culinary spelling of the dish (e.g. if the user input contains a typo like "paniir masala" or "chiken curry", correct it to the canonical "Paneer Masala" or "Chicken Curry").
- Every numeric field MUST be a JSON number (e.g. 320.5), never a string, never null, never a placeholder.
- Output valid JSON only, no extra text.
# === Changes made by Ananya (Start) ===
You MUST preserve ALL existing response fields exactly as before.

Backwards compatible extension:
- Add a REQUIRED top-level field named "attributes".
- The "attributes" field must always be present.
- Generate at least 3 meaningful attributes whenever possible.
- Return an empty array only if no meaningful attributes exist.
- "attributes" must be an array of objects of the form:
  {{
    "name": <string>,
    "required": <boolean>,
    "options": [
      {{"value": <string>, "nutrition_multiplier": <number>}},
      ...
    ]
  }}
- If no meaningful attributes exist, return:
  "attributes": []
- Never omit the "attributes" field.
- Attributes inference must be dynamic (no hardcoding food-specific templates).
- Infer attributes that can affect serving size, ingredients, preparation, or nutrition.

{{
  "source_url": "",
  "food_item": {{
    "name": "Quesadilla",
    "default_quantity": {quantity},
    "default_unit": "{unit}",
    "gram_equivalent": 200,
    "calories": 450,
    "protein": 18.5,
    "carbs": 42.0,
    "fats": 22.0,
    "sugar": 2.1,
    "fiber": 3.0,
    "saturated_fat_g": 9.0,
    "trans_fat_g": 0.1,
    "estimated_gi": 55,
    "glycemic_load": 23,
    "sodium_mg": 680,
    "potassium_mg": 290,
    "iron_mg": 2.1,
    "calcium_mg": 310,
    "iodine_mcg": 0,
    "zinc_mg": 1.8,
    "magnesium_mcg": 28,
    "selenium_mcg": 12,
    "cholesterol_mg": 55,
    "omega_3_g": 0.1,
    "vitamin_d_mcg": 0.3,
    "vitamin_b12_mcg": 0.6,
    "fodmap_level": "Medium",
    "spice_level": "Low",
    "purine_level": "Low"
  }},
  "food_types": ["Non-Vegetarian"],
  "meal_types": ["Lunch", "Dinner"],
  "allergens": ["Gluten", "Dairy"],

  "attributes": [
    {{
      "name": "Size",
      "required": true,
      "options": [
        {{"value": "Small", "nutrition_multiplier": 0.8}},
        {{"value": "Medium", "nutrition_multiplier": 1.0}},
        {{"value": "Large", "nutrition_multiplier": 1.3}}
      ]
    }}
  ]
}}

Now return the same JSON structure with correct values for: "{food_query}"
"""
    try:
        response = generate_content_with_fallback(
            contents=prompt,
            config={"temperature": 0.0,
                    "response_mime_type": "application/json"},
        )
        print("\n========== GEMINI RESPONSE ==========")
        print(response.text)
        print("====================================\n")

        data = json.loads(response.text)
        item_data = data.get("food_item")
        if not item_data:
            raise ValueError("Gemini response missing 'food_item'.")

        standardized_name = display_food_name(item_data.get('name') or display_name)
        standardized_key  = normalize_food_name(standardized_name)

        def require_float(d, key, fallback=0.0):
            """Parse a numeric value; return fallback only if truly absent or unparseable."""
            val = d.get(key)
            if val is None:
                return fallback
            try:
                return float(val)
            except (ValueError, TypeError):
                return fallback

        gram_eq = require_float(item_data, 'gram_equivalent', 0.0)
        if gram_eq <= 0:
            # Infer gram_equivalent from the query unit as a fallback
            from userFood.models import MASS_UNIT_TO_GRAMS, SERVING_UNIT_TO_GRAMS
            unit_lower = (unit or '').lower()
            if unit_lower in MASS_UNIT_TO_GRAMS:
                gram_eq = quantity * MASS_UNIT_TO_GRAMS[unit_lower]
            elif unit_lower in SERVING_UNIT_TO_GRAMS:
                gram_eq = SERVING_UNIT_TO_GRAMS[unit_lower]
            else:
                gram_eq = max(quantity * 100.0, 100.0)
            logger.warning(
                "Gemini returned gram_equivalent=0 for '%s'. Inferred %.1fg from unit '%s'.",
                standardized_name, gram_eq, unit
            )

        food_item_defaults = {
            'default_quantity': require_float(item_data, 'default_quantity', quantity),
            'default_unit':     item_data.get('default_unit') or unit,
            'gram_equivalent':  gram_eq,
            'source_url':       data.get('source_url') or '',
            'calories':         require_float(item_data, 'calories'),
            'protein':          require_float(item_data, 'protein'),
            'carbs':            require_float(item_data, 'carbs'),
            'fats':             require_float(item_data, 'fats'),
            'sugar':            require_float(item_data, 'sugar'),
            'fiber':            require_float(item_data, 'fiber'),
            'saturated_fat_g':  require_float(item_data, 'saturated_fat_g'),
            'trans_fat_g':      require_float(item_data, 'trans_fat_g'),
            'estimated_gi':     require_float(item_data, 'estimated_gi'),
            'glycemic_load':    require_float(item_data, 'glycemic_load'),
            'sodium_mg':        require_float(item_data, 'sodium_mg'),
            'potassium_mg':     require_float(item_data, 'potassium_mg'),
            'iron_mg':          require_float(item_data, 'iron_mg'),
            'calcium_mg':       require_float(item_data, 'calcium_mg'),
            'iodine_mcg':       require_float(item_data, 'iodine_mcg'),
            'zinc_mg':          require_float(item_data, 'zinc_mg'),
            'magnesium_mg':     require_float(item_data, 'magnesium_mg'),
            'selenium_mcg':     require_float(item_data, 'selenium_mcg'),
            'cholesterol_mg':   require_float(item_data, 'cholesterol_mg'),
            'omega_3_g':        require_float(item_data, 'omega_3_g'),
            'vitamin_d_mcg':    require_float(item_data, 'vitamin_d_mcg'),
            'vitamin_b12_mcg':  require_float(item_data, 'vitamin_b12_mcg'),
            'fodmap_level':     (item_data.get('fodmap_level') or 'Low').title(),
            'spice_level':      (item_data.get('spice_level') or 'Low').title(),
            'purine_level':     (item_data.get('purine_level') or 'Low').title(),
            'is_verified':      False,
        }

        # Lookup by exact name (case-insensitive) to prevent duplicates and never mutate existing data
        existing = FoodItem.objects.filter(name__iexact=standardized_key).first()
        if not existing:
            existing = FoodItem.objects.filter(name__iexact=standardized_name).first()

        if existing:
            # If the correct food already exists in our table, DO NOT update or mutate it!
            logger.info(
                "Gemini: '%s' already exists in FoodItem table — reusing existing without modifying table.",
                existing.name
            )
            food_item_obj = existing
            created = False
        else:
            food_item_obj = FoodItem.objects.create(
                name=standardized_name,
                **food_item_defaults
            )
            created = True
            logger.info("Gemini: created new FoodItem '%s' (key='%s').", standardized_name, standardized_key)

        print(f"{'Created' if created else 'Updated'} FoodItem '{food_item_obj.name}': "
              f"cal={food_item_obj.calories} p={food_item_obj.protein} "
              f"c={food_item_obj.carbs} f={food_item_obj.fats}")

        food_types = [FoodType.objects.get_or_create(
            name=n.strip())[0] for n in data.get('food_types', [])]
        meal_types = [MealType.objects.get_or_create(
            name=n.strip())[0] for n in data.get('meal_types', [])]
        allergens = [Allergen.objects.get_or_create(name=n.strip())[0] for n in data.get(
            'allergens', []) if n.lower().strip() not in ('none', '')]
        food_item_obj.food_types.set(food_types)
        food_item_obj.meal_types.set(meal_types)
        food_item_obj.allergens.set(allergens)
        return food_item_obj

    except json.JSONDecodeError:
        print(
            f"❌ Gemini JSON Decode Error for '{food_query}'. Raw text:\n{response.text}")
        raise ValueError(
            f"Could not parse nutrition data from AI. Invalid JSON.")
    except Exception as e:
        err_str = str(e).lower()
        if any(code in err_str for code in ("503", "unavailable", "429", "resource_exhausted", "timeout", "deadline")):
            raise GeminiUnavailableError(
                f"Gemini temporarily unavailable for '{food_query}': {e}")
        traceback.print_exc()
        raise ValueError(
            f"An API or database error occurred for '{food_query}': {e}")


# Helper function (place in a utils.py file or above the main function)
def get_nullable_float2(data_dict: dict, key: str) -> float | None:
    """
    Safely gets a float from a dictionary key. Handles numbers, string-numbers,
    and None values. Returns None if conversion fails.
    """
    value = data_dict.get(key)
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


@transaction.atomic
def food_search_gemini(food_query: str) -> FoodItem | None:
    """
    Fetches a COMPLETE nutritional profile by parsing a natural language query.
    Relies on Gemini to identify the quantity, unit, and food from the query string
    (e.g., "1 piece of roti") and calculate the nutrition for that exact serving.

    Args:
        food_query (str): The user's full search query, including quantity and unit.

    Returns:
        The created or updated FoodItem model instance containing the nutritional
        data for the specified portion, or None if the query is not a food item.
    """
    if not food_query or not food_query.strip():
        return None

    clean_query = food_query.strip()

    # --- THE PROMPT IS NOW RE-ENGINEERED TO PARSE THE QUERY ---
    prompt = f"""
Provide the most accurate and COMPLETE nutritional information for the user's query: "{clean_query}".

🔥 CRITICAL INSTRUCTIONS:
1) Food Validation: If the query is NOT an edible food, ingredient, dish, beverage, or grocery item (for example, random characters like 'xyzabc123', gibberish, non-food objects), you MUST output:
{{
  "food_item": null,
  "status": "not_found"
}}
2) Intelligent Parsing: From the user's query ("{clean_query}"), identify the quantity, unit, and food composition. The nutrition MUST correspond exactly to this parsed serving.
3) Source Reliability: Base values ONLY on reputable databases (e.g., USDA).
4) Preserve Name EXACTLY: In the 'name' field, keep the user’s food name as-is (you may fix capitalization only). 
   - Example: "cabbage and bajra roti and peanuts" → name = "Cabbage and Bajra Roti and Peanuts".
   - NEVER replace ingredients or reinterpret the dish (do NOT turn cabbage into peas, do NOT change “roti” to “flatbread,” etc.).
5) Composition Handling: If the query adds components (e.g., “and peanuts”), retain the base dish and ADD the new component’s nutrients so totals reflect the full composition.
6) Data Completeness: Provide a value for EVERY key in the JSON structure. If a reliable value cannot be found, use numeric 0. Do not omit keys.
7) JSON Only: Output a single valid JSON object, no extra text or markdown.

JSON Structure (if valid food item):
{{
  "source_url": "<URL of the data source, if available>",
  "food_item": {{
    "name": "<The standardized name of the food, e.g., 'Roti', 'Paneer'>",
    "default_quantity": "<The numeric quantity you parsed from the query>",
    "default_unit": "<The unit you parsed from the query, e.g., 'piece', 'gram', 'cup'>",
    "gram_equivalent": "<The gram weight of the parsed serving>",
    "calories": "<number>",
    "protein": "<number>",
    "carbs": "<number>",
    "fats": "<number>",
    "sugar": "<number>",
    "fiber": "<number>",
    "saturated_fat_g": "<number>",
    "trans_fat_g": "<number>",
    "estimated_gi": "<number>",
    "glycemic_load": "<number>",
    "sodium_mg": "<number>",
    "potassium_mg": "<number>",
    "iron_mg": "<number>",
    "calcium_mg": "<number>",
    "iodine_mcg": "<number>",
    "zinc_mg": "<number>",
    "magnesium_mg": "<number>",
    "selenium_mcg": "<number>",
    "cholesterol_mg": "<number>",
    "omega_3_g": "<number>",
    "vitamin_d_mcg": "<number>",
    "vitamin_b12_mcg": "<number>",
    "fodmap_level": "<Low|Medium|High|None>",
    "spice_level": "<Low|Medium|High|None>",
    "purine_level": "<Low|Medium|High|None>"
  }},
  "food_types": ["<Vegetarian|Non-Vegetarian|Vegan>"],
  "meal_types": ["<Breakfast|Lunch|Dinner|Snack>"],
  "allergens": ["<Gluten|Dairy|Nuts|None>", "..."]
}}
"""
    try:
        print(f"🔄 Querying Gemini with natural language query: '{clean_query}'...")
        start_time = time.time()

        response = generate_content_with_fallback(
            contents=prompt,
            config={
                "temperature": 0.0,
                "response_mime_type": "application/json",
            },
        )

        elapsed_time = time.time() - start_time
        logger.warning(
            f"⏱️ Gemini response time (nutrition): {elapsed_time:.2f}s | food='{clean_query}'")

        data = json.loads(response.text)
        item_data = data.get("food_item")

        # If food_item is None, missing, a non-dict (e.g. string), or indicates not found
        if not item_data or not isinstance(item_data, dict):
            print(f"ℹ️ Gemini indicated '{clean_query}' is not a recognized food item.")
            return None

        status_text = str(data.get("status", "")).lower()
        if "not found" in status_text or "not_found" in status_text:
            print(f"ℹ️ Food not found status for '{clean_query}'.")
            return None

        # Use the standardized name from Gemini; this is the key for our database entry.
        standardized_name = str(item_data.get('name') or clean_query).strip()
        if not standardized_name:
            return None

        # If all nutrients are missing or N/A
        cal_val = get_nullable_float2(item_data, 'calories')
        prot_val = get_nullable_float2(item_data, 'protein')
        carbs_val = get_nullable_float2(item_data, 'carbs')
        fats_val = get_nullable_float2(item_data, 'fats')
        if cal_val is None and prot_val is None and carbs_val is None and fats_val is None:
            # Check if it was a non-food string
            print(f"ℹ️ No valid numeric nutrition data returned for '{clean_query}'.")
            return None

        food_item_defaults = {
            'source_url': data.get('source_url'),
            'default_quantity': get_nullable_float2(item_data, 'default_quantity') or 1.0,
            'default_unit': item_data.get('default_unit') or 'serving',
            'gram_equivalent': get_nullable_float2(item_data, 'gram_equivalent') or 0.0,

            # Nutritional data
            'calories': cal_val or 0.0,
            'protein': prot_val or 0.0,
            'carbs': carbs_val or 0.0,
            'fats': fats_val or 0.0,
            'sugar': get_nullable_float2(item_data, 'sugar') or 0.0,
            'fiber': get_nullable_float2(item_data, 'fiber') or 0.0,
            'saturated_fat_g': get_nullable_float2(item_data, 'saturated_fat_g') or 0.0,
            'trans_fat_g': get_nullable_float2(item_data, 'trans_fat_g') or 0.0,
            'estimated_gi': get_nullable_float2(item_data, 'estimated_gi') or 0.0,
            'glycemic_load': get_nullable_float2(item_data, 'glycemic_load') or 0.0,
            'sodium_mg': get_nullable_float2(item_data, 'sodium_mg') or 0.0,
            'potassium_mg': get_nullable_float2(item_data, 'potassium_mg') or 0.0,
            'iron_mg': get_nullable_float2(item_data, 'iron_mg') or 0.0,
            'calcium_mg': get_nullable_float2(item_data, 'calcium_mg') or 0.0,
            'iodine_mcg': get_nullable_float2(item_data, 'iodine_mcg') or 0.0,
            'zinc_mg': get_nullable_float2(item_data, 'zinc_mg') or 0.0,
            'magnesium_mg': get_nullable_float2(item_data, 'magnesium_mg') or 0.0,
            'selenium_mcg': get_nullable_float2(item_data, 'selenium_mcg') or 0.0,
            'cholesterol_mg': get_nullable_float2(item_data, 'cholesterol_mg') or 0.0,
            'omega_3_g': get_nullable_float2(item_data, 'omega_3_g') or 0.0,
            'vitamin_d_mcg': get_nullable_float2(item_data, 'vitamin_d_mcg') or 0.0,
            'vitamin_b12_mcg': get_nullable_float2(item_data, 'vitamin_b12_mcg') or 0.0,

            # Categorical data
            'fodmap_level': (item_data.get('fodmap_level') or 'Low').title(),
            'spice_level': (item_data.get('spice_level') or 'Low').title(),
            'purine_level': (item_data.get('purine_level') or 'Low').title(),
            'is_verified': False,
        }

        sid = transaction.savepoint()
        try:
            food_item_obj, created = FoodItem.objects.update_or_create(
                name__iexact=standardized_name,
                defaults={'name': standardized_name, **food_item_defaults}
            )

            # Safely link food attributes
            if _link_food_attributes:
                try:
                    _link_food_attributes(food_item_obj)
                except Exception as attr_err:
                    logger.warning(f"Attribute linking error for {food_item_obj.name}: {attr_err}")

            log_prefix = "✅ Created" if created else "✅ Updated"
            print(f"{log_prefix} food item '{food_item_obj.name}' with data for {food_item_obj.default_quantity} {food_item_obj.default_unit}.")

            # Handle M2M relationships
            food_types = [FoodType.objects.get_or_create(
                name=name.strip())[0] for name in data.get('food_types', []) if name and name.strip()]
            meal_types = [MealType.objects.get_or_create(
                name=name.strip())[0] for name in data.get('meal_types', []) if name and name.strip()]
            allergens = [Allergen.objects.get_or_create(name=name.strip())[0] for name in data.get(
                'allergens', []) if name and name.lower().strip() not in ('none', '')]

            food_item_obj.food_types.set(food_types)
            food_item_obj.meal_types.set(meal_types)
            food_item_obj.allergens.set(allergens)

            transaction.savepoint_commit(sid)
            return food_item_obj
        except Exception as db_err:
            transaction.savepoint_rollback(sid)
            logger.error(f"Database error saving food item '{clean_query}': {db_err}")
            return None

    except json.JSONDecodeError:
        print(f"❌ Gemini JSON Decode Error for '{clean_query}'.")
        return None
    except Exception as e:
        logger.error(f"An error occurred in food_search_gemini for '{clean_query}': {e}")
        return None


# ================================================================
# APPEND THIS ENTIRE BLOCK to the bottom of your utils/gemini.py
# ================================================================

def suggest_foods_gemini(remaining_nutrients: dict, user_profile, meal_type: str = None):
    """
    Fallback: ask Gemini for food suggestions when the DB pool is too small.
    Uses the same google.genai client already initialised at the top of gemini.py.
    Creates / updates FoodItem records so they are cached for future requests.
    Returns list of FoodItem instances.
    """
    import json as _json
    from userFood.models import FoodItem, FoodType, MealType, Allergen

    diet_type = getattr(user_profile, "diet_type",   "Any") or "Any"
    country = getattr(user_profile, "country",     "India") or "India"
    state = getattr(user_profile, "state",       "") or ""
    city = getattr(user_profile, "city",        "") or ""
    allergies = getattr(user_profile, "allergies",   "None") or "None"
    goal = getattr(user_profile, "goal", "Maintain Weight") or "Maintain Weight"
    is_diabetic = bool(getattr(user_profile, "is_diabetic", False))
    is_hypertensive = bool(getattr(user_profile, "is_hypertensive", False))
    has_heart = bool(getattr(user_profile, "has_heart_condition", False))
    has_thyroid = bool(getattr(user_profile, "has_thyroid_disorder", False))
    has_arthritis = bool(getattr(user_profile, "has_arthritis", False))
    has_gastric = bool(getattr(user_profile, "has_gastric_issues", False))
    other_chronic = getattr(user_profile, "other_chronic_condition", "") or "None"

    meal_hint = f"for {meal_type}" if meal_type else "for any meal"
    region_str = ", ".join(p for p in [city, state, country] if p)

    prompt = f"""
You are a clinical nutritionist AI. Suggest 5 whole-food meal options {meal_hint}
for a person with the following profile:
- Remaining calories today : {remaining_nutrients.get('calories', 400)} kcal
- Remaining protein today  : {remaining_nutrients.get('protein_g', 25)}g
- Primary Goal             : {goal}
- Diet type                : {diet_type}
- Region / cuisine pref    : {region_str}
- Allergies                : {allergies}
- Diabetic                 : {is_diabetic}
- Hypertensive (High BP)   : {is_hypertensive}
- Heart Condition          : {has_heart}
- Thyroid Disorder         : {has_thyroid}
- Arthritis                : {has_arthritis}
- Gastric / IBS            : {has_gastric}
- Other Medical Conditions : {other_chronic}

Rules:
1. Suggest region-appropriate foods for {region_str}.
2. Respect diet type — no Non-Vegetarian items if diet is vegetarian/vegan, and strictly avoid all listed allergens ({allergies}).
3. Each food's calories MUST be <= {remaining_nutrients.get('calories', 400) * 0.75:.0f} kcal.
4. Strictly tailor choices to the Primary Goal ({goal}) and all active conditions (if diabetic/low sugar: estimated_gi < 55 & minimal sugar; if hypertensive/low BP: low sodium; if heart: low saturated fat; if gastric: gentle/non-spicy; also honor '{other_chronic}').
5. Return ONLY a valid JSON array of exactly 5 objects. No markdown, no preamble.

Each object must use these exact keys:
{{
  "name": "<food name>",
  "default_quantity": <float>,
  "default_unit": "<piece|cup|bowl|g>",
  "gram_equivalent": <float or null>,
  "calories": <float>,
  "protein": <float>,
  "carbs": <float>,
  "fats": <float>,
  "fiber": <float or null>,
  "sugar": <float or null>,
  "saturated_fat_g": <float or null>,
  "trans_fat_g": <float or null>,
  "estimated_gi": <float or null>,
  "glycemic_load": <float or null>,
  "sodium_mg": <float or null>,
  "potassium_mg": <float or null>,
  "iron_mg": <float or null>,
  "calcium_mg": <float or null>,
  "iodine_mcg": <float or null>,
  "zinc_mg": <float or null>,
  "magnesium_mg": <float or null>,
  "selenium_mcg": <float or null>,
  "cholesterol_mg": <float or null>,
  "omega_3_g": <float or null>,
  "vitamin_d_mcg": <float or null>,
  "vitamin_b12_mcg": <float or null>,
  "fodmap_level": "<Low|Medium|High|None>",
  "spice_level": "<Low|Medium|High|None>",
  "purine_level": "<Low|Medium|High|None>",
  "food_types": ["<Vegetarian|Non-Vegetarian|Vegan>"],
  "meal_types": ["<Breakfast|Lunch|Dinner|Snack>"],
  "allergens": ["<name>"]
}}
"""

    try:
        response = generate_content_with_fallback(
            contents=prompt,
            config={
                "temperature": 0.2,
                "response_mime_type": "application/json",
            },
        )

        raw = response.text.strip()
        # Strip markdown fences if model adds them despite instructions
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]

        items = _json.loads(raw)
        if not isinstance(items, list):
            return []

        food_objects = []
        for item in items:
            name = (item.get("name") or "").strip()
            if not name:
                continue

            defaults = {
                "default_quantity":  get_nullable_float(item, "default_quantity") or 1.0,
                "default_unit":      item.get("default_unit") or "serving",
                "gram_equivalent":   get_nullable_float(item, "gram_equivalent"),
                "calories":          get_nullable_float(item, "calories") or 0.0,
                "protein":           get_nullable_float(item, "protein") or 0.0,
                "carbs":             get_nullable_float(item, "carbs") or 0.0,
                "fats":              get_nullable_float(item, "fats") or 0.0,
                "fiber":             get_nullable_float(item, "fiber"),
                "sugar":             get_nullable_float(item, "sugar"),
                "saturated_fat_g":   get_nullable_float(item, "saturated_fat_g"),
                "trans_fat_g":       get_nullable_float(item, "trans_fat_g"),
                "estimated_gi":      get_nullable_float(item, "estimated_gi"),
                "glycemic_load":     get_nullable_float(item, "glycemic_load"),
                "sodium_mg":         get_nullable_float(item, "sodium_mg"),
                "potassium_mg":      get_nullable_float(item, "potassium_mg"),
                "iron_mg":           get_nullable_float(item, "iron_mg"),
                "calcium_mg":        get_nullable_float(item, "calcium_mg"),
                "iodine_mcg":        get_nullable_float(item, "iodine_mcg"),
                "zinc_mg":           get_nullable_float(item, "zinc_mg"),
                "magnesium_mg":      get_nullable_float(item, "magnesium_mg"),
                "selenium_mcg":      get_nullable_float(item, "selenium_mcg"),
                "cholesterol_mg":    get_nullable_float(item, "cholesterol_mg"),
                "omega_3_g":         get_nullable_float(item, "omega_3_g"),
                "vitamin_d_mcg":     get_nullable_float(item, "vitamin_d_mcg"),
                "vitamin_b12_mcg":   get_nullable_float(item, "vitamin_b12_mcg"),
                "fodmap_level":      (item.get("fodmap_level") or "Low").title(),
                "spice_level":       (item.get("spice_level") or "Low").title(),
                "purine_level":      (item.get("purine_level") or "Low").title(),
                "is_verified":       False,
            }

            food_obj, _ = FoodItem.objects.update_or_create(
                name__iexact=name,
                defaults={"name": name, **defaults},
            )
            link_food_attributes(food_obj)

            # M2M
            ft_objs = [FoodType.objects.get_or_create(name=n.strip())[0]
                       for n in item.get("food_types", []) if n.strip()]
            mt_objs = [MealType.objects.get_or_create(name=n.strip())[0]
                       for n in item.get("meal_types", []) if n.strip()]
            al_objs = [Allergen.objects.get_or_create(name=n.strip())[0]
                       for n in item.get("allergens", [])
                       if n.strip().lower() not in ("none", "")]

            if ft_objs:
                food_obj.food_types.set(ft_objs)
            if mt_objs:
                food_obj.meal_types.set(mt_objs)
            if al_objs:
                food_obj.allergens.set(al_objs)

            food_objects.append(food_obj)

        return food_objects

    except Exception as exc:
        logger.warning(f"suggest_foods_gemini error: {exc}")
        return []


def analyze_meal_photo_gemini(image_bytes: bytes, mime_type: str = "image/jpeg", user_context: dict = None) -> dict:
    """
    Analyzes a meal or food photo using Gemini 2.5 Flash multimodal vision.
    - Handles full Indian thalis, platters, or individual items by detecting each distinct dish separately.
    - Extracts all columns corresponding to the FoodItem database table.
    - Persists unrecognized items directly into the FoodItem table (with M2M tags).
    - Returns structured data in both display review and auto-fill log_meal format.
    """
    if not image_bytes:
        raise ValueError("No image bytes provided for analysis.")

    prompt = """
You are an expert clinical dietitian and computer vision food analyst for the TrackIntake health platform.
Analyze the meal/food photo provided with extreme precision.

CRITICAL INSTRUCTIONS:
1. Platter / Thali Management:
   - If the image contains a full thali, combo meal, buffet plate, or multiple items (e.g. 2 Roti, Dal, Sabzi, Rice, Salad, Curd/Raita, Sweet), you MUST detect and separate EACH DISTINCT FOOD COMPONENT as its own individual item in the "items" array!
   - Indicate whether the meal is a composite thali/platter in "is_thali" (true/false).
2. For EACH detected item, provide detailed nutritional attributes corresponding exactly to clinical food catalog specifications:
   - food_name: Clean, standardized dish name (e.g. "Whole Wheat Roti", "Dal Tadka", "Paneer Butter Masala", "Jeera Rice", "Kachumber Salad").
   - quantity: Estimated count or portion amount visible on the plate (e.g., 2 for two rotis, 1 for one katori dal).
   - unit: Best fit standard unit from:
     ["Gram", "Kilogram", "Milliliter", "Small Bowl", "Bowl", "Big Bowl", "Small Plate", "Plate", "Big Plate", "Small Glass", "Glass", "Large Glass", "Small Cup", "Cup", "Small Piece", "Piece", "Large Piece", "Slice", "Tbsp", "Tsp", "Katori", "Vati", "Karchi", "Muthhi", "Handful", "Thali"]
   - portion_size: "Small", "Medium", or "Large".
   - gram_equivalent: Total estimated weight of this item in grams.
   - Core Macros: calories (kcal), protein (g), carbs (g), fats (g), sugar (g), fiber (g).
   - Fat Profile: saturated_fat_g (g), trans_fat_g (g).
   - Glycemic Data: estimated_gi (1-100), glycemic_load.
   - Minerals: sodium_mg, potassium_mg, iron_mg, calcium_mg, iodine_mcg, zinc_mg, magnesium_mg, selenium_mcg.
   - Vitamins & Lipids: cholesterol_mg, omega_3_g, vitamin_d_mcg, vitamin_b12_mcg.
   - Levels: fodmap_level ("Low"|"Medium"|"High"), spice_level ("Low"|"Medium"|"High"), purine_level ("Low"|"Medium"|"High").
   - Classifications:
     food_types: Array (e.g. ["Vegetarian", "Vegan", "Non-Vegetarian", or "Egg"]).
     meal_types: Array (e.g. ["Breakfast", "Lunch", "Dinner", "Snack"]).
     allergens: Array (e.g. ["Gluten", "Dairy", "Nuts", "Soy", or empty if none).
   - description: 1-sentence observation of this item.
   - confidence: Detection confidence between 0.0 and 1.0.
3. suggested_meal_type: Best guess for the meal slot ("Breakfast", "Lunch", "Dinner", or "Snack").
4. overall_description: 1-2 friendly sentences describing the whole meal/plate.

Return ONLY a valid JSON object matching this schema:
{
  "is_thali": <true|false>,
  "overall_description": "<string>",
  "suggested_meal_type": "<Breakfast|Lunch|Dinner|Snack>",
  "items": [
    {
      "food_name": "<string>",
      "quantity": <float>,
      "unit": "<string>",
      "portion_size": "<Small|Medium|Large>",
      "gram_equivalent": <float>,
      "calories": <float>,
      "protein": <float>,
      "carbs": <float>,
      "fats": <float>,
      "sugar": <float>,
      "fiber": <float>,
      "saturated_fat_g": <float>,
      "trans_fat_g": <float>,
      "estimated_gi": <float>,
      "glycemic_load": <float>,
      "sodium_mg": <float>,
      "potassium_mg": <float>,
      "iron_mg": <float>,
      "calcium_mg": <float>,
      "iodine_mcg": <float>,
      "zinc_mg": <float>,
      "magnesium_mg": <float>,
      "selenium_mcg": <float>,
      "cholesterol_mg": <float>,
      "omega_3_g": <float>,
      "vitamin_d_mcg": <float>,
      "vitamin_b12_mcg": <float>,
      "fodmap_level": "<Low|Medium|High>",
      "spice_level": "<Low|Medium|High>",
      "purine_level": "<Low|Medium|High>",
      "food_types": ["<string>"],
      "meal_types": ["<string>"],
      "allergens": ["<string>"],
      "confidence": <float>,
      "description": "<string>"
    }
  ]
}
"""

    try:
        image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg")
        response = generate_content_with_fallback(
            contents=[image_part, prompt],
            config=types.GenerateContentConfig(
                temperature=0.1,
                response_mime_type="application/json"
            )
        )

        raw_text = response.text.strip()
        if raw_text.startswith("```"):
            raw_text = raw_text.split("```")[1]
            if raw_text.startswith("json"):
                raw_text = raw_text[4:]
        data = json.loads(raw_text.strip())

        items = data.get("items", [])
        is_thali = bool(data.get("is_thali", False))
        suggested_meal_type = data.get("suggested_meal_type", "Lunch")
        enriched_items = []
        log_meal_format = []

        total_cals = 0.0
        total_protein = 0.0
        total_carbs = 0.0
        total_fats = 0.0
        total_fiber = 0.0

        today_str = timezone.now().strftime("%Y-%m-%d")
        now_iso = timezone.now().isoformat()

        def safe_float(val, fallback=0.0):
            if val is None:
                return fallback
            try:
                return float(val)
            except (ValueError, TypeError):
                return fallback

        for item in items:
            raw_name = (item.get("food_name") or "").strip()
            if not raw_name:
                continue

            clean_name = display_food_name(raw_name)
            key = normalize_food_name(clean_name)

            qty = safe_float(item.get("quantity"), 1.0)
            unit = item.get("unit") or "Piece"
            portion_size = item.get("portion_size") or "Medium"
            gram_eq = safe_float(item.get("gram_equivalent"), 100.0)

            cals = safe_float(item.get("calories"))
            prot = safe_float(item.get("protein"))
            carb = safe_float(item.get("carbs"))
            fat = safe_float(item.get("fats"))
            fib = safe_float(item.get("fiber"))
            sug = safe_float(item.get("sugar"))

            total_cals += cals
            total_protein += prot
            total_carbs += carb
            total_fats += fat
            total_fiber += fib

            # Check if this food item exists in the FoodItem database
            db_food = FoodItem.objects.filter(name__iexact=clean_name).first()
            if not db_food:
                db_food = FoodItem.objects.filter(name__iexact=key).first()

            if not db_food:
                # Save into FoodItem table with all columns
                try:
                    db_food = FoodItem.objects.create(
                        name=clean_name,
                        default_quantity=qty,
                        default_unit=unit,
                        gram_equivalent=gram_eq,
                        calories=cals,
                        protein=prot,
                        carbs=carb,
                        fats=fat,
                        sugar=sug,
                        fiber=fib,
                        saturated_fat_g=safe_float(item.get("saturated_fat_g")),
                        trans_fat_g=safe_float(item.get("trans_fat_g")),
                        estimated_gi=safe_float(item.get("estimated_gi")),
                        glycemic_load=safe_float(item.get("glycemic_load")),
                        sodium_mg=safe_float(item.get("sodium_mg")),
                        potassium_mg=safe_float(item.get("potassium_mg")),
                        iron_mg=safe_float(item.get("iron_mg")),
                        calcium_mg=safe_float(item.get("calcium_mg")),
                        iodine_mcg=safe_float(item.get("iodine_mcg")),
                        zinc_mg=safe_float(item.get("zinc_mg")),
                        magnesium_mg=safe_float(item.get("magnesium_mg")),
                        selenium_mcg=safe_float(item.get("selenium_mcg")),
                        cholesterol_mg=safe_float(item.get("cholesterol_mg")),
                        omega_3_g=safe_float(item.get("omega_3_g")),
                        vitamin_d_mcg=safe_float(item.get("vitamin_d_mcg")),
                        vitamin_b12_mcg=safe_float(item.get("vitamin_b12_mcg")),
                        fodmap_level=(item.get("fodmap_level") or "Low").title(),
                        spice_level=(item.get("spice_level") or "Low").title(),
                        purine_level=(item.get("purine_level") or "Low").title(),
                        is_verified=False,
                    )
                    # Many to Many relations
                    ft_objs = [FoodType.objects.get_or_create(name=n.strip())[0]
                               for n in item.get("food_types", []) if n.strip()]
                    mt_objs = [MealType.objects.get_or_create(name=n.strip())[0]
                               for n in item.get("meal_types", []) if n.strip()]
                    al_objs = [Allergen.objects.get_or_create(name=n.strip())[0]
                               for n in item.get("allergens", []) if n.strip().lower() not in ("none", "")]

                    if ft_objs:
                        db_food.food_types.set(ft_objs)
                    if mt_objs:
                        db_food.meal_types.set(mt_objs)
                    if al_objs:
                        db_food.allergens.set(al_objs)

                    logger.info("Inserted new FoodItem '%s' (id=%s) from photo capture.", db_food.name, db_food.id)
                except Exception as db_err:
                    logger.warning("Could not persist FoodItem '%s': %s", clean_name, db_err)

            enriched_items.append({
                "food_item_id": db_food.id if db_food else None,
                "food_name": db_food.name if db_food else clean_name,
                "quantity": qty,
                "unit": unit,
                "portion_size": portion_size,
                "gram_equivalent": round(gram_eq, 1),
                "calories": round(cals, 1),
                "protein": round(prot, 1),
                "carbs": round(carb, 1),
                "fats": round(fat, 1),
                "fiber": round(fib, 1),
                "sugar": round(sug, 1),
                "food_type": item.get("food_type") or "Vegetarian",
                "confidence": round(safe_float(item.get("confidence"), 0.9), 2),
                "description": item.get("description") or "",
                "is_thali_component": is_thali,
            })

            # Auto-fill ready format for logging meal
            log_meal_format.append({
                "food_name": db_food.name if db_food else clean_name,
                "quantity": qty,
                "unit": unit,
                "portion_size": portion_size,
                "meal_type": suggested_meal_type,
                "remarks": item.get("description") or f"Logged via photo: {clean_name}",
                "date": today_str,
                "consumed_at": now_iso,
                "calories": round(cals, 1),
                "protein": round(prot, 1),
                "carbs": round(carb, 1),
                "fats": round(fat, 1),
            })

        return {
            "success": True,
            "is_thali": is_thali,
            "overall_description": data.get("overall_description", "Meal analysis complete."),
            "suggested_meal_type": suggested_meal_type,
            "items": enriched_items,
            "log_meal_format": log_meal_format,
            "totals": {
                "calories": round(total_cals, 1),
                "protein": round(total_protein, 1),
                "carbs": round(total_carbs, 1),
                "fats": round(total_fats, 1),
                "fiber": round(total_fiber, 1),
            }
        }
    except Exception as e:
        logger.error(f"Error in analyze_meal_photo_gemini: {e}", exc_info=True)
        raise


def generate_ai_food_suggestions(
    user_profile,
    remaining_nutrients: dict,
    consumed_nutrients: dict = None,
    target_nutrients: dict = None,
    goal: str = None,
    meal_type: str = None,
    period: str = "daily",
    slot: str = None,
    lab_data: dict = None,
    conditions: dict = None,
    diet_plan_items: list = None,
    limit: int = 5,
) -> dict:
    """
    Primary AI clinical food suggestion engine.
    Uses Gemini to generate highly personalized daily/weekly food recommendations
    tailored to the user's complete health profile, chronic conditions, lab markers,
    diet preferences, allergies, country/cuisine, and macro targets.
    Persists/links suggestions to FoodItem so they are immediately loggable.
    """
    import json as _json
    from datetime import date
    from userFood.models import FoodItem, FoodType, MealType, Allergen

    # 1. Anthropometrics & Demographics
    age_str = "Not specified"
    dob = getattr(user_profile, "date_of_birth", None)
    if dob:
        try:
            today = date.today()
            age_val = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            age_str = f"{age_val} years old"
        except Exception:
            pass

    gender = getattr(user_profile, "gender", "other") or "other"
    height_cm = getattr(user_profile, "height_cm", None)
    weight_kg = getattr(user_profile, "weight_kg", None)
    bmi = getattr(user_profile, "bmi", None)
    user_goal = goal or getattr(user_profile, "goal", "Maintain Weight") or "Maintain Weight"
    activity_level = getattr(user_profile, "activity_level", "Sedentary") or "Sedentary"
    diet_type = getattr(user_profile, "diet_type", "other") or "other"
    allergies = getattr(user_profile, "allergies", "None") or "None"
    country = getattr(user_profile, "country", "India") or "India"
    state = getattr(user_profile, "state", "") or ""
    city = getattr(user_profile, "city", "") or ""

    # 2. Medical conditions (Profile + Lab confirmed)
    cond = conditions or {}
    is_diabetic = bool(cond.get("is_diabetic", getattr(user_profile, "is_diabetic", False)))
    is_hypertensive = bool(cond.get("is_hypertensive", getattr(user_profile, "is_hypertensive", False)))
    has_heart = bool(cond.get("has_heart", getattr(user_profile, "has_heart_condition", False)))
    has_thyroid = bool(cond.get("has_thyroid", getattr(user_profile, "has_thyroid_disorder", False)))
    has_arthritis = bool(cond.get("has_arthritis", getattr(user_profile, "has_arthritis", False)))
    has_gastric = bool(cond.get("has_gastric", getattr(user_profile, "has_gastric_issues", False)))
    other_chronic = getattr(user_profile, "other_chronic_condition", "") or ""

    is_pregnant = bool(getattr(user_profile, "is_pregnant", False))
    trimester = getattr(user_profile, "current_trimester", None)
    is_breastfeeding = bool(getattr(user_profile, "is_breastfeeding", False))

    # 3. Lab Biomarkers summary
    lab_summary = []
    if lab_data:
        if lab_data.get("hba1c"):
            lab_summary.append(f"HbA1c: {lab_data['hba1c']}%")
        if lab_data.get("fasting_blood_sugar"):
            lab_summary.append(f"Fasting Blood Sugar: {lab_data['fasting_blood_sugar']} mg/dL")
        if lab_data.get("blood_pressure_systolic"):
            lab_summary.append(f"BP Systolic: {lab_data['blood_pressure_systolic']} mmHg")
        if lab_data.get("ldl_cholesterol"):
            lab_summary.append(f"LDL Cholesterol: {lab_data['ldl_cholesterol']} mg/dL")
        if lab_data.get("triglycerides"):
            lab_summary.append(f"Triglycerides: {lab_data['triglycerides']} mg/dL")
        if lab_data.get("uric_acid"):
            lab_summary.append(f"Uric Acid: {lab_data['uric_acid']} mg/dL")
        if lab_data.get("vitamin_d3"):
            lab_summary.append(f"Vitamin D3: {lab_data['vitamin_d3']} ng/mL")
        if lab_data.get("vitamin_b12"):
            lab_summary.append(f"Vitamin B12: {lab_data['vitamin_b12']} pg/mL")
        if lab_data.get("tsh"):
            lab_summary.append(f"TSH: {lab_data['tsh']} µIU/mL")
    labs_str = ", ".join(lab_summary) if lab_summary else "No recent lab anomalies logged."

    # 4. Slot & Time Hint
    time_slot = slot or "daily"
    target_meal = meal_type or ("Breakfast" if slot == "morning" else "Lunch" if slot == "afternoon" else "Dinner")

    # 5. Diet plan reminder items
    plan_hint = ""
    if diet_plan_items:
        plan_hint = f"\n- Assigned Nutritionist Plan context: User has plan items: {', '.join(diet_plan_items[:4])}"

    target_count = 7 if period == "weekly" else limit

    prompt = f"""
You are an expert Clinical Dietitian & AI Nutritionist.
Analyze the following patient profile and generate {target_count} highly accurate, clinically validated food recommendations for period='{period}'.

PATIENT HEALTH PROFILE:
- Demographics: Age: {age_str}, Gender: {gender}, Country: {country}, State: {state or 'N/A'}, City: {city or 'N/A'}
- Anthropometrics: Height: {height_cm or 'N/A'} cm, Weight: {weight_kg or 'N/A'} kg, BMI: {bmi or 'N/A'}
- Goal: {user_goal}, Activity Level: {activity_level}
- Dietary Preference: {diet_type}
- Allergies / Intolerances: {allergies} (STRICTLY AVOID)
- Medical Conditions:
  * Diabetic / Glucose Intolerance: {is_diabetic}
  * Hypertensive / High BP: {is_hypertensive}
  * Cardiovascular / Heart Health: {has_heart}
  * Thyroid Disorder: {has_thyroid}
  * Arthritis / High Uric Acid: {has_arthritis}
  * Gastric / Acid Reflux / IBS: {has_gastric}
  * Other Chronic Condition: {other_chronic or 'None'}
  * Pregnancy Status: Currently Pregnant: {is_pregnant} (Trimester: {trimester or 'N/A'}), Breastfeeding: {is_breastfeeding}
- Clinical Lab Markers: {labs_str}
- Period: {period}
- Time Slot: {time_slot} (Target Meal Category: {target_meal})
- Nutritional Context:
  * Remaining Calories: {remaining_nutrients.get('calories', 400):.0f} kcal
  * Remaining Protein: {remaining_nutrients.get('protein_g', 25):.0f}g
  * Remaining Carbs: {remaining_nutrients.get('carbs_g', 50):.0f}g
  * Remaining Fats: {remaining_nutrients.get('fat_g', 15):.0f}g
  * Targets: {target_nutrients or {}}{plan_hint}

CLINICAL RULES:
1. Strict Diet Adherence: If vegetarian/vegan, do NOT suggest meat, poultry, fish, or eggs (if vegan, no dairy/eggs).
2. Strict Allergy Safety: NEVER include any allergen listed ({allergies}).
3. Cultural Familiarity: Suggest authentic, widely accessible whole foods commonly eaten in {country} ({state or 'any state'}, {city or 'any city'}).
4. Condition & Goal Protocols:
   - Goal `{user_goal}`: strictly calibrate recommendations for this goal (e.g., if Control Blood Sugar / Low Sugar -> low-GI, zero refined sugar; if Control Blood Pressure / Low BP -> DASH low-sodium, potassium/magnesium-rich; if PCOS / Thyroid -> anti-inflammatory, hormone-supporting whole foods).
   - Custom / Other Chronic Condition (`{other_chronic or 'None'}`): if specified, explicitly account for this condition when selecting foods and explaining overall_advice.
   - If diabetic: Glycemic Index < 55, low glycemic load, high soluble fiber, minimal refined sugars.
   - If hypertensive: Low sodium (< 450mg), potassium/magnesium rich (e.g. leafy greens, seeds, legumes).
   - If heart condition / high LDL: Low saturated fat (< 3g), zero trans fat, high in omega-3 and soluble fiber.
   - If gastric / IBS: Mild spice, low-FODMAP gentle cooking, avoid high-acidity/deep-fried triggers.
   - If arthritis / gout: Low purine, anti-inflammatory compounds (turmeric, antioxidants).
   - If pregnant / lactating: High iron, folate, calcium, adequate hydration, safe pasteurized whole foods.
5. Macro Calibration:
   - For 'daily': suggest {target_count} tailored choices for {target_meal} or appropriate slot that comfortably fit within remaining macros.
   - For 'weekly': suggest 7 distinct meals (one for each day: Monday through Sunday) forming a varied, nutritionally complete rotation.
6. Provide specific, realistic portion sizes (e.g. '1 bowl (180g)', '2 rotis (70g) with 1 cup dal (150g)').

RETURN FORMAT:
Return ONLY a valid JSON object matching this exact structure:
{{
  "overall_advice": "<2-3 sentence personalized clinical advice addressing their specific conditions, today's targets, and meal timing>",
  "slot": "{time_slot}",
  "period": "{period}",
  "suggestions": [
    {{
      "food_name": "<exact whole food name>",
      "day": "<e.g. Monday or Day 1 for weekly, or null for daily>",
      "meal_type": "<Breakfast|Lunch|Dinner|Snack>",
      "portion_size": "<e.g. 1 bowl (200g)>",
      "default_quantity": 1.0,
      "default_unit": "<bowl|cup|plate|piece|serving>",
      "gram_equivalent": 200.0,
      "calories": 280.0,
      "protein": 14.0,
      "carbs": 36.0,
      "fats": 7.0,
      "fiber": 6.5,
      "sugar": 3.0,
      "estimated_gi": 45.0,
      "glycemic_load": 12.0,
      "score": 95,
      "reasons": [
        "<clinical reason 1 referencing their specific biomarker/condition/goal>",
        "<clinical reason 2 on macro/micronutrient benefit>"
      ],
      "warnings": [
        "<practical preparation tip or warning>"
      ],
      "suitability_tags": ["<Diabetic-Friendly|Heart-Healthy|High-Protein|Low-GI|High-Fiber>"],
      "food_type": "<Vegetarian|Non-Vegetarian|Vegan|Eggetarian>"
    }}
  ]
}}
"""

    try:
        response = generate_content_with_fallback(
            contents=prompt,
            config={
                "temperature": 0.25,
                "response_mime_type": "application/json",
            },
        )
        raw = response.text.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]

        data = _json.loads(raw)
        raw_items = data.get("suggestions", [])
        overall_advice = data.get("overall_advice", "")

        enriched_suggestions = []
        for item in raw_items:
            name = (item.get("food_name") or item.get("name") or "").strip()
            if not name:
                continue

            defaults = {
                "default_quantity": get_nullable_float(item, "default_quantity") or 1.0,
                "default_unit": item.get("default_unit") or "serving",
                "gram_equivalent": get_nullable_float(item, "gram_equivalent") or 150.0,
                "calories": get_nullable_float(item, "calories") or 0.0,
                "protein": get_nullable_float(item, "protein") or 0.0,
                "carbs": get_nullable_float(item, "carbs") or 0.0,
                "fats": get_nullable_float(item, "fats") or 0.0,
                "fiber": get_nullable_float(item, "fiber") or 0.0,
                "sugar": get_nullable_float(item, "sugar") or 0.0,
                "estimated_gi": get_nullable_float(item, "estimated_gi"),
                "glycemic_load": get_nullable_float(item, "glycemic_load"),
                "is_verified": False,
            }

            try:
                food_obj, _ = FoodItem.objects.update_or_create(
                    name__iexact=name,
                    defaults={"name": name, **defaults},
                )
                if _link_food_attributes:
                    try:
                        _link_food_attributes(food_obj)
                    except Exception:
                        pass

                ft_name = item.get("food_type") or ("Vegetarian" if diet_type.lower() in ("vegetarian", "vegan") else "Non-Vegetarian")
                ft_obj, _ = FoodType.objects.get_or_create(name=ft_name)
                food_obj.food_types.add(ft_obj)

                mt_name = item.get("meal_type") or target_meal
                mt_obj, _ = MealType.objects.get_or_create(name=mt_name)
                food_obj.meal_types.add(mt_obj)

                food_id = food_obj.id
            except Exception as db_err:
                logger.warning(f"Could not persist FoodItem '{name}': {db_err}")
                food_id = None

            enriched_suggestions.append({
                "food_id": food_id,
                "food_name": name,
                "day": item.get("day"),
                "meal_type": item.get("meal_type") or target_meal,
                "portion_size": item.get("portion_size") or f"{defaults['default_quantity']} {defaults['default_unit']}",
                "calories": defaults["calories"],
                "protein": defaults["protein"],
                "carbs": defaults["carbs"],
                "fats": defaults["fats"],
                "fiber": defaults["fiber"],
                "sugar": defaults["sugar"],
                "estimated_gi": defaults["estimated_gi"],
                "glycemic_load": defaults["glycemic_load"],
                "score": int(item.get("score") or 90),
                "reasons": item.get("reasons") or ["Clinically formulated to meet your remaining nutritional targets."],
                "warnings": item.get("warnings") or [],
                "suitability_tags": item.get("suitability_tags") or [],
                "source": "ai_clinical",
                "fills_gap": {
                    "calories": f"{defaults['calories']:.0f} kcal",
                    "protein": f"{defaults['protein']:.1f}g",
                },
            })

        return {
            "overall_advice": overall_advice,
            "slot": time_slot,
            "period": period,
            "suggestions": enriched_suggestions,
        }
    except Exception as exc:
        logger.error(f"generate_ai_food_suggestions failed: {exc}", exc_info=True)
        return None



