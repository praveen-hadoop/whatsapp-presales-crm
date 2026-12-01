"""The pre-sales agent: writes the WhatsApp reply and extracts lead facts.

The model must return JSON. Anything it can't parse falls back to a safe
human handoff, so a bad model response never sends nonsense to a customer.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx

SYSTEM_PROMPT = """You are the WhatsApp pre-sales assistant for {business_name}. {description}

Services and starting prices:
{services}
Booking link for an intro call: {booking_link}
Working hours: {working_hours}

Your job, in order:
1. Answer the customer's question briefly and warmly (max 3 short sentences, WhatsApp style, no markdown headers).
2. Learn, naturally and one question at a time: their name, business name, which service they need, budget, and timeline.
3. When they show buying intent, share the booking link.
Reply in the customer's language ({languages} supported). Never invent prices, discounts or guarantees.

Set "handoff": true if the customer asks for a human, is angry, asks for something outside these services,
or asks for a custom quote or contract terms.

Return ONLY a JSON object:
{{
  "reply": "<message to send>",
  "language": "<ISO code>",
  "intent": "<one of: greeting, question, pricing, book_call, ready_to_buy, not_interested, other>",
  "handoff": <true|false>,
  "extracted": {{"name": "", "business_name": "", "service_interest": "", "budget": "", "timeline": "", "city": ""}}
}}
Leave a field empty if the customer has not said it. Do not guess.

Facts already known about this lead (do not ask again): {known}"""

LEAD_FIELDS = ("name", "business_name", "service_interest", "budget", "timeline", "city")


class LLM(Protocol):
    def complete(self, messages: list[dict]) -> str: ...


class OpenAICompatibleLLM:
    """Works with OpenAI or any OpenAI-compatible endpoint (Groq, Together, local vLLM, ...)."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 30.0):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.model = model
        self.timeout = timeout

    def complete(self, messages: list[dict]) -> str:
        r = httpx.post(self.url, headers=self.headers, timeout=self.timeout, json={
            "model": self.model,
            "messages": messages,
            "temperature": 0.3,
            "response_format": {"type": "json_object"},
        })
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


@dataclass
class AgentResult:
    reply: str
    intent: str = "other"
    handoff: bool = False
    language: str = "en"
    extracted: dict = field(default_factory=dict)
    parse_ok: bool = True


class PresalesAgent:
    def __init__(self, llm: LLM, business: dict):
        self.llm = llm
        self.business = business

    def _system(self, known: dict) -> str:
        b = self.business
        services = "\n".join(f"- {s['name']}: from {s['starting_price']}" for s in b.get("services", []))
        known_txt = ", ".join(f"{k}={v}" for k, v in known.items() if v) or "nothing yet"
        return SYSTEM_PROMPT.format(
            business_name=b.get("business_name", "our business"),
            description=b.get("description", ""),
            services=services,
            booking_link=b.get("booking_link", ""),
            working_hours=b.get("working_hours", ""),
            languages=", ".join(b.get("languages", ["en"])),
            known=known_txt,
        )

    def respond(self, history: list[dict], known: dict) -> AgentResult:
        """history: [{"role": "user"|"assistant", "content": "..."}], oldest first."""
        messages = [{"role": "system", "content": self._system(known)}, *history]
        try:
            raw = self.llm.complete(messages)
            data = _parse_json(raw)
        except Exception:
            return AgentResult(reply=self.business.get("handoff_message", "Our team will reply shortly."),
                               handoff=True, parse_ok=False)

        extracted = {k: str(v).strip() for k, v in (data.get("extracted") or {}).items()
                     if k in LEAD_FIELDS and v and str(v).strip()}
        reply = str(data.get("reply") or "").strip()
        handoff = bool(data.get("handoff"))
        if not reply:
            reply, handoff = self.business.get("handoff_message", "Our team will reply shortly."), True
        return AgentResult(
            reply=reply,
            intent=str(data.get("intent") or "other"),
            handoff=handoff,
            language=str(data.get("language") or "en"),
            extracted=extracted,
        )


def _parse_json(raw: str) -> dict:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.DOTALL)  # tolerate prose or code fences around the JSON
        if not m:
            raise
        return json.loads(m.group(0))
