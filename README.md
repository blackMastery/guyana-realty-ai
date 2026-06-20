# Guyana Realty AI — WhatsApp lead qualification assistant (MVP)

An AI assistant that answers buyer/renter inquiries on WhatsApp 24/7,
qualifies leads (budget, area, timeline, intent), books viewings, and hands
hot leads to the human estate agent — built for the Guyanese market (no MLS,
GYD/USD pricing, transport/lease title types).

Stack: FastAPI · LangGraph (ReAct agent + SQLite checkpointer) · OpenAI ·
SQLAlchemy/SQLite · WhatsApp Cloud API.

## Project layout

```
app/
  main.py       FastAPI webhook endpoints (Meta verification + message intake)
  agent.py      LangGraph agent: tool loop + per-buyer conversation memory
  tools.py      match_listing, update_lead, finalize_lead, flag_for_human
  prompts.py    THE most important file — qualifier + parser system prompts
  whatsapp.py   Cloud API client (send text, send template, parse webhook)
  db.py         Models: AgentProfile, Listing, Lead, MessageLog
  simulate.py   Console chat — develop without any WhatsApp setup
  debug_helpers.py  DB helpers for the Streamlit debug UI
  config.py     Env config
streamlit_app.py    Browser debug UI (chat, tools, leads, listings)
parser/
  parse_listings.py  CLI: raw WhatsApp listing posts -> structured records
sample_posts.txt     Real-style messy posts to test the parser on
```

## Quick start (no WhatsApp needed)

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # add your OPENAI_API_KEY
python -m app.simulate --seed
python3 -m app.simulate
```

Then chat like a Georgetown renter:

```
buyer> hi is the 3 bedroom in lamaha gardens still available?
buyer> budget is about 250 a month, moving early july
buyer> can i view it saturday?
```

Watch it call `match_listing`, `update_lead`, then `finalize_lead` (in
simulate mode the agent notification is logged to the `messages` table
instead of sent). **Spend your first days here**, iterating on
`app/prompts.py` against realistic conversations — that prompt is 80% of
product quality.

## Debug UI (Streamlit)

Browser-based testing with chat, tool traces, lead inspector, message log,
listings editor, and prompt preview — no WhatsApp required.

```bash
pip install -r requirements-dev.txt   # includes requirements.txt + streamlit
python -m app.simulate --seed          # first time only
python -m streamlit run streamlit_app.py
```

Use `python -m streamlit` (not bare `streamlit`) so the app runs in your
activated venv — a globally installed Streamlit won't have langgraph deps.

Use the sidebar to switch buyer phone (LangGraph thread), reset lead status
(clear `human_takeover`), or start a new conversation. The **Chat** tab shows
tool calls from each turn; **Message log** shows system rows like hot-lead
notifications logged in simulate mode.

Test the listing parser against the included messy sample posts:

```bash
python -m parser.parse_listings sample_posts.txt
# or parse AND load into the demo agent's inventory:
python -m parser.parse_listings sample_posts.txt --save 1
```

## Going live on WhatsApp

1. Create a Meta developer app (developers.facebook.com) → add the WhatsApp
  product. You get a free test number immediately; production needs a new
   number not registered on the WhatsApp app, plus business verification.
2. Copy the token and phone number ID into `.env`.
3. Run the server and expose it:
  ```bash
   uvicorn app.main:app --reload --port 8000
   ngrok http 8000
  ```
4. In Meta's WhatsApp → Configuration, set the webhook URL to
  `https://<ngrok-domain>/webhook`, the verify token to your
   `WHATSAPP_VERIFY_TOKEN`, and subscribe to the `messages` field.
5. Message the test number from your phone. Replies flow through the agent.
6. Create your real agent profile (replace the seed data): set `name`,
  `business_name`, and `phone` (international format, no `+`) — that phone
   receives the hot-lead notifications.

## Things wired in that you shouldn't lose

- **Human takeover**: when `flag_for_human` fires, the lead status becomes
`human_takeover` and the bot goes silent on that thread until you change
the status. Title/legal questions and negotiation always escalate.
- **Currency safety**: listings parsed with an inferred currency are marked
and the agent is instructed not to quote those prices until confirmed.
- **24-hour window**: free-form replies only work within 24h of the buyer's
last message. Proactive follow-ups must use `send_template` with templates
pre-approved in Meta Business Manager — submit 2-3 follow-up templates
early, approval takes time.
- **Multi-tenant ready**: `agent_id` is on every table. To onboard a second
agent, give them their own Cloud API number and route by `phone_number_id`
in `app/main.py:_route_agent_profile`.

## Roadmap (in the order the market will pull you)

1. Scheduled follow-up job (template messages to cold leads after 24/48h)
2. Agent commands on their own WhatsApp ("pause 5926...", "mark #3 gone")
3. Listing ingestion: agents forward their own group posts to the bot
4. Real viewing slots from the agent's calendar
5. Agency tier: org accounts, lead routing, owner pipeline view
6. Matching engine: buyer requirements x listing inventory

## Notes

- Costs: with `gpt-4o-mini` a full qualification conversation costs well
under US$0.01 — try it before defaulting to a bigger model.
- The LangGraph checkpointer (`checkpoints.db`) holds working conversation
state; `MessageLog` is your separate, human-readable audit trail.
- Never let the bot answer transport/lease title questions. In Guyana that
is exactly where a wrong answer costs someone real money.

