import os
from dataclasses import dataclass
from django.conf import settings


@dataclass(frozen=True)
class AIConfig:
    provider: str
    gemini_api_key: str
    gemini_model: str

    @property
    def has_gemini_key(self) -> bool:
        return bool(self.gemini_api_key and self.gemini_api_key.strip())


def get_ai_config() -> AIConfig:
    return AIConfig(
        provider=getattr(settings, "AI_PROVIDER", os.environ.get("AI_PROVIDER", "gemini")),
        gemini_api_key=getattr(settings, "GEMINI_API_KEY", os.environ.get("GEMINI_API_KEY", "")),
        gemini_model=getattr(settings, "GEMINI_MODEL", os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")),
    )
