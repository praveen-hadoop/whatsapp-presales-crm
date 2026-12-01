"""Deterministic lead scoring.

The LLM extracts facts; it does NOT decide the score. Scoring is plain,
auditable rules, so sales can trust it and tune it without prompt changes.
"""
from __future__ import annotations

STAGES = ("new", "engaged", "qualified", "hot", "handoff")

WEIGHTS = {
    "service_interest": 25,
    "budget": 25,
    "timeline": 20,
    "business_name": 10,
    "name": 10,
}
URGENT_WORDS = ("asap", "urgent", "this week", "immediately", "today", "tomorrow", "jaldi", "turant")
HIGH_INTENT = {"pricing", "book_call", "ready_to_buy"}


def score_lead(fields: dict, intent: str | None, message_count: int) -> int:
    score = sum(w for k, w in WEIGHTS.items() if (fields.get(k) or "").strip())
    timeline = (fields.get("timeline") or "").lower()
    if any(w in timeline for w in URGENT_WORDS):
        score += 10
    if intent in HIGH_INTENT:
        score += 10
    if message_count >= 4:
        score += 5          # engaged conversation
    return max(0, min(100, score))


def stage_for(score: int, needs_human: bool, message_count: int) -> str:
    if needs_human:
        return "handoff"
    if score >= 75:
        return "hot"
    if score >= 50:
        return "qualified"
    if message_count >= 2:
        return "engaged"
    return "new"
