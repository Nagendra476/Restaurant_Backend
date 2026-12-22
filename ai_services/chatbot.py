import re
from typing import Any

from django.db.models import Sum
from django.utils import timezone

from api.models import Category, Order, OrderItem, RestaurantInfo
from .gemini_client import generate_gemini_text

DEFAULT_SUGGESTIONS = [
    "What food items are available?",
    "Which dishes are vegetarian?",
    "What are today's popular dishes?",
    "Dishes under ₹200",
    "What is my order status?",
    "What are the restaurant timings?",
]


def _get_restaurant_info() -> dict[str, str]:
    info = RestaurantInfo.objects.first()
    if info:
        return {
            "name": info.name,
            "opening_time": info.opening_time,
            "closing_time": info.closing_time,
            "active_offers": info.active_offers,
            "contact_phone": info.contact_phone,
        }
    return {
        "name": "BookMyOrder",
        "opening_time": "10:00 AM",
        "closing_time": "11:00 PM",
        "active_offers": "No active offers configured yet.",
        "contact_phone": "",
    }


def _get_popular_dishes(limit: int = 5) -> tuple[list[dict[str, Any]], bool]:
    today = timezone.now().date()
    today_rows = list(
        OrderItem.objects.filter(ordered_date__date=today)
        .values("category_id")
        .annotate(qty=Sum("quantity"))
        .order_by("-qty")[:limit]
    )
    is_today = bool(today_rows)
    rows = today_rows or list(
        OrderItem.objects.values("category_id")
        .annotate(qty=Sum("quantity"))
        .order_by("-qty")[:limit]
    )
    if not rows:
        return [], is_today

    cat_map = {
        c.id: c for c in Category.objects.filter(id__in=[r["category_id"] for r in rows], is_available=True)
    }
    popular = []
    for row in rows:
        dish = cat_map.get(row["category_id"])
        if dish:
            popular.append({"dish": dish, "quantity": int(row["qty"] or 0)})
    return popular, is_today


def _get_user_orders(user) -> list[Order] | None:
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return list(
        Order.objects.filter(user=user)
        .prefetch_related("items__category")
        .order_by("-added_on")[:5]
    )


def _find_dishes_in_text(text: str, dishes: list[Category]) -> list[Category]:
    q = text.lower()
    exact_or_substr = [d for d in dishes if d.name.lower() in q]
    if exact_or_substr:
        return exact_or_substr

    words = {w for w in re.findall(r"[a-z0-9]+", q) if len(w) > 2}
    stop = {"what", "are", "the", "ingredients", "used", "dish", "food", "with", "tell", "about", "for", "does", "have", "contain"}
    meaningful = words - stop
    if not meaningful:
        return []

    scored = []
    for dish in dishes:
        dish_tokens = set(re.findall(r"[a-z0-9]+", dish.name.lower()))
        overlap = len(meaningful & dish_tokens)
        if overlap > 0:
            scored.append((overlap, dish))
    scored.sort(key=lambda x: -x[0])
    return [d for _, d in scored]


def _extract_budget(text: str) -> float | None:
    patterns = [
        r"(?:under|below|less than|within|max|budget|upto|up to)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)",
        r"(?:₹|rs\.?|inr)\s*(\d+(?:\.\d+)?)\s*(?:or less|and below|max)?",
    ]
    lower = text.lower()
    for pat in patterns:
        match = re.search(pat, lower)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                return None
    return None


def _format_order_line(order: Order) -> str:
    items_desc = ", ".join(
        f"{oi.category.name} x{oi.quantity}" for oi in order.items.all()
    ) or "No items recorded"
    placed_at = timezone.localtime(order.added_on).strftime("%d %b %Y, %I:%M %p")
    return (
        f"Order #{order.id} — Status: {order.status} | Total: ₹{order.total} | "
        f"Items: {items_desc} | Placed: {placed_at}"
    )


def _deterministic_reply(
    message: str,
    user,
    dishes: list[Category],
    popular: list[dict[str, Any]],
    is_today_popular: bool,
    info: dict[str, str],
    user_orders: list[Order] | None,
) -> tuple[str, list[Category]]:
    q = message.lower().strip()

    # 1. Personal order status queries (strictly scoped to authenticated user)
    if any(k in q for k in ("order status", "my order", "track", "where is my", "orders", "delivery status", "status of order")):
        if user_orders is None:
            return (
                "Please log in to check your personal order status. For your privacy, order details are only shown to the signed-in account holder.",
                [],
            )
        if not user_orders:
            return (
                "You haven't placed any orders yet. Explore our menu to place your first order!",
                dishes[:3],
            )

        id_match = re.search(r"#?(\d+)", q)
        if id_match:
            requested_id = int(id_match.group(1))
            matched_order = Order.objects.filter(id=requested_id, user=user).prefetch_related("items__category").first()
            if not matched_order:
                return (
                    f"I couldn't find Order #{requested_id} under your account.",
                    [],
                )
            return _format_order_line(matched_order), []

        latest = user_orders[0]
        reply_lines = [f"Your latest order:\n• {_format_order_line(latest)}"]
        if len(user_orders) > 1:
            reply_lines.append("Recent orders:")
            for o in user_orders[1:3]:
                reply_lines.append(f"• {_format_order_line(o)}")
        return "\n".join(reply_lines), []

    # 2. Ingredients query
    if any(k in q for k in ("ingredient", "made of", "contains", "recipe", "what is in", "what's in")):
        matched = _find_dishes_in_text(q, dishes)
        if matched:
            lines = []
            for d in matched[:3]:
                ing_text = d.ingredients.strip() if d.ingredients else "Ingredients details are not listed yet for this dish."
                lines.append(f"{d.name} (₹{d.price}): {ing_text}")
            return "\n".join(lines), matched[:3]
        dishes_with_ing = [d for d in dishes if d.ingredients]
        if dishes_with_ing:
            names = ", ".join(d.name for d in dishes_with_ing[:5])
            return f"Which dish would you like the ingredients for? I have details for: {names}.", dishes_with_ing[:3]
        return "Please specify the dish name, and I'll check its ingredients from our menu.", []

    # 3. Restaurant timings / offers / contact
    if any(k in q for k in ("timing", "timings", "hours", "open", "close", "when", "offer", "discount", "promo", "deal", "contact")):
        lines = [
            f"{info['name']} is open daily from {info['opening_time']} to {info['closing_time']}.",
        ]
        if info.get("active_offers"):
            lines.append(f"Current offers: {info['active_offers']}")
        if info.get("contact_phone"):
            lines.append(f"Contact: {info['contact_phone']}")
        return "\n".join(lines), []

    # 4. Popular dishes
    if any(k in q for k in ("popular", "trending", "best seller", "bestseller", "most ordered", "famous", "top dish")):
        if not popular:
            if not dishes:
                return "No dishes or orders are recorded yet.", []
            return (
                "No orders have been placed yet, so popularity rankings aren't available yet. Here are dishes currently on our menu:",
                dishes[:4],
            )
        heading = "Today's popular dishes:" if is_today_popular else "Most popular dishes based on customer orders:"
        lines = [heading]
        matched = []
        for entry in popular:
            d = entry["dish"]
            matched.append(d)
            lines.append(f"• {d.name} — ₹{d.price} ({entry['quantity']} ordered)")
        return "\n".join(lines), matched[:4]

    # 5. Vegetarian / Non-veg queries
    is_asking_non_veg = any(k in q for k in ("non-veg", "non veg", "nonveg", "chicken", "mutton", "fish", "egg"))
    is_asking_veg = any(k in q for k in ("veg", "vegetarian", "plant")) and not is_asking_non_veg
    budget = _extract_budget(q)

    if is_asking_veg:
        veg_dishes = [d for d in dishes if d.is_veg]
        if budget is not None:
            veg_dishes = [d for d in veg_dishes if float(d.price) <= budget]
        if not veg_dishes:
            return "There are currently no vegetarian dishes matching that criteria on our menu.", []
        lines = ["Vegetarian dishes available:"]
        for d in veg_dishes:
            lines.append(f"• {d.name} — ₹{d.price} ({d.food_category})")
        return "\n".join(lines), veg_dishes[:4]

    # 6. Budget / under ₹X queries
    if budget is not None:
        affordable = [d for d in dishes if float(d.price) <= budget]
        if not affordable:
            return f"No dishes are currently priced at or below ₹{int(budget)}.", []
        lines = [f"Dishes available under ₹{int(budget)}:"]
        for d in affordable:
            diet = "Veg" if d.is_veg else "Non-Veg"
            lines.append(f"• {d.name} — ₹{d.price} ({diet})")
        return "\n".join(lines), affordable[:4]

    # 7. Specific dish lookup (price/description)
    matched_dishes = _find_dishes_in_text(q, dishes)
    if matched_dishes:
        lines = []
        for d in matched_dishes[:4]:
            diet = "Veg" if d.is_veg else "Non-Veg"
            desc = f" — {d.description}" if d.description else ""
            lines.append(f"• {d.name} ({diet}, {d.food_category}) — ₹{d.price}{desc}")
        return "\n".join(lines), matched_dishes[:4]

    # 8. General menu / food items available
    if not dishes:
        return "Our menu is currently empty. Please check back soon!", []

    lines = [f"Here are the dishes currently available at {info['name']}:"]
    for d in dishes[:8]:
        diet = "Veg" if d.is_veg else "Non-Veg"
        lines.append(f"• {d.name} — ₹{d.price} ({diet}, {d.food_category})")
    if len(dishes) > 8:
        lines.append(f"...and {len(dishes) - 8} more dishes on the menu.")
    return "\n".join(lines), dishes[:4]


def _build_gemini_prompt(
    message: str,
    history: list[dict[str, str]],
    user,
    dishes: list[Category],
    popular: list[dict[str, Any]],
    is_today_popular: bool,
    info: dict[str, str],
    user_orders: list[Order] | None,
) -> str:
    menu_lines = [
        f"- {d.name} | ₹{d.price} | {'Veg' if d.is_veg else 'Non-Veg'} | Category: {d.food_category} | "
        f"Ingredients: {d.ingredients or 'N/A'} | Prep: {d.prep_time_mins} mins"
        for d in dishes
    ]

    if popular:
        pop_label = "Today's popular dishes" if is_today_popular else "Overall popular dishes"
        pop_lines = [f"- {p['dish'].name}: {p['quantity']} ordered" for p in popular]
        pop_section = f"{pop_label}:\n" + "\n".join(pop_lines)
    else:
        pop_section = "Popular dishes: No orders have been placed in the database yet."

    if user_orders is None:
        order_section = (
            "Authenticated user: No (Guest). If asked about personal order status, "
            "politely tell them to log in first."
        )
    elif not user_orders:
        order_section = f"Authenticated customer: {user.full_name}. Past orders: None placed yet."
    else:
        order_section = (
            f"Authenticated customer: {user.full_name}. Their own recent orders ONLY:\n"
            + "\n".join(f"- {_format_order_line(o)}" for o in user_orders)
        )

    history_lines = []
    for turn in history[-6:]:
        role = "Customer" if turn.get("role") == "user" else "Assistant"
        text = str(turn.get("text", "")).strip()[:300]
        if text:
            history_lines.append(f"{role}: {text}")

    return (
        f"Restaurant Info:\n"
        f"- Name: {info['name']}\n"
        f"- Timings: {info['opening_time']} to {info['closing_time']}\n"
        f"- Offers: {info['active_offers']}\n"
        f"- Phone: {info['contact_phone'] or 'N/A'}\n\n"
        f"Available Menu ({len(dishes)} dishes):\n"
        + ("\n".join(menu_lines) if menu_lines else "Menu is currently empty.")
        + f"\n\n{pop_section}\n\n{order_section}\n\n"
        + ("Recent conversation:\n" + "\n".join(history_lines) + "\n\n" if history_lines else "")
        + f"Customer question: {message}"
    )


def process_chat_message(
    user=None,
    message: str = "",
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """
    Processes a customer chat message strictly grounded in BookMyOrder's database.
    Enforces strict per-user privacy for order queries and falls back cleanly
    to deterministic database answers if Gemini API is unconfigured or fails.
    """
    clean_message = (message or "").strip()
    clean_history = history if isinstance(history, list) else []

    dishes = list(Category.objects.filter(is_available=True).order_by("price", "name"))
    popular, is_today_popular = _get_popular_dishes(limit=5)
    info = _get_restaurant_info()
    user_orders = _get_user_orders(user)

    # Privacy guard: unauthenticated order-status queries never call external LLMs
    q_lower = clean_message.lower()
    is_order_query = any(
        k in q_lower
        for k in ("order status", "my order", "track", "where is my", "delivery status", "status of order")
    )
    if is_order_query and user_orders is None:
        return {
            "reply": "Please log in to check your personal order status. For your privacy, order details are only shown to the signed-in account holder.",
            "source": "database",
            "matched_dishes": [],
            "suggestions": DEFAULT_SUGGESTIONS,
        }

    fallback_reply, matched_dishes = _deterministic_reply(
        message=clean_message,
        user=user,
        dishes=dishes,
        popular=popular,
        is_today_popular=is_today_popular,
        info=info,
        user_orders=user_orders,
    )

    prompt = _build_gemini_prompt(
        message=clean_message,
        history=clean_history,
        user=user,
        dishes=dishes,
        popular=popular,
        is_today_popular=is_today_popular,
        info=info,
        user_orders=user_orders,
    )
    system_instruction = (
        "You are the BookMyOrder AI Restaurant Assistant. "
        "Answer ONLY using the provided Restaurant Info, Available Menu, Popular Dishes, and Authenticated Customer Orders. "
        "Never invent menu items, prices, ingredients, offers, or order statuses. "
        "Never reveal or speculate about other customers' orders. Keep replies clear, friendly, and concise."
    )

    gemini_reply = generate_gemini_text(prompt=prompt, system_instruction=system_instruction)
    if gemini_reply:
        return {
            "reply": gemini_reply,
            "source": "gemini",
            "matched_dishes": matched_dishes,
            "suggestions": DEFAULT_SUGGESTIONS,
        }

    return {
        "reply": fallback_reply,
        "source": "database",
        "matched_dishes": matched_dishes,
        "suggestions": DEFAULT_SUGGESTIONS,
    }
