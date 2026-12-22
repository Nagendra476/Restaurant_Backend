from typing import Any

from django.db import transaction

from api.models import DishIngredient, Ingredient, Order, StockLog
from .sales_prediction import get_sales_analytics_and_forecast


def deduct_inventory_for_order(order: Order) -> list[dict[str, Any]]:
    """
    Deducts ingredient stock based on DishIngredient recipes for every OrderItem
    in `order`, recording an audit trail in StockLog.
    """
    deductions: list[dict[str, Any]] = []
    items = list(order.items.select_related("category").all())
    if not items:
        return deductions

    with transaction.atomic():
        for oi in items:
            recipes = DishIngredient.objects.filter(category=oi.category).select_related("ingredient")
            for recipe in recipes:
                used_qty = float(recipe.quantity_required) * int(oi.quantity)
                if used_qty <= 0:
                    continue
                ing = Ingredient.objects.select_for_update().get(pk=recipe.ingredient_id)
                ing.current_stock = max(0.0, round(float(ing.current_stock) - used_qty, 3))
                ing.save(update_fields=["current_stock", "updated_at"])

                StockLog.objects.create(
                    ingredient=ing,
                    change_amount=-used_qty,
                    reason=f"Order #{order.id} ({oi.category.name} x{oi.quantity})",
                    order=order,
                )
                deductions.append({
                    "ingredient": ing.name,
                    "deducted": used_qty,
                    "remaining": ing.current_stock,
                    "unit": ing.unit,
                })
    return deductions


def get_inventory_predictions(forecast_days: int = 7) -> dict[str, Any]:
    """
    Combines real Ingredient stock, DishIngredient recipes, StockLog consumption,
    and 7-day AI dish demand forecasts to detect low stock, estimate days until
    stockout, and generate restocking recommendations.
    """
    ingredients = list(Ingredient.objects.all().order_by("name"))
    if not ingredients:
        return {
            "total_ingredients": 0,
            "low_stock_count": 0,
            "alerts": [],
            "ingredients": [],
            "restock_recommendations": [
                "No ingredients added yet. Add ingredients and link dish recipes to track real-time stock depletion and AI restock alerts."
            ],
        }

    sales_data = get_sales_analytics_and_forecast(forecast_days=forecast_days)
    dish_forecast_map = {
        row["category_id"]: float(row["expected_next_7_days"])
        for row in sales_data.get("dish_demand_forecast", [])
    }

    recipes = list(DishIngredient.objects.select_related("category", "ingredient").all())
    ing_recipes_map: dict[int, list[DishIngredient]] = {}
    for rec in recipes:
        ing_recipes_map.setdefault(rec.ingredient_id, []).append(rec)

    alerts: list[dict[str, Any]] = []
    ingredient_rows: list[dict[str, Any]] = []
    restock_recommendations: list[str] = []

    for ing in ingredients:
        linked_recipes = ing_recipes_map.get(ing.id, [])
        projected_usage_7d = 0.0
        for rec in linked_recipes:
            expected_dish_qty = dish_forecast_map.get(rec.category_id, 0.0)
            projected_usage_7d += float(rec.quantity_required) * expected_dish_qty

        projected_usage_7d = round(projected_usage_7d, 2)
        daily_usage_est = round(projected_usage_7d / max(forecast_days, 1), 2)
        current = round(float(ing.current_stock), 2)
        threshold = round(float(ing.reorder_threshold), 2)

        if daily_usage_est > 0:
            days_remaining = round(current / daily_usage_est, 1)
        else:
            days_remaining = None

        is_low_stock = current <= threshold
        will_stockout_soon = days_remaining is not None and days_remaining <= forecast_days

        status = "Healthy"
        if current <= 0:
            status = "Out of Stock"
        elif is_low_stock:
            status = "Low Stock"
        elif will_stockout_soon:
            status = "Reorder Soon"

        # Recommended restock covers 7-day projected usage + safety threshold buffer
        target_stock = max(threshold * 2.0, projected_usage_7d + threshold)
        recommended_restock_qty = round(max(0.0, target_stock - current), 2) if (is_low_stock or will_stockout_soon) else 0.0
        estimated_restock_cost = round(recommended_restock_qty * float(ing.cost_per_unit), 2)

        row = {
            "id": ing.id,
            "name": ing.name,
            "unit": ing.unit,
            "current_stock": current,
            "reorder_threshold": threshold,
            "cost_per_unit": float(ing.cost_per_unit),
            "projected_7d_usage": projected_usage_7d,
            "est_daily_usage": daily_usage_est,
            "days_remaining": days_remaining,
            "status": status,
            "recommended_restock_qty": recommended_restock_qty,
            "estimated_restock_cost": estimated_restock_cost,
            "used_in_dishes": [r.category.name for r in linked_recipes],
        }
        ingredient_rows.append(row)

        if status != "Healthy":
            alert_msg = (
                f"{ing.name}: {current} {ing.unit} remaining (threshold: {threshold} {ing.unit})"
            )
            if days_remaining is not None:
                alert_msg += f" — estimated {days_remaining} day(s) of stock left"
            alerts.append({
                "ingredient_id": ing.id,
                "name": ing.name,
                "status": status,
                "message": alert_msg,
                "recommended_restock_qty": recommended_restock_qty,
                "unit": ing.unit,
            })
            restock_recommendations.append(
                f"Restock {ing.name} by {recommended_restock_qty} {ing.unit} "
                f"(est. cost ₹{estimated_restock_cost:,.2f}) — current status: {status}."
            )

    if not restock_recommendations:
        restock_recommendations.append(
            "All tracked ingredients are currently above their reorder thresholds."
        )

    return {
        "total_ingredients": len(ingredients),
        "low_stock_count": len(alerts),
        "alerts": alerts,
        "ingredients": ingredient_rows,
        "restock_recommendations": restock_recommendations,
    }
