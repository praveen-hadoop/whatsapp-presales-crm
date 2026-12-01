"""FastAPI webhook for the WhatsApp Cloud API, plus a browser simulator at /.

    uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import logging

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from .agent import OpenAICompatibleLLM, PresalesAgent
from .config import ROOT, Settings, load_business
from .demo import RuleBasedLLM, simulate_turn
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

    business = load_business(settings.business_config)
    demo_llm = (OpenAICompatibleLLM(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
                if settings.demo_use_llm and settings.llm_api_key else RuleBasedLLM(business))
    demo_agent = PresalesAgent(demo_llm, business)

    @app.get("/", response_class=HTMLResponse)
    def home():
        return (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    @app.get("/og.png", include_in_schema=False)
    def og_image():
        return FileResponse(ROOT / "web" / "og.png", media_type="image/png")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/demo/config")
    def demo_config():
        return {
            "business_name": business.get("business_name"),
            "services": business.get("services", []),
            "responder": "model" if isinstance(demo_llm, OpenAICompatibleLLM) else "rules",
            "webhook_ready": bool(settings.wa_verify_token and settings.wa_app_secret and settings.wa_access_token),
            "storage": "supabase" if settings.supabase_url else "in-memory",
        }

    @app.post("/api/demo/chat")
    def demo_chat(body: DemoTurn):
        history = [{"role": t.role, "content": t.content[:1000]} for t in body.history[-settings.history_messages:]]
        if not history or history[-1]["role"] != "user":
            raise HTTPException(status_code=422, detail="The last turn must be from the customer.")
        return simulate_turn(demo_agent, history, body.fields, body.stage)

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
            if settings.process_inline:
                _safe_handle(svc, m)   # serverless: finish before the function is frozen
            else:
                # Long-running server: reply after returning 200, Meta expects a fast acknowledgement.
                background.add_task(_safe_handle, svc, m)
        return {"received": len(messages)}

    return app


class _Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=2000)


class DemoTurn(BaseModel):
    history: list[_Turn] = Field(min_length=1, max_length=60)
    fields: dict[str, str] = Field(default_factory=dict)
    stage: str | None = None


def _safe_handle(svc: ConversationService, msg) -> None:
    try:
        svc.handle(msg)
    except Exception:
        log.exception("failed to handle message %s", msg.wa_message_id)


app = create_app()
