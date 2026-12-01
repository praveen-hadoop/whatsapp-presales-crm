from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    # WhatsApp Cloud API (Meta)
    wa_verify_token: str = field(default_factory=lambda: os.getenv("WA_VERIFY_TOKEN", ""))
    wa_app_secret: str = field(default_factory=lambda: os.getenv("WA_APP_SECRET", ""))
    wa_access_token: str = field(default_factory=lambda: os.getenv("WA_ACCESS_TOKEN", ""))
    wa_phone_number_id: str = field(default_factory=lambda: os.getenv("WA_PHONE_NUMBER_ID", ""))
    wa_api_version: str = field(default_factory=lambda: os.getenv("WA_API_VERSION", "v21.0"))
    # Supabase
    supabase_url: str = field(default_factory=lambda: os.getenv("SUPABASE_URL", ""))
    supabase_service_key: str = field(default_factory=lambda: os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""))
    # LLM (any OpenAI-compatible chat-completions endpoint)
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "gpt-4o-mini"))
    # Behaviour
    history_messages: int = field(default_factory=lambda: int(os.getenv("HISTORY_MESSAGES", "12")))
    # Serverless hosts (Vercel sets VERCEL=1) may freeze the function once the response is sent,
    # so there the reply is generated before acknowledging the webhook.
    process_inline: bool = field(default_factory=lambda: os.getenv(
        "PROCESS_INLINE", "1" if os.getenv("VERCEL") else "0").lower() in ("1", "true", "yes"))
    # The browser simulator uses the rule-based responder unless this is set (keeps the public demo free).
    demo_use_llm: bool = field(default_factory=lambda: os.getenv("DEMO_USE_LLM", "").lower() in ("1", "true", "yes"))
    business_config: Path = field(default_factory=lambda: Path(os.getenv("BUSINESS_CONFIG", str(ROOT / "config" / "business.json"))))


def load_business(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
