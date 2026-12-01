"""Browser simulator for the pre-sales flow.

The simulator runs the real agent contract, scoring and stage rules, but never
touches WhatsApp or the database: the browser holds the conversation and sends
it back on every turn.

Without an LLM key (or with DEMO_USE_LLM unset) replies come from RuleBasedLLM,
a small keyword responder that returns the same JSON contract a model would.
That keeps the public demo free to run and impossible to abuse.
"""
from __future__ import annotations

import json
import re

from .agent import LEAD_FIELDS, PresalesAgent
from .scoring import score_lead, stage_for

SERVICE_WORDS = {
    "Social media management": ("social", "instagram", "facebook", "tiktok", "posts", "reels", "content"),
    "Google & Meta ads": ("ads", "advert", "campaign", "ppc", "meta ads", "google ads", "leads from ads"),
    "Website design": ("website", "web site", "site", "landing page", "web design", "online store"),
    "SEO": ("seo", "rank", "ranking", "search engine", "organic"),
}
HUMAN_WORDS = ("human", "real person", "someone", "agent", "manager", "call me", "phone me", "talk to")
ANGRY_WORDS = ("angry", "refund", "complain", "complaint", "worst", "scam", "useless", "terrible")
CUSTOM_WORDS = ("contract", "custom quote", "discount", "negotiate", "invoice terms", "nda")
TIMELINE_RE = re.compile(
    r"\b(asap|urgent(?:ly)?|immediately|today|tomorrow|this week|next week|this month|next month|"
    r"in \d+\s*(?:day|days|week|weeks|month|months)|within \d+\s*(?:day|days|week|weeks|month|months)|"
    r"\d+\s*(?:day|days|week|weeks|month|months)|jaldi|turant)\b", re.I)
BUDGET_RE = re.compile(
    r"((?:usd|us\$|\$|inr|rs\.?|₹|qar|aed|eur|€|gbp|£)\s?\d[\d,]*(?:\.\d+)?\s?k?"
    r"|\d[\d,]*(?:\.\d+)?\s?k?\s?(?:usd|dollars|inr|rupees|qar|riyals|aed|eur|euros|gbp)"
    r"|\d[\d,]*\s?k\b)(?:\s?(?:/|per|a)\s?(?:month|mo|year))?", re.I)
NAME_RE = re.compile(r"\b(?i:i am|i'm|im|my name is|this is|name's)\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)")
BUSINESS_RE = re.compile(
    r"\b(?i:(?:my|our)\s+(?:business|company|shop|store|brand|clinic|restaurant|cafe|salon|startup)"
    r"\s+(?:is\s+(?:called\s+)?|called\s+|named\s+))([A-Z][\w&'.-]*(?:\s[A-Z][\w&'.-]*){0,3})")
CITY_RE = re.compile(r"\b(?i:based in|located in|we are in|we're in|from)\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)")

QUESTIONS = {
    "name": "May I know your name?",
    "business_name": "What's the name of your business?",
    "service_interest": "Which of these would help most: social media, ads, a website or SEO?",
    "budget": "Roughly what monthly budget do you have in mind?",
    "timeline": "When would you like to get started?",
}


def _has(text: str, words) -> bool:
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


class RuleBasedLLM:
    """Keyword responder that speaks the agent's JSON contract. For demos only."""

    def __init__(self, business: dict):
        self.business = business

    def complete(self, messages: list[dict]) -> str:
        system = messages[0]["content"]
        user_turns = [m["content"] for m in messages if m["role"] == "user"]
        text = user_turns[-1] if user_turns else ""
        low = text.lower()

        extracted: dict[str, str] = {}
        for service, words in SERVICE_WORDS.items():
            if _has(low, words):
                extracted["service_interest"] = service
                break
        if m := BUDGET_RE.search(text):
            extracted["budget"] = m.group(0).strip()
        if m := TIMELINE_RE.search(text):
            extracted["timeline"] = m.group(0).strip()
        if m := NAME_RE.search(text):
            extracted["name"] = m.group(1)
        if m := BUSINESS_RE.search(text):
            extracted["business_name"] = m.group(1).strip(" .,!")
        if m := CITY_RE.search(text):
            extracted["city"] = m.group(1)

        known_line = system.rsplit("Facts already known about this lead (do not ask again):", 1)[-1]
        known = {k for k in LEAD_FIELDS if re.search(rf"\b{k}=", known_line)} | set(extracted)

        language = "hi" if re.search(r"[ऀ-ॿ]", text) else "en"
        handoff = _has(low, HUMAN_WORDS) or _has(low, ANGRY_WORDS) or _has(low, CUSTOM_WORDS)
        if _has(low, ("not interested", "no thanks", "stop")):
            intent = "not_interested"
        elif _has(low, ("go ahead", "let's start", "lets start", "sign me up", "ready to start", "start now")):
            intent = "ready_to_buy"
        elif _has(low, ("book", "call", "meeting", "demo", "schedule")):
            intent = "book_call"
        elif _has(low, ("price", "pricing", "cost", "how much", "charges", "rate", "package")):
            intent = "pricing"
        elif len(user_turns) == 1 and _has(low, ("hi", "hello", "hey", "namaste", "salam")):
            intent = "greeting"
        else:
            intent = "question"

        b = self.business
        services = {s["name"]: s["starting_price"] for s in b.get("services", [])}
        parts: list[str] = []
        if handoff:
            reply = b.get("handoff_message", "Our team will reply shortly.")
        elif intent == "not_interested":
            reply = "No problem at all, thanks for your time. Message us any time if things change."
        else:
            if intent == "greeting":
                parts.append(f"Hi! Thanks for messaging {b.get('business_name', 'us')}.")
            svc = extracted.get("service_interest")
            if intent == "pricing" and svc:
                parts.append(f"{svc} starts from {services.get(svc, 'a custom quote')}.")
            elif intent == "pricing":
                parts.append("Our starting prices: " + "; ".join(f"{k} from {v}" for k, v in services.items()) + ".")
            elif svc:
                parts.append(f"Great, {svc if svc == 'SEO' else svc.lower()} is something we do every day.")
            ready = intent in ("book_call", "ready_to_buy") or {"service_interest", "budget", "timeline"} <= known
            if ready:
                parts.append(f"You can pick a time for a quick intro call here: {b.get('booking_link', '')}")
            else:
                for field in ("service_interest", "name", "business_name", "budget", "timeline"):
                    if field not in known:
                        parts.append(QUESTIONS[field])
                        break
            reply = " ".join(parts) or "Thanks! How can we help your business grow?"

        return json.dumps({
            "reply": reply, "language": language, "intent": intent, "handoff": handoff,
            "extracted": {k: extracted.get(k, "") for k in LEAD_FIELDS},
        })


def simulate_turn(agent: PresalesAgent, history: list[dict], known: dict, prev_stage: str | None) -> dict:
    """One simulated turn: same agent contract, scoring and stage rules as the webhook."""
    known = {k: (known.get(k) or "") for k in LEAD_FIELDS}
    result = agent.respond(history, known)
    changes = {k: v for k, v in result.extracted.items() if v and v != known.get(k)}
    merged = {**known, **changes}
    count = len(history) + 1                       # inbound so far + the reply about to be sent
    score = score_lead(merged, result.intent, count)
    stage = stage_for(score, result.handoff, count)

    events = []
    if changes:
        events.append({"type": "fields_extracted", "data": changes})
    if stage != (prev_stage or "new") or not prev_stage:
        events.append({"type": "stage_changed", "data": {"from": prev_stage, "to": stage, "score": score}})
    if result.handoff:
        events.append({"type": "handoff", "data": {"intent": result.intent}})

    return {
        "reply": result.reply, "intent": result.intent, "handoff": result.handoff,
        "language": result.language, "fields": merged, "score": score, "stage": stage, "events": events,
    }
