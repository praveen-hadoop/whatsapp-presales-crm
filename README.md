# WhatsApp Pre-Sales CRM

An open-source starter for businesses that sell over WhatsApp: an AI assistant answers inbound leads in seconds, learns what they need one question at a time, scores them, and hands hot or tricky conversations to a human. Every message and every change to a lead is stored in **Supabase**, so sales has a real CRM instead of a phone full of chats.

**Live simulator:** https://whatsapp-presales-crm.vercel.app (play the customer; no keys, nothing stored)

> This is a generic template. The business in `config/business.json` ("Northstar Digital") is fictional; swap in your own services, prices and booking link.

## How it works

```mermaid
sequenceDiagram
    participant C as Customer (WhatsApp)
    participant M as Meta Cloud API
    participant W as Webhook (FastAPI)
    participant DB as Supabase
    participant L as LLM
    C->>M: "How much are Google ads?"
    M->>W: POST /webhook (signed)
    W->>W: verify X-Hub-Signature-256, ack 200 immediately
    W->>DB: dedupe by message id, upsert lead, store inbound message
    W->>L: system prompt (services, prices, known facts) + recent history
    L-->>W: JSON {reply, intent, handoff, extracted fields}
    W->>W: deterministic score + stage (new → engaged → qualified → hot / handoff)
    W->>DB: update lead, log lead_events
    W->>M: send reply
    M->>C: "Ads start at USD 300/month + spend. What's your business?"
```

## What makes it production-minded

| Concern | Approach |
|---|---|
| **Fake or replayed webhooks** | Every POST is checked against Meta's `X-Hub-Signature-256` HMAC; unsigned requests get 401. |
| **WhatsApp retries the same webhook** | Messages are de-duplicated on the WhatsApp message id (unique column + check), so a lead never gets two replies. |
| **Meta's timeout** | On a long-running server the webhook acknowledges with 200 immediately and replies in a background task; on serverless it replies first (a few seconds, well inside Meta's limit) so the work isn't frozen mid-flight. |
| **The model says something wrong** | The model only writes the reply and extracts facts as JSON. Unparseable output falls back to a polite human-handoff message, never raw model text. Prices come only from `business.json`. |
| **Trustworthy scoring** | Lead score is plain rules in `app/scoring.py` (service + budget + timeline + urgency + intent), not an LLM opinion, so sales can audit and tune it. |
| **Humans stay in control** | Requests for a person, complaints, custom quotes or out-of-scope asks set `needs_human`; the bot then stops auto-replying for that lead. |
| **Audit trail** | `lead_events` records every extracted field, stage change and handoff. |
| **Vendor lock-in** | Any OpenAI-compatible endpoint works (`LLM_BASE_URL`). Storage sits behind a small `Repository` interface (Supabase or in-memory). |
| **Multilingual** | The assistant replies in the customer's language (English and Hindi configured by default). |

## Quick start

```bash
git clone https://github.com/praveen-hadoop/whatsapp-presales-crm.git
cd whatsapp-presales-crm
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q                      # 13 tests, no keys needed

cp .env.example .env           # fill in WhatsApp, Supabase and LLM settings
uvicorn app.main:app --port 8000   # open http://localhost:8000 for the simulator
```

1. **Database:** create a Supabase project and run `supabase/migrations/001_init.sql` (SQL editor or `supabase db push`). It creates `leads`, `messages`, `lead_events`, row-level security and a `lead_pipeline` view for a dashboard.
2. **WhatsApp:** in Meta for Developers, add the WhatsApp product, then set the webhook URL to `https://<your-host>/webhook` with your `WA_VERIFY_TOKEN`, and subscribe to `messages`. For local testing expose port 8000 with a tunnel (e.g. `cloudflared` or `ngrok`).
3. **Business:** edit `config/business.json` with your services, starting prices, booking link and hours.

Leave `SUPABASE_URL` empty to run with the in-memory store while you test the conversation.

### Browser simulator

`/` serves a WhatsApp-style simulator: you play the customer and watch the lead card (fields, score, stage) and the `lead_events` log update on every turn. It uses the same agent JSON contract, scoring and stage rules as the webhook, but never sends WhatsApp messages or writes to the database. By default its replies come from a small rule-based responder (`app/demo.py`), so a public demo costs nothing; set `DEMO_USE_LLM=true` to use the configured model instead.

### Deploying on Vercel

`app/main.py` exposes `app`, so Vercel deploys it as a Python function with no extra config. Add the variables from `.env.example` in the project settings, then use `https://<project>.vercel.app/webhook` as the Meta webhook URL. On Vercel (`VERCEL=1`) the reply is generated before the webhook is acknowledged (`PROCESS_INLINE`), because a serverless function can be frozen once its response is sent; on a long-running server the reply runs as a background task after the 200.

## Project layout

```
app/
  main.py        FastAPI: GET /webhook (verification), POST /webhook (signed), /health, simulator API
  demo.py        rule-based responder + one simulated turn for the browser demo
  service.py     conversation flow: dedupe → lead → history → agent → score → reply → log
  agent.py       prompt + JSON contract; OpenAI-compatible client; safe fallback
  scoring.py     deterministic lead scoring and stage rules
  whatsapp.py    signature check, webhook parsing, send API
  repo.py        Supabase and in-memory repositories
web/index.html   browser simulator
config/business.json
supabase/migrations/001_init.sql
tests/test_flow.py
```

## Roadmap

- Staff dashboard on the `lead_pipeline` view (assign owner, take over a chat, reply as a human)
- Follow-up nudges for leads that go quiet (WhatsApp template messages)
- Push hot leads to email/Slack the moment they score above a threshold
- Conversation evals: a scripted set of customer chats checked for correct facts, tone and handoffs

## License

MIT. See [LICENSE](LICENSE).

---
Built by **Praveen Kumar Medipally** · [LinkedIn](https://www.linkedin.com/in/praveenkumarmedipally/)
