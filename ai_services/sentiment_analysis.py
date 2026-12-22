import json
import re
from collections import Counter, defaultdict
from typing import Any

from django.db.models import Avg
from django.db.models.functions import TruncDate

from api.models import Review
from .gemini_client import generate_gemini_text

POSITIVE_WORDS = {
    "good", "great", "excellent", "amazing", "delicious", "tasty", "fresh", "hot",
    "fast", "quick", "awesome", "love", "loved", "best", "crispy", "flavorful",
    "wonderful", "perfect", "polite", "clean", "hygienic", "worth", "authentic",
    "satisfied", "recommend", "yummy", "super", "fantastic", "nice",
}

NEGATIVE_WORDS = {
    "bad", "worst", "terrible", "awful", "cold", "late", "slow", "stale", "salty",
    "bland", "oily", "greasy", "burnt", "raw", "undercooked", "overcooked", "missing",
    "wrong", "spilled", "leaked", "expensive", "overpriced", "small", "tiny", "rude",
    "horrible", "disappointing", "disappointed", "poor", "pathetic", "inedible", "smelly",
}

TOPIC_KEYWORDS = {
    "Delivery Speed": ("late", "slow", "delay", "delayed", "fast", "quick", "on time", "delivery", "rider"),
    "Food Temperature": ("cold", "lukewarm", "hot", "warm"),
    "Taste & Seasoning": ("tasty", "delicious", "bland", "salty", "spicy", "flavor", "flavorful", "authentic", "yummy"),
    "Freshness & Quality": ("fresh", "stale", "burnt", "raw", "undercooked", "overcooked", "oily", "greasy", "crispy"),
    "Packaging": ("packaging", "packed", "spill", "spilled", "leak", "leaked", "box", "container"),
    "Portion & Value": ("portion", "quantity", "small", "tiny", "worth", "price", "expensive", "overpriced", "value"),
    "Order Accuracy": ("missing", "wrong", "incorrect", "forgot"),
}


def _extract_topics(text: str) -> list[str]:
    lower = text.lower()
    matched = []
    for topic, keywords in TOPIC_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            matched.append(topic)
    return matched[:4]


def _rule_based_sentiment(comment: str, rating: int) -> dict[str, Any]:
    tokens = re.findall(r"[a-z]+", comment.lower())
    pos_hits = sum(1 for t in tokens if t in POSITIVE_WORDS)
    neg_hits = sum(1 for t in tokens if t in NEGATIVE_WORDS)

    # Combine lexical polarity with explicit star rating (1..5)
    lex_score = 0.0
    if pos_hits + neg_hits > 0:
        lex_score = (pos_hits - neg_hits) / (pos_hits + neg_hits)

    rating_score = (max(1, min(int(rating), 5)) - 3) / 2.0  # -1.0 .. +1.0
    combined = round(0.55 * lex_score + 0.45 * rating_score, 3)

    if combined >= 0.2:
        label = "Positive"
    elif combined <= -0.15:
        label = "Negative"
    else:
        label = "Neutral"

    return {
        "sentiment_label": label,
        "sentiment_score": combined,
        "key_topics": _extract_topics(comment),
    }


def analyze_review_sentiment(comment: str, rating: int = 5) -> dict[str, Any]:
    """
    Classifies a single customer review as Positive, Negative, or Neutral
    and extracts key topics. Uses Gemini when configured, with deterministic
    NLP/lexicon fallback.
    """
    fallback = _rule_based_sentiment(comment, rating)

    prompt = (
        f"Analyze this restaurant review (Rating: {rating}/5):\n"
        f"\"{comment.strip()}\"\n\n"
        "Return ONLY valid JSON with keys:\n"
        '{"sentiment_label": "Positive"|"Negative"|"Neutral", '
        '"sentiment_score": float between -1.0 and 1.0, '
        '"key_topics": list of 1 to 3 short topic strings like "Delivery Speed", "Taste & Seasoning", "Packaging"}'
    )
    raw = generate_gemini_text(
        prompt=prompt,
        system_instruction="You are a precise restaurant sentiment analyzer. Respond strictly with JSON.",
    )
    if raw:
        try:
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            parsed = json.loads(cleaned)
            label = str(parsed.get("sentiment_label", "")).capitalize()
            if label in ("Positive", "Negative", "Neutral"):
                score = float(parsed.get("sentiment_score", fallback["sentiment_score"]))
                score = max(-1.0, min(1.0, round(score, 3)))
                topics = parsed.get("key_topics")
                if not isinstance(topics, list):
                    topics = fallback["key_topics"]
                return {
                    "sentiment_label": label,
                    "sentiment_score": score,
                    "key_topics": [str(t)[:40] for t in topics[:4]],
                }
        except Exception:
            pass

    return fallback


def get_review_analytics() -> dict[str, Any]:
    """
    Aggregates real Review records to produce sentiment distribution,
    satisfaction trends over time, frequent complaints, and actionable suggestions.
    """
    reviews = list(Review.objects.select_related("user", "category").order_by("-created_at"))
    total = len(reviews)

    if total == 0:
        return {
            "total_reviews": 0,
            "average_rating": 0.0,
            "sentiment_counts": {"Positive": 0, "Neutral": 0, "Negative": 0},
            "sentiment_percentages": {"Positive": 0.0, "Neutral": 0.0, "Negative": 0.0},
            "satisfaction_trend": [],
            "frequent_complaints": [],
            "top_praised_topics": [],
            "improvement_suggestions": [
                "No customer reviews have been submitted yet. Encourage customers to review completed orders to unlock sentiment insights."
            ],
        }

    counts = Counter({"Positive": 0, "Neutral": 0, "Negative": 0})
    complaint_topics = Counter()
    praise_topics = Counter()
    rating_sum = 0

    for rev in reviews:
        label = rev.sentiment_label if rev.sentiment_label in ("Positive", "Neutral", "Negative") else None
        topics = rev.key_topics if isinstance(rev.key_topics, list) and rev.key_topics else None
        if label is None or topics is None:
            analyzed = _rule_based_sentiment(rev.comment, rev.rating)
            label = label or analyzed["sentiment_label"]
            topics = topics or analyzed["key_topics"]

        counts[label] += 1
        rating_sum += int(rev.rating)

        if label == "Negative" or rev.rating <= 2:
            for t in topics:
                complaint_topics[t] += 1
        elif label == "Positive" or rev.rating >= 4:
            for t in topics:
                praise_topics[t] += 1

    # Satisfaction trend by date
    trend_rows = (
        Review.objects.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(avg_rating=Avg("rating"))
        .order_by("day")
    )
    day_sentiments: dict[str, Counter] = defaultdict(Counter)
    for rev in reviews:
        day_key = rev.created_at.strftime("%Y-%m-%d")
        lbl = rev.sentiment_label if rev.sentiment_label in ("Positive", "Neutral", "Negative") else "Neutral"
        day_sentiments[day_key][lbl] += 1

    satisfaction_trend = []
    for row in trend_rows:
        if row["day"] is None:
            continue
        day_str = row["day"].strftime("%Y-%m-%d")
        c = day_sentiments[day_str]
        satisfaction_trend.append({
            "date": day_str,
            "avg_rating": round(float(row["avg_rating"] or 0), 2),
            "positive": c["Positive"],
            "neutral": c["Neutral"],
            "negative": c["Negative"],
        })

    frequent_complaints = [
        {"topic": topic, "mentions": cnt}
        for topic, cnt in complaint_topics.most_common(5)
    ]
    top_praised_topics = [
        {"topic": topic, "mentions": cnt}
        for topic, cnt in praise_topics.most_common(5)
    ]

    suggestions = _generate_improvement_suggestions(
        total=total,
        counts=counts,
        avg_rating=round(rating_sum / total, 2),
        frequent_complaints=frequent_complaints,
        negative_comments=[r.comment for r in reviews if r.sentiment_label == "Negative"][:5],
    )

    return {
        "total_reviews": total,
        "average_rating": round(rating_sum / total, 2),
        "sentiment_counts": dict(counts),
        "sentiment_percentages": {
            k: round((v / total) * 100, 1) for k, v in counts.items()
        },
        "satisfaction_trend": satisfaction_trend,
        "frequent_complaints": frequent_complaints,
        "top_praised_topics": top_praised_topics,
        "improvement_suggestions": suggestions,
    }


def _generate_improvement_suggestions(
    total: int,
    counts: Counter,
    avg_rating: float,
    frequent_complaints: list[dict[str, Any]],
    negative_comments: list[str],
) -> list[str]:
    if frequent_complaints:
        prompt = (
            f"Restaurant has {total} reviews (avg rating {avg_rating}/5). "
            f"Sentiment counts: {dict(counts)}. "
            f"Top complaint topics: {frequent_complaints}. "
            f"Sample negative reviews: {negative_comments}. "
            "Provide 3 concise, practical, bullet-point operational improvement suggestions (plain text, one per line)."
        )
        ai_text = generate_gemini_text(
            prompt=prompt,
            system_instruction="You are a restaurant operations consultant. Base suggestions strictly on the provided review data.",
        )
        if ai_text:
            lines = [
                re.sub(r"^[-*•\d.)\s]+", "", line).strip()
                for line in ai_text.splitlines()
                if line.strip()
            ]
            if lines:
                return lines[:4]

    suggestions: list[str] = []
    topic_actions = {
        "Delivery Speed": "Optimize kitchen prep handoff and dispatch timing to reduce delivery delays.",
        "Food Temperature": "Use insulated thermal bags and seal hot dishes immediately before rider pickup.",
        "Taste & Seasoning": "Standardize recipe spice measurements and chef quality checks before dispatch.",
        "Freshness & Quality": "Tighten batch freshness intervals and oil/fryer temperature controls.",
        "Packaging": "Upgrade to leak-proof, tamper-evident containers for gravies and biryanis.",
        "Portion & Value": "Review portion weights and consider value combo pricing on top items.",
        "Order Accuracy": "Add a double-check packing checklist before sealing delivery bags.",
    }

    for comp in frequent_complaints[:3]:
        topic = comp["topic"]
        if topic in topic_actions:
            suggestions.append(f"{topic} ({comp['mentions']} mention{'s' if comp['mentions'] != 1 else ''}): {topic_actions[topic]}")

    if not suggestions:
        if counts["Negative"] == 0:
            suggestions.append(
                f"Customer satisfaction is strong ({avg_rating}/5 across {total} reviews with 0 negative reviews). Keep maintaining current quality standards."
            )
        else:
            suggestions.append(
                "Follow up directly with dissatisfied customers and review recent low-rated orders for kitchen or delivery bottlenecks."
            )

    return suggestions
