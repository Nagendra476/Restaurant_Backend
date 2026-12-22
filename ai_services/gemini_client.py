import logging
import requests
from .config import get_ai_config

logger = logging.getLogger(__name__)


def generate_gemini_text(prompt: str, system_instruction: str = "", timeout: int = 12) -> str | None:
    """
    Calls the configured Gemini REST API if GEMINI_API_KEY is present.
    Returns None gracefully if unconfigured or on network/API failure so callers
    can fall back to deterministic DB/ML logic without breaking endpoints.
    """
    config = get_ai_config()
    if not config.has_gemini_key or config.provider.lower() != "gemini":
        return None

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{config.gemini_model}:generateContent?key={config.gemini_api_key}"
    )

    payload: dict = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "maxOutputTokens": 400,
        },
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        return text or None
    except Exception as exc:
        logger.warning("Gemini API call failed, using fallback: %s", exc)
        return None
