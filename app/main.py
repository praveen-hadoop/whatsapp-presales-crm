"""FastAPI webhook for the WhatsApp Cloud API.

    uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import logging

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from .agent import OpenAICompatibleLLM, PresalesAgent
from .config import Settings, load_business
from .repo import InMemoryRepository, SupabaseRepository
from .service import ConversationService
from .whatsapp import WhatsAppClient, parse_webhook, verify_signature

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("presales")


def build_service(settings: Settings) -> ConversationService:
    repo = (SupabaseRepository(settings.supabase_url, settings.supabase_service_key)
            if settings.supabase_url else InMemoryRepository())
    agent = PresalesAgent(OpenAICompatibleLLM(settings.llm_base_url, settings.llm_api_key, settings.llm_model),
                          load_business(settings.business_config))
    sender = WhatsAppClient(settings.wa_access_token, settings.wa_phone_number_id, settings.wa_api_version)
    return ConversationService(repo, agent, sender, settings.history_messages)


def create_app(settings: Settings | None = None, service: ConversationService | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="WhatsApp Pre-Sales CRM")
    app.state.settings = settings
    app.state.service = service  # built lazily on first message if not injected

    def get_service() -> ConversationService:
        if app.state.service is None:
            app.state.service = build_service(settings)
        return app.state.service

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/webhook", response_class=PlainTextResponse)
    def verify(request: Request):
        """Meta calls this once when you register the webhook."""
        q = request.query_params
        if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == settings.wa_verify_token \
                and settings.wa_verify_token:
            return q.get("hub.challenge", "")
        raise HTTPException(status_code=403, detail="Verification failed")

    @app.post("/webhook")
    async def receive(request: Request, background: BackgroundTasks):
        raw = await request.body()
        if not verify_signature(settings.wa_app_secret, raw, request.headers.get("X-Hub-Signature-256")):
            raise HTTPException(status_code=401, detail="Bad signature")
        messages = parse_webhook(await request.json())
        svc = get_service()
        for m in messages:
            # Reply after returning 200: Meta expects a fast acknowledgement.
            background.add_task(_safe_handle, svc, m)
        return {"received": len(messages)}

    return app


def _safe_handle(svc: ConversationService, msg) -> None:
    try:
        svc.handle(msg)
    except Exception:
        log.exception("failed to handle message %s", msg.wa_message_id)


app = create_app()
