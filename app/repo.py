"""Storage layer. SupabaseRepository for production, InMemoryRepository for tests
and local demos. Both expose the same small interface."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Protocol


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Repository(Protocol):
    def message_exists(self, wa_message_id: str) -> bool: ...
    def get_or_create_lead(self, wa_id: str, profile_name: str | None) -> dict: ...
    def update_lead(self, lead_id: str, changes: dict) -> dict: ...
    def add_message(self, lead_id: str, direction: str, body: str, wa_message_id: str | None, msg_type: str) -> None: ...
    def recent_messages(self, lead_id: str, limit: int) -> list[dict]: ...
    def count_messages(self, lead_id: str) -> int: ...
    def add_event(self, lead_id: str, event: str, details: dict) -> None: ...


class InMemoryRepository:
    def __init__(self):
        self.leads: dict[str, dict] = {}
        self.messages: list[dict] = []
        self.events: list[dict] = []

    def message_exists(self, wa_message_id: str) -> bool:
        return any(m["wa_message_id"] == wa_message_id for m in self.messages if wa_message_id)

    def get_or_create_lead(self, wa_id: str, profile_name: str | None) -> dict:
        for lead in self.leads.values():
            if lead["wa_id"] == wa_id:
                return lead
        lead = {"id": str(uuid.uuid4()), "wa_id": wa_id, "profile_name": profile_name, "score": 0,
                "stage": "new", "needs_human": False, "language": "en", "created_at": _now()}
        self.leads[lead["id"]] = lead
        return lead

    def update_lead(self, lead_id: str, changes: dict) -> dict:
        self.leads[lead_id].update(changes)
        return self.leads[lead_id]

    def add_message(self, lead_id, direction, body, wa_message_id, msg_type="text"):
        self.messages.append({"lead_id": lead_id, "direction": direction, "body": body,
                              "wa_message_id": wa_message_id, "msg_type": msg_type, "created_at": _now()})

    def recent_messages(self, lead_id, limit):
        return [m for m in self.messages if m["lead_id"] == lead_id][-limit:]

    def count_messages(self, lead_id):
        return sum(m["lead_id"] == lead_id for m in self.messages)

    def add_event(self, lead_id, event, details):
        self.events.append({"lead_id": lead_id, "event": event, "details": details, "created_at": _now()})


class SupabaseRepository:
    def __init__(self, url: str, service_key: str):
        from supabase import create_client  # imported lazily so tests don't need it

        self.db = create_client(url, service_key)

    def message_exists(self, wa_message_id: str) -> bool:
        if not wa_message_id:
            return False
        r = self.db.table("messages").select("id").eq("wa_message_id", wa_message_id).limit(1).execute()
        return bool(r.data)

    def get_or_create_lead(self, wa_id: str, profile_name: str | None) -> dict:
        r = self.db.table("leads").select("*").eq("wa_id", wa_id).limit(1).execute()
        if r.data:
            return r.data[0]
        r = self.db.table("leads").upsert({"wa_id": wa_id, "profile_name": profile_name},
                                          on_conflict="wa_id").execute()
        return r.data[0]

    def update_lead(self, lead_id: str, changes: dict) -> dict:
        r = self.db.table("leads").update(changes).eq("id", lead_id).execute()
        return r.data[0] if r.data else changes

    def add_message(self, lead_id, direction, body, wa_message_id, msg_type="text"):
        self.db.table("messages").insert({"lead_id": lead_id, "direction": direction, "body": body,
                                          "wa_message_id": wa_message_id, "msg_type": msg_type}).execute()

    def recent_messages(self, lead_id, limit):
        r = (self.db.table("messages").select("direction, body, created_at").eq("lead_id", lead_id)
             .order("created_at", desc=True).limit(limit).execute())
        return list(reversed(r.data or []))

    def count_messages(self, lead_id):
        r = self.db.table("messages").select("id", count="exact").eq("lead_id", lead_id).execute()
        return r.count or 0

    def add_event(self, lead_id, event, details):
        self.db.table("lead_events").insert({"lead_id": lead_id, "event": event, "details": details}).execute()
