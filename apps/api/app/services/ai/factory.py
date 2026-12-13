from app.core.config import Settings
from app.services.ai.base import AIPlannerProvider
from app.services.ai.fake import FakePlannerProvider
from app.services.ai.gemini import GeminiPlannerProvider


def create_planner_provider(settings: Settings) -> AIPlannerProvider:
    """Pick the AI provider from config (AI_PROVIDER). New providers are added here."""
    if settings.ai_provider == "fake":
        return FakePlannerProvider()

    return GeminiPlannerProvider(settings)
