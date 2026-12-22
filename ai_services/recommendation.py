from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

from django.db.models import Sum
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from api.models import Category, OrderItem, UserPreference
from .gemini_client import generate_gemini_text


def _dish_corpus_text(dish: Category) -> str:
    diet_tag = "vegetarian veg" if dish.is_veg else "non-vegetarian nonveg"
    return " ".join(
        filter(
            None,
            [
                dish.name,
                dish.food_category,
                diet_tag,
                dish.ingredients,
                dish.description,
            ],
        )
    ).strip()


def _compute_similarity_matrix(dishes: list[Category]):
    if len(dishes) < 2:
        return None
    corpus = [_dish_corpus_text(d) for d in dishes]
    if not any(corpus):
        return None
    try:
        vectorizer = TfidfVectorizer(stop_words="english")
        tfidf_matrix = vectorizer.fit_transform(corpus)
        return cosine_similarity(tfidf_matrix)
    except ValueError:
        return None


def _to_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _build_reason(
    dish: Category,
    matched_order_dish_name: str | None,
    cat_matched: bool,
    pref_cat_matched: bool,
    co_count: int,
    order_count: int,
    dietary_applied: str,
    budget_applied: float | None,
) -> str:
    reasons: list[str] = []
    if co_count > 0 and matched_order_dish_name:
        reasons.append(f"Often ordered with {matched_order_dish_name}")
    elif matched_order_dish_name and dish.name != matched_order_dish_name:
        reasons.append(f"Similar to {matched_order_dish_name} from your orders")
    elif cat_matched:
        reasons.append(f"Matches your {dish.food_category} order history")

    if pref_cat_matched and not cat_matched:
        reasons.append(f"Matches your favorite {dish.food_category} category")

    if dietary_applied == "veg" and dish.is_veg:
        reasons.append("Vegetarian pick")
    elif dietary_applied == "non_veg" and not dish.is_veg:
        reasons.append("Non-veg pick")

    if budget_applied is not None and _to_float(dish.price) <= budget_applied:
        reasons.append(f"Within ₹{int(budget_applied)} budget")

    if not reasons and order_count > 0:
        reasons.append(f"Ordered {order_count} time{'s' if order_count != 1 else ''} by customers")

    if not reasons:
        reasons.append(f"Available in {dish.food_category or 'our menu'}")

    return " • ".join(reasons[:2])


def get_personalized_recommendations(
    user=None,
    dietary: str | None = None,
    max_budget: float | None = None,
    food_category: str | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    """
    Computes hybrid personalized recommendations using real database records:
    - Customer's past Order & OrderItem history
    - Customer's saved UserPreference (dietary, favorite categories, spice level, max budget)
    - TF-IDF cosine similarity over dish names, categories, ingredients, and descriptions
    - Real order co-occurrence and catalog popularity
    """
    all_dishes = list(Category.objects.filter(is_available=True).order_by("id"))
    if not all_dishes:
        return {
            "personalized": False,
            "based_on_orders_count": 0,
            "preferences_applied": {
                "dietary_preference": dietary or "all",
                "favorite_categories": [],
                "spice_level": "medium",
                "max_budget": max_budget,
            },
            "ai_summary": "No menu dishes are available yet.",
            "recommendations": [],
            "popular_dishes": [],
        }

    # Real popularity counts across all orders
    pop_rows = (
        OrderItem.objects.values("category_id")
        .annotate(total_qty=Sum("quantity"))
    )
    popularity_map: dict[int, int] = {
        row["category_id"]: int(row["total_qty"] or 0) for row in pop_rows
    }
    max_popularity = max(popularity_map.values(), default=0)

    # Load user preferences and real order history if authenticated
    pref_obj = None
    user_order_items: list[OrderItem] = []
    if user is not None and getattr(user, "is_authenticated", False):
        pref_obj = UserPreference.objects.filter(user=user).first()
        user_order_items = list(
            OrderItem.objects.filter(order__user=user)
            .select_related("category", "order")
            .order_by("-ordered_date")
        )

    effective_dietary = (dietary or (pref_obj.dietary_preference if pref_obj else "all") or "all").lower()
    effective_budget = (
        _to_float(max_budget, default=-1.0)
        if max_budget is not None
        else (_to_float(pref_obj.max_budget, default=-1.0) if pref_obj and pref_obj.max_budget is not None else None)
    )
    if effective_budget is not None and effective_budget < 0:
        effective_budget = None

    fav_categories = [
        str(c).strip().lower()
        for c in (pref_obj.favorite_categories if pref_obj and isinstance(pref_obj.favorite_categories, list) else [])
        if str(c).strip()
    ]
    spice_level = (pref_obj.spice_level if pref_obj else "medium").lower()

    # Build user profile from real past orders
    user_dish_counts: Counter[int] = Counter()
    user_cat_counts: Counter[str] = Counter()
    user_prices: list[float] = []
    distinct_order_ids: set[int] = set()

    for oi in user_order_items:
        user_dish_counts[oi.category_id] += oi.quantity
        if oi.category.food_category:
            user_cat_counts[oi.category.food_category.strip().lower()] += oi.quantity
        user_prices.append(_to_float(oi.category.price))
        distinct_order_ids.add(oi.order_id)

    avg_user_price = sum(user_prices) / len(user_prices) if user_prices else None

    # Real co-occurrence from orders that include any dish the user has ordered
    co_occurrence: Counter[int] = Counter()
    if user_dish_counts:
        matching_order_ids = (
            OrderItem.objects.filter(category_id__in=list(user_dish_counts.keys()))
            .values_list("order_id", flat=True)
            .distinct()
        )
        co_items = OrderItem.objects.filter(order_id__in=matching_order_ids).values("category_id", "quantity")
        for row in co_items:
            cid = row["category_id"]
            if cid not in user_dish_counts:
                co_occurrence[cid] += int(row["quantity"] or 1)
    max_co = max(co_occurrence.values(), default=0)

    # Precompute TF-IDF similarity over all available dishes
    sim_matrix = _compute_similarity_matrix(all_dishes)
    dish_index_map = {d.id: idx for idx, d in enumerate(all_dishes)}

    # Filter candidate dishes according to real dietary / budget / category constraints
    candidates: list[Category] = []
    for dish in all_dishes:
        if effective_dietary == "veg" and not dish.is_veg:
            continue
        if effective_dietary == "non_veg" and dish.is_veg:
            continue
        if effective_budget is not None and _to_float(dish.price) > effective_budget:
            continue
        if food_category and (dish.food_category or "").strip().lower() != food_category.strip().lower():
            continue
        candidates.append(dish)

    scored_results: list[dict[str, Any]] = []
    for dish in candidates:
        score = 0.0
        dish_cat_norm = (dish.food_category or "").strip().lower()
        dish_price = _to_float(dish.price)
        order_count = popularity_map.get(dish.id, 0)

        # 1. Category affinity from real user order history (0..25)
        cat_matched = False
        if user_cat_counts and dish_cat_norm in user_cat_counts:
            max_cat_cnt = max(user_cat_counts.values())
            score += 25.0 * (user_cat_counts[dish_cat_norm] / max_cat_cnt)
            cat_matched = True

        # 2. Content similarity (TF-IDF) to user's ordered dishes (0..25)
        best_sim = 0.0
        matched_order_dish_name = None
        if sim_matrix is not None and user_dish_counts:
            c_idx = dish_index_map[dish.id]
            for ordered_dish_id in user_dish_counts:
                if ordered_dish_id in dish_index_map:
                    o_idx = dish_index_map[ordered_dish_id]
                    sim_val = float(sim_matrix[c_idx][o_idx])
                    if ordered_dish_id != dish.id and sim_val > best_sim:
                        best_sim = sim_val
                        matched_order_dish_name = all_dishes[o_idx].name
            score += 25.0 * best_sim

        # 3. Collaborative co-occurrence ("customers also ordered") (0..20)
        co_count = co_occurrence.get(dish.id, 0)
        if max_co > 0 and co_count > 0:
            score += 20.0 * (co_count / max_co)

        # 4. Explicit UserPreference match (0..20)
        pref_cat_matched = False
        if fav_categories and dish_cat_norm in fav_categories:
            score += 12.0
            pref_cat_matched = True
        if effective_budget is not None and effective_budget > 0 and dish_price <= effective_budget:
            score += 5.0
        elif avg_user_price and avg_user_price > 0:
            price_diff_ratio = min(abs(dish_price - avg_user_price) / max(avg_user_price, 1.0), 1.0)
            score += 5.0 * (1.0 - price_diff_ratio)

        corpus_lower = _dish_corpus_text(dish).lower()
        if spice_level == "spicy" and any(k in corpus_lower for k in ("spicy", "chilli", "pepper", "masala", "biryani")):
            score += 3.0
        elif spice_level == "mild" and not any(k in corpus_lower for k in ("extra spicy", "chilli", "fiery")):
            score += 3.0

        # 5. Real catalog popularity (0..15)
        if max_popularity > 0 and order_count > 0:
            score += 15.0 * (order_count / max_popularity)

        # 6. Familiarity boost for dishes the user previously ordered (0..8)
        if dish.id in user_dish_counts:
            score += min(user_dish_counts[dish.id] * 3.0, 8.0)

        reason = _build_reason(
            dish=dish,
            matched_order_dish_name=matched_order_dish_name,
            cat_matched=cat_matched,
            pref_cat_matched=pref_cat_matched,
            co_count=co_count,
            order_count=order_count,
            dietary_applied=effective_dietary,
            budget_applied=effective_budget,
        )

        scored_results.append(
            {
                "dish_obj": dish,
                "score": round(score, 2),
                "reason": reason,
                "order_count": order_count,
            }
        )

    scored_results.sort(key=lambda x: (-x["score"], -x["order_count"], x["dish_obj"].id))
    top_recommendations = scored_results[: max(1, min(limit, 20))]

    # Real popular dishes (strictly dishes with real order_count > 0)
    popular_dishes = [
        {"dish_obj": d, "order_count": popularity_map.get(d.id, 0)}
        for d in all_dishes
        if popularity_map.get(d.id, 0) > 0
    ]
    popular_dishes.sort(key=lambda x: (-x["order_count"], x["dish_obj"].id))
    popular_dishes = popular_dishes[:6]

    personalized = bool(user_order_items or (pref_obj is not None))
    ai_summary = _build_summary_text(
        user=user,
        personalized=personalized,
        orders_count=len(distinct_order_ids),
        top_recommendations=top_recommendations,
        dietary=effective_dietary,
        budget=effective_budget,
    )

    return {
        "personalized": personalized,
        "based_on_orders_count": len(distinct_order_ids),
        "preferences_applied": {
            "dietary_preference": effective_dietary,
            "favorite_categories": pref_obj.favorite_categories if pref_obj else [],
            "spice_level": spice_level,
            "max_budget": effective_budget,
        },
        "ai_summary": ai_summary,
        "recommendations": top_recommendations,
        "popular_dishes": popular_dishes,
    }


def _build_summary_text(
    user,
    personalized: bool,
    orders_count: int,
    top_recommendations: list[dict[str, Any]],
    dietary: str,
    budget: float | None,
) -> str:
    if not top_recommendations:
        return "No dishes match your current dietary or budget filters. Try broadening your preferences."

    top_names = [item["dish_obj"].name for item in top_recommendations[:3]]
    prompt = (
        f"Customer name: {getattr(user, 'full_name', 'Guest') if getattr(user, 'is_authenticated', False) else 'Guest'}. "
        f"Past orders count: {orders_count}. Dietary filter: {dietary}. "
        f"Max budget: {budget if budget is not None else 'No limit'}. "
        f"Top recommended dishes: {', '.join(top_names)}. "
        "Write one friendly, concise sentence (under 25 words) explaining why these dishes are recommended."
    )
    gemini_text = generate_gemini_text(
        prompt=prompt,
        system_instruction="You are the BookMyOrder food recommendation assistant. Only mention the provided dishes.",
    )
    if gemini_text:
        return gemini_text

    if orders_count > 0:
        return (
            f"Personalized from your {orders_count} past order{'s' if orders_count != 1 else ''}: "
            f"featuring {', '.join(top_names)}."
        )
    if dietary != "all" or budget is not None:
        return f"Tailored to your taste filters: {', '.join(top_names)}."
    return f"Top picks from our menu: {', '.join(top_names)}."


def get_similar_dishes(dish_id: int, limit: int = 4) -> dict[str, Any] | None:
    """
    Finds dishes similar to `dish_id` using TF-IDF cosine similarity over
    dish attributes/ingredients, category/dietary match, price proximity,
    and real order co-occurrence.
    """
    target = Category.objects.filter(id=dish_id).first()
    if target is None:
        return None

    all_dishes = list(Category.objects.filter(is_available=True).order_by("id"))
    if target not in all_dishes:
        all_dishes.append(target)

    sim_matrix = _compute_similarity_matrix(all_dishes)
    dish_index_map = {d.id: idx for idx, d in enumerate(all_dishes)}
    target_idx = dish_index_map[target.id]
    max_price = max((_to_float(d.price) for d in all_dishes), default=1.0) or 1.0

    # Real order co-occurrence with target dish
    order_ids = OrderItem.objects.filter(category=target).values_list("order_id", flat=True)
    co_counts: Counter[int] = Counter()
    for row in OrderItem.objects.filter(order_id__in=order_ids).exclude(category=target).values("category_id", "quantity"):
        co_counts[row["category_id"]] += int(row["quantity"] or 1)
    max_co = max(co_counts.values(), default=0)

    target_price = _to_float(target.price)
    target_cat = (target.food_category or "").strip().lower()

    similar: list[dict[str, Any]] = []
    for candidate in all_dishes:
        if candidate.id == target.id:
            continue

        c_idx = dish_index_map[candidate.id]
        text_sim = float(sim_matrix[target_idx][c_idx]) if sim_matrix is not None else 0.0
        same_cat = 1.0 if (candidate.food_category or "").strip().lower() == target_cat and target_cat else 0.0
        same_diet = 1.0 if candidate.is_veg == target.is_veg else 0.0
        price_prox = max(0.0, 1.0 - abs(_to_float(candidate.price) - target_price) / max_price)
        co_score = (co_counts[candidate.id] / max_co) if max_co > 0 else 0.0

        combined = (
            0.45 * text_sim
            + 0.25 * same_cat
            + 0.15 * same_diet
            + 0.10 * price_prox
            + 0.05 * co_score
        )

        reasons: list[str] = []
        if same_cat:
            reasons.append(f"Same {candidate.food_category} category")
        if same_diet:
            reasons.append("Vegetarian match" if candidate.is_veg else "Non-veg match")
        if co_counts[candidate.id] > 0:
            reasons.append("Frequently ordered together")
        if not reasons:
            reasons.append("Similar flavor & price range")

        similar.append(
            {
                "dish_obj": candidate,
                "similarity_score": round(combined, 3),
                "reason": " • ".join(reasons[:2]),
            }
        )

    similar.sort(key=lambda x: (-x["similarity_score"], x["dish_obj"].id))
    return {
        "dish": target,
        "similar_dishes": similar[: max(1, min(limit, 10))],
    }
