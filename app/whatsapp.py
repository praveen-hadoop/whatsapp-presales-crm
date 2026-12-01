"""WhatsApp Cloud API helpers: webhook signature check, payload parsing, sending."""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

import httpx


@dataclass
class InboundMessage:
    wa_message_id: str
    wa_id: str              # sender's number
    profile_name: str | None
    msg_type: str
    text: str               # text body, or a placeholder for non-text messages
    timestamp: int


def verify_signature(app_secret: str, raw_body: bytes, header_value: str | None) -> bool:
    """Validate Meta's X-Hub-Signature-256 header (sha256=<hex hmac of the raw body>)."""
    if not app_secret or not header_value or not header_value.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value.removeprefix("sha256="))


def parse_webhook(payload: dict) -> list[InboundMessage]:
    """Extract user messages from a webhook payload. Status updates (sent/delivered/read) are ignored."""
    out: list[InboundMessage] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                mtype = m.get("type", "unknown")
                if mtype == "text":
                    text = m.get("text", {}).get("body", "")
                elif mtype == "button":
                    text = m.get("button", {}).get("text", "")
                elif mtype == "interactive":
                    inter = m.get("interactive", {})
                    reply = inter.get("button_reply") or inter.get("list_reply") or {}
                    text = reply.get("title", "")
                else:
                    text = f"[{mtype} message]"
                out.append(InboundMessage(
                    wa_message_id=m.get("id", ""),
                    wa_id=m.get("from", ""),
                    profile_name=names.get(m.get("from")),
                    msg_type=mtype,
                    text=text,
                    timestamp=int(m.get("timestamp", 0) or 0),
                ))
    return out


class WhatsAppClient:
    def __init__(self, access_token: str, phone_number_id: str, api_version: str = "v21.0", timeout: float = 15.0):
        self._url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
        self._headers = {"Authorization": f"Bearer {access_token}"}
        self._timeout = timeout

    def send_text(self, to: str, body: str) -> str | None:
        """Send a text reply. Returns the outbound WhatsApp message id."""
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {"preview_url": True, "body": body[:4096]},
        }
        r = httpx.post(self._url, json=payload, headers=self._headers, timeout=self._timeout)
        r.raise_for_status()
        return (r.json().get("messages") or [{}])[0].get("id")
