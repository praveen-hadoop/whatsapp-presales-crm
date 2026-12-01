"""Core conversation flow, independent of FastAPI so it can be unit-tested."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from .agent import LEAD_FIELDS, PresalesAgent
from .repo import Repository
from .scoring import score_lead, stage_for
from .whatsapp import InboundMessage

log = logging.getLogger("presales")


class ConversationService:
    def __init__(self, repo: Repository, agent: PresalesAgent, sender, history_messages: int = 12):
        self.repo = repo
        self.agent = agent
        self.sender = sender            # anything with send_text(to, body) -> message id
        self.history_messages = history_messages

    def handle(self, msg: InboundMessage) -> dict | None:
        # WhatsApp retries webhooks; never process the same message twice.
        if self.repo.message_exists(msg.wa_message_id):
            log.info("duplicate %s ignored", msg.wa_message_id)
            return None

        lead = self.repo.get_or_create_lead(msg.wa_id, msg.profile_name)
        self.repo.add_message(lead["id"], "inbound", msg.text, msg.wa_message_id, msg.msg_type)

        # A human has taken over: log the message, don't auto-reply.
        if lead.get("needs_human"):
            self.repo.update_lead(lead["id"], {"last_message_at": _now()})
            return {"lead_id": lead["id"], "auto_reply": False, "stage": lead.get("stage")}

        history = [
            {"role": "user" if m["direction"] == "inbound" else "assistant", "content": m["body"]}
            for m in self.repo.recent_messages(lead["id"], self.history_messages)
        ]
        known = {k: lead.get(k) for k in LEAD_FIELDS}
        result = self.agent.respond(history, known)

        changes: dict = {k: v for k, v in result.extracted.items() if v and v != lead.get(k)}
        if changes:
            self.repo.add_event(lead["id"], "fields_extracted", changes)

        merged = {**known, **changes}
        count = self.repo.count_messages(lead["id"]) + 1   # +1 for the reply we are about to send
        score = score_lead(merged, result.intent, count)
        stage = stage_for(score, result.handoff, count)
        if stage != lead.get("stage"):
            self.repo.add_event(lead["id"], "stage_changed", {"from": lead.get("stage"), "to": stage, "score": score})
        if result.handoff:
            self.repo.add_event(lead["id"], "handoff", {"intent": result.intent, "parse_ok": result.parse_ok})

        changes.update({"score": score, "stage": stage, "needs_human": result.handoff,
                        "language": result.language, "last_message_at": _now()})
        self.repo.update_lead(lead["id"], changes)

        out_id = self.sender.send_text(msg.wa_id, result.reply)
        self.repo.add_message(lead["id"], "outbound", result.reply, out_id, "text")
        return {"lead_id": lead["id"], "auto_reply": True, "stage": stage, "score": score}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
