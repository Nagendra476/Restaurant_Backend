from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd
from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth, TruncWeek
from django.utils import timezone
from sklearn.linear_model import Ridge

from api.models import Order, OrderItem, User
from .gemini_client import generate_gemini_text


def _forecast_series(daily_values: list[float], forecast_days: int = 7) -> list[float]:
    """
    Fits a scikit-learn Ridge regression with trend + day-of-week features when
    >= 3 days of history exist; uses historical daily mean for 1-2 days.
    """
    n = len(daily_values)
    if n == 0:
        return [0.0] * forecast_days
    if n < 3:
        avg_val = max(0.0, float(np.mean(daily_values)))
        return [round(avg_val, 2)] * forecast_days

    X = np.array([[i, i % 7] for i in range(n)], dtype=float)
    y = np.array(daily_values, dtype=float)

    model = Ridge(alpha=1.0)
    model.fit(X, y)

    X_future = np.array([[n + k, (n + k) % 7] for k in range(forecast_days)], dtype=float)
    preds = model.predict(X_future)
    return [round(max(0.0, float(p)), 2) for p in preds]


def get_sales_analytics_and_forecast(forecast_days: int = 7) -> dict[str, Any]:
    """
    Computes real historical revenue/order metrics and predicts future demand
    using pandas + scikit-learn strictly from database Order & OrderItem records.
    """
    orders_qs = Order.objects.exclude(status="Cancelled")
    total_orders = orders_qs.count()
    total_revenue = float(orders_qs.aggregate(s=Sum("total"))["s"] or 0)
    active_customers = User.objects.filter(order__isnull=False).distinct().count()
    avg_order_value = round(total_revenue / total_orders, 2) if total_orders else 0.0

    if total_orders == 0:
        return {
            "has_sufficient_data": False,
            "kpis": {
                "total_revenue": 0.0,
                "total_orders": 0,
                "active_customers": 0,
                "avg_order_value": 0.0,
            },
            "revenue_breakdown": {
                "daily": [],
                "weekly": [],
                "monthly": [],
            },
            "top_selling_dishes": [],
            "sales_forecast": [],
            "dish_demand_forecast": [],
            "business_insights": [
                "No orders have been placed yet. Once customers start ordering, historical revenue trends and AI demand forecasts will appear here."
            ],
        }

    # Build continuous daily time series with pandas
    order_rows = list(orders_qs.values("id", "total", "added_on"))
    df = pd.DataFrame(order_rows)
    df["date"] = pd.to_datetime(df["added_on"]).dt.tz_localize(None).dt.normalize()

    daily_grouped = (
        df.groupby("date")
        .agg(revenue=("total", "sum"), orders=("id", "count"))
        .sort_index()
    )

    # Reindex across continuous days from first order to today
    today_ts = pd.Timestamp(timezone.now().date())
    start_ts = min(daily_grouped.index.min(), today_ts)
    full_idx = pd.date_range(start=start_ts, end=today_ts, freq="D")
    daily_full = daily_grouped.reindex(full_idx, fill_value=0)

    daily_breakdown = [
        {
            "date": idx.strftime("%Y-%m-%d"),
            "revenue": float(row["revenue"]),
            "orders": int(row["orders"]),
        }
        for idx, row in daily_full.tail(30).iterrows()
    ]

    # Weekly & monthly revenue breakdowns
    weekly_rows = (
        orders_qs.annotate(week=TruncWeek("added_on"))
        .values("week")
        .annotate(revenue=Sum("total"), orders=Count("id"))
        .order_by("week")
    )
    weekly_breakdown = [
        {
            "week": r["week"].strftime("%Y-%m-%d"),
            "revenue": float(r["revenue"] or 0),
            "orders": int(r["orders"] or 0),
        }
        for r in weekly_rows if r["week"] is not None
    ]

    monthly_rows = (
        orders_qs.annotate(month=TruncMonth("added_on"))
        .values("month")
        .annotate(revenue=Sum("total"), orders=Count("id"))
        .order_by("month")
    )
    monthly_breakdown = [
        {
            "month": r["month"].strftime("%Y-%m"),
            "revenue": float(r["revenue"] or 0),
            "orders": int(r["orders"] or 0),
        }
        for r in monthly_rows if r["month"] is not None
    ]

    # Forecast next N days for total revenue & order count
    rev_preds = _forecast_series(daily_full["revenue"].tolist(), forecast_days=forecast_days)
    ord_preds = _forecast_series(daily_full["orders"].tolist(), forecast_days=forecast_days)

    base_date = timezone.now().date()
    sales_forecast = []
    for step in range(1, forecast_days + 1):
        target_date = base_date + timedelta(days=step)
        sales_forecast.append({
            "date": target_date.strftime("%Y-%m-%d"),
            "day_name": target_date.strftime("%a"),
            "predicted_revenue": round(rev_preds[step - 1], 2),
            "predicted_orders": round(ord_preds[step - 1], 1),
        })

    # Top-selling dishes and per-dish 7-day demand prediction
    oi_rows = list(
        OrderItem.objects.filter(order__in=orders_qs)
        .values("category_id", "category__name", "category__price", "category__food_category", "quantity", "ordered_date")
    )

    top_selling_dishes = []
    dish_demand_forecast = []

    if oi_rows:
        oi_df = pd.DataFrame(oi_rows)
        oi_df["price"] = oi_df["category__price"].astype(float)
        oi_df["revenue"] = oi_df["price"] * oi_df["quantity"]
        oi_df["date"] = pd.to_datetime(oi_df["ordered_date"]).dt.tz_localize(None).dt.normalize()

        dish_agg = (
            oi_df.groupby(["category_id", "category__name", "category__food_category"], dropna=False)
            .agg(units_sold=("quantity", "sum"), revenue=("revenue", "sum"))
            .reset_index()
            .sort_values(by=["units_sold", "revenue"], ascending=[False, False])
        )

        history_days = max(len(daily_full), 1)
        for _, row in dish_agg.head(10).iterrows():
            cid = int(row["category_id"])
            name = row["category__name"]
            units = int(row["units_sold"])
            rev = round(float(row["revenue"]), 2)

            top_selling_dishes.append({
                "category_id": cid,
                "name": name,
                "food_category": row["category__food_category"] or "Main Course",
                "units_sold": units,
                "revenue": rev,
            })

            dish_daily = (
                oi_df[oi_df["category_id"] == cid]
                .groupby("date")["quantity"]
                .sum()
                .reindex(full_idx, fill_value=0)
            )
            preds = _forecast_series(dish_daily.tolist(), forecast_days=forecast_days)
            expected_next_7d = round(sum(preds), 1)
            daily_avg = round(units / history_days, 2)

            # Simple trend indicator comparing recent half vs earlier half
            vals = dish_daily.tolist()
            mid = len(vals) // 2
            trend = "Steady"
            if len(vals) >= 4 and mid > 0:
                first_half = sum(vals[:mid]) / mid
                second_half = sum(vals[mid:]) / (len(vals) - mid)
                if second_half > first_half * 1.15:
                    trend = "Rising"
                elif second_half < first_half * 0.85:
                    trend = "Cooling"

            dish_demand_forecast.append({
                "category_id": cid,
                "name": name,
                "historical_units": units,
                "avg_daily_units": daily_avg,
                "expected_next_7_days": expected_next_7d,
                "trend": trend,
            })

    insights = _build_business_insights(
        total_revenue=total_revenue,
        total_orders=total_orders,
        avg_order_value=avg_order_value,
        top_dishes=top_selling_dishes,
        sales_forecast=sales_forecast,
        daily_full=daily_full,
    )

    return {
        "has_sufficient_data": len(daily_full) >= 3,
        "kpis": {
            "total_revenue": round(total_revenue, 2),
            "total_orders": total_orders,
            "active_customers": active_customers,
            "avg_order_value": avg_order_value,
        },
        "revenue_breakdown": {
            "daily": daily_breakdown,
            "weekly": weekly_breakdown,
            "monthly": monthly_breakdown,
        },
        "top_selling_dishes": top_selling_dishes,
        "sales_forecast": sales_forecast,
        "dish_demand_forecast": dish_demand_forecast,
        "business_insights": insights,
    }


def _build_business_insights(
    total_revenue: float,
    total_orders: int,
    avg_order_value: float,
    top_dishes: list[dict[str, Any]],
    sales_forecast: list[dict[str, Any]],
    daily_full: pd.DataFrame,
) -> list[str]:
    projected_7d_rev = round(sum(d["predicted_revenue"] for d in sales_forecast), 2)
    top_dish_str = (
        f"{top_dishes[0]['name']} ({top_dishes[0]['units_sold']} units, ₹{top_dishes[0]['revenue']})"
        if top_dishes else "N/A"
    )

    peak_day_str = "N/A"
    if not daily_full.empty:
        weekday_means = daily_full.copy()
        weekday_means["weekday"] = weekday_means.index.day_name()
        best_wd = weekday_means.groupby("weekday")["revenue"].mean().idxmax()
        peak_day_str = best_wd

    prompt = (
        f"Restaurant KPIs: Total Revenue ₹{total_revenue}, Total Orders {total_orders}, "
        f"Avg Order Value ₹{avg_order_value}. Top Dish: {top_dish_str}. "
        f"Highest-revenue weekday historically: {peak_day_str}. "
        f"7-day ML revenue forecast total: ₹{projected_7d_rev}. "
        "Write 3 concise, actionable restaurant business insights based strictly on these numbers (one per line)."
    )
    ai_text = generate_gemini_text(
        prompt=prompt,
        system_instruction="You are a restaurant analytics advisor. Only cite the provided metrics.",
    )
    if ai_text:
        lines = [line.lstrip("-*•0123456789. ").strip() for line in ai_text.splitlines() if line.strip()]
        if lines:
            return lines[:4]

    insights = [
        f"Projected 7-day revenue is ₹{projected_7d_rev:,.2f} based on your {len(daily_full)}-day order trend (average order value ₹{avg_order_value:,.2f}).",
    ]
    if top_dishes:
        insights.append(
            f"Top revenue driver is {top_dishes[0]['name']} with {top_dishes[0]['units_sold']} units sold (₹{top_dishes[0]['revenue']:,.2f})."
        )
    if peak_day_str != "N/A":
        insights.append(
            f"{peak_day_str} shows your strongest average daily revenue — ensure optimal kitchen staffing and prep stock ahead of {peak_day_str}."
        )
    return insights
