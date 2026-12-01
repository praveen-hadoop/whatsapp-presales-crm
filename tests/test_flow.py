import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from app.agent import PresalesAgent
from app.config import ROOT, Settings, load_business
from app.main import create_app
from app.repo import InMemoryRepository
from app.scoring import score_lead, stage_for
from app.service import ConversationService
from app.whatsapp import InboundMessage, parse_webhook, verify_signature

BUSINESS = load_business(ROOT / "config" / "business.json")


class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        return self.replies.pop(0)


class FakeSender:
    def __init__(self):
        self.sent = []

    def send_text(self, to, body):
        self.sent.append((to, body))
        return f"wamid.out{len(self.sent)}"


def llm_json(reply, intent="question", handoff=False, **extracted):
    return json.dumps({"reply": reply, "language": "en", "intent": intent, "handoff": handoff,
                       "extracted": extracted})


def msg(text, mid, wa_id="97455550000", name="Sara"):
    return InboundMessage(wa_message_id=mid, wa_id=wa_id, profile_name=name, msg_type="text", text=text, timestamp=0)


def make_service(replies):
    repo, sender, llm = InMemoryRepository(), FakeSender(), ScriptedLLM(replies)
    return ConversationService(repo, PresalesAgent(llm, BUSINESS), sender), repo, sender, llm


# ---------- webhook parsing & security ----------

SAMPLE = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
    "contacts": [{"wa_id": "97455550000", "profile": {"name": "Sara"}}],
    "messages": [{"from": "97455550000", "id": "wamid.1", "timestamp": "1764590000",
                  "type": "text", "text": {"body": "Hi, how much is social media management?"}}]}}]}]}


def test_parse_text_message():
    [m] = parse_webhook(SAMPLE)
    assert m.wa_id == "97455550000" and m.profile_name == "Sara"
    assert m.text.startswith("Hi, how much")


def test_parse_ignores_status_updates():
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.x", "status": "read"}]}}]}]}
    assert parse_webhook(payload) == []


def test_signature_check():
    body = b'{"a":1}'
    good = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert verify_signature("secret", body, good)
    assert not verify_signature("secret", body, "sha256=deadbeef")
    assert not verify_signature("secret", body, None)
    assert not verify_signature("", body, good)


# ---------- scoring ----------

def test_scoring_rules():
    assert score_lead({}, None, 1) == 0
    full = {"name": "Sara", "business_name": "Cafe", "service_interest": "ads", "budget": "500", "timeline": "asap"}
    assert score_lead(full, "book_call", 6) == 100
    assert stage_for(80, False, 5) == "hot"
    assert stage_for(55, False, 5) == "qualified"
    assert stage_for(10, False, 3) == "engaged"
    assert stage_for(90, True, 3) == "handoff"


# ---------- conversation flow ----------

def test_first_message_creates_lead_and_replies():
    svc, repo, sender, _ = make_service([llm_json("Hi Sara! Social media starts at USD 400/month. What's your business?",
                                                  intent="pricing", service_interest="Social media management")])
    out = svc.handle(msg("How much is social media management?", "wamid.1"))
    lead = next(iter(repo.leads.values()))
    assert out["auto_reply"] and sender.sent[0][0] == "97455550000"
    assert lead["service_interest"] == "Social media management"
    assert [m["direction"] for m in repo.messages] == ["inbound", "outbound"]
    assert any(e["event"] == "fields_extracted" for e in repo.events)


def test_duplicate_webhook_is_ignored():
    svc, repo, sender, _ = make_service([llm_json("Hello!")])
    svc.handle(msg("Hi", "wamid.dup"))
    assert svc.handle(msg("Hi", "wamid.dup")) is None
    assert len(sender.sent) == 1


def test_lead_becomes_hot_over_conversation():
    svc, repo, sender, _ = make_service([
        llm_json("Great! What's your business called?", intent="question", name="Sara", service_interest="Google ads"),
        llm_json("Thanks! What budget and timeline?", business_name="Sara's Cafe"),
        llm_json("Perfect, book here: https://cal.example.com", intent="book_call", budget="USD 600/month", timeline="this week"),
    ])
    svc.handle(msg("I'm Sara, I need Google ads", "m1"))
    svc.handle(msg("Business is Sara's Cafe", "m2"))
    out = svc.handle(msg("About 600 a month, want to start this week", "m3"))
    lead = next(iter(repo.leads.values()))
    assert out["stage"] == "hot" and lead["score"] >= 75
    assert lead["budget"] == "USD 600/month"


def test_handoff_stops_auto_replies():
    svc, repo, sender, _ = make_service([llm_json("Connecting you to the team.", intent="other", handoff=True)])
    svc.handle(msg("I want to speak to a person", "h1"))
    lead = next(iter(repo.leads.values()))
    assert lead["needs_human"] and lead["stage"] == "handoff"
    out = svc.handle(msg("Hello?", "h2"))          # no LLM reply queued: must not call the model
    assert out["auto_reply"] is False and len(sender.sent) == 1


def test_bad_llm_output_falls_back_to_handoff():
    svc, repo, sender, _ = make_service(["this is not json"])
    svc.handle(msg("hi", "b1"))
    lead = next(iter(repo.leads.values()))
    assert lead["needs_human"] and sender.sent[0][1] == BUSINESS["handoff_message"]


def test_history_and_known_facts_reach_the_model():
    svc, repo, sender, llm = make_service([llm_json("Hi!", name="Sara"), llm_json("Noted.")])
    svc.handle(msg("I'm Sara", "k1"))
    svc.handle(msg("I run a cafe", "k2"))
    system, *history = llm.calls[1]
    assert "name=Sara" in system["content"]
    assert [h["role"] for h in history] == ["user", "assistant", "user"]


# ---------- HTTP layer ----------

def test_webhook_endpoints():
    settings = Settings(wa_verify_token="tok", wa_app_secret="secret")
    svc, repo, sender, _ = make_service([llm_json("Hello Sara!")])
    client = TestClient(create_app(settings, svc))

    r = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "tok", "hub.challenge": "42"})
    assert r.status_code == 200 and r.text == "42"
    assert client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "no"}).status_code == 403

    body = json.dumps(SAMPLE).encode()
    assert client.post("/webhook", content=body, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 401

    sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    r = client.post("/webhook", content=body,
                    headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    assert r.status_code == 200 and r.json() == {"received": 1}
    assert sender.sent and sender.sent[0][1] == "Hello Sara!"   # background task ran


def test_simulator_conversation_reaches_hot_then_handoff():
    from app.config import Settings

    c = TestClient(create_app(Settings(llm_api_key="", demo_use_llm=False)))
    assert c.get("/").status_code == 200
    assert c.get("/api/demo/config").json()["responder"] == "rules"

    state = {"history": [], "fields": {}, "stage": None}
    def turn(text):
        state["history"].append({"role": "user", "content": text})
        a = c.post("/api/demo/chat", json=state).json()
        state["history"].append({"role": "assistant", "content": a["reply"]})
        state["fields"], state["stage"] = a["fields"], a["stage"]
        return a

    a = turn("Hi, how much do Google ads cost?")
    assert a["fields"]["service_interest"] == "Google & Meta ads" and "300" in a["reply"]
    turn("I'm Sara, my business is called Bloom Bakery")
    turn("Budget around $600 per month")
    a = turn("Can we start next week? Please book a call")
    assert a["stage"] == "hot" and "cal.example.com" in a["reply"]
    assert a["fields"]["name"] == "Sara" and a["fields"]["business_name"] == "Bloom Bakery"
    a = turn("Can I talk to a real person?")
    assert a["handoff"] and a["stage"] == "handoff"


def test_webhook_processes_inline_when_configured():
    settings = Settings(wa_verify_token="tok", wa_app_secret="secret", process_inline=True)
    svc, repo, sender, _ = make_service([llm_json("Hello Sara!")])
    client = TestClient(create_app(settings, svc))
    body = json.dumps(SAMPLE).encode()
    sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    r = client.post("/webhook", content=body, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    assert r.status_code == 200 and sender.sent[0][1] == "Hello Sara!"   # replied before the 200
