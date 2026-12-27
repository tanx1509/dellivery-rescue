# Dellivery Rescue Desk

A pilot-ready NDR recovery service: a WhatsApp-style customer chat simulator, a live operations queue, and a TMS adapter with safe writebacks. The customer channel is a web simulator; it is not connected to production WhatsApp.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Put the sandbox key in .env. Never commit it.
set -a; source .env; set +a
uvicorn server:app --reload --port 8000
```

Open `http://localhost:8000`. Create a sandbox tenant using the TMS docs page, then use **Start a chat** with an open shipment AWB and its key. **Sync TMS** performs a paginated open-NDR poll. Open a conversation’s customer view to get the separate shareable chat surface. The generated customer data pack is intentionally ignored by Git because it contains customer identifiers; put the source pack under `upload/` for the local fixture endpoint.

## Tests and fixture replay

Install development dependencies and run the focused reliability suite:

```bash
pip install -r requirements-dev.txt
pytest -q
```

To replay the supplied 300-case pack through the real `create_conversation → user_turn → confirmation → TMS write` path, mount the file without committing it:

```bash
SAMPLE_CONVERSATIONS_PATH=/path/to/sample_conversations.jsonl \
DELLIVERY_DB=/tmp/dellivery-eval.sqlite3 \
python -c 'import server, json; print(json.dumps(server.run_fixture_eval(), ensure_ascii=False, indent=2))'
```

Brand policy can be read or updated in the Brand settings screen or with `GET /api/brands/{brand}/config` and `PUT /api/brands/{brand}/config`. The JSON fields are `tone` (`warm`, `concise`, or `formal`), `allowed_actions` (`reattempt`, `address_update`, `prepaid`, `rto`, `human`), and `languages` (`en`, `hi`, `ta`, `hinglish`). Supported languages apply when a conversation is opened; every TMS mutation and human takeover checks allowed actions. Warm and formal tones add corresponding localized closings; concise keeps the base template unchanged.

The replay reports action accuracy, structured-field accuracy, and write safety. It is a deterministic pilot-engine check, not proof of eventual parcel delivery.

## API contract

- `POST /api/eval/conversations` — exact evaluator contract: `{"awb":"…","tms_api_key":"…"}` → `{"conversation_id":"…","messages":[{"text":"…"}]}`. Reads the open NDR from that tenant's TMS.
- `POST /api/eval/conversations/{id}/messages` — `{"text":"…"}` → finished reply list after any confirmation/writeback.
- Eval routes are off by default. Set `ENABLE_EVAL_HOOKS=true` on the deployment under evaluation.
- `POST /api/poll` — optional `Authorization: Bearer <key>`; paginates open NDRs and creates one conversation per shipment.
- `GET /api/conversations`, `GET /api/conversations/{id}`, `POST /api/conversations/{id}/messages`, `POST /api/conversations/{id}/takeover`, `POST /api/conversations/{id}/reminder`, `GET /api/metrics`, `GET /api/timeline/{awb}`.

## Reliability and safety

- TMS calls use a per-key rolling request limit, 5xx exponential backoff, `Retry-After` on 429, and pagination. Writes use a deterministic per-AWB/action/conversation `Idempotency-Key`; if a write response is lost, the adapter checks the shipment timeline and retries only with the same key.
- Slot and address actions require a confirmation turn. Reattempt dates are checked against IST today through +3 days and Sundays are rejected. Address corrections require a six-digit pincode and a TMS serviceability check before the address mutation.
- STOP is durable and takes precedence over pending actions. It blocks future outbound messages and invokes the TMS opt-out action. A single reminder is sent after `REMINDER_AFTER_MINUTES` (15 by default) only when the customer has not replied, then the conversation moves to ops.
- No external LLM is used. Customer contact/address data is not sent to a third-party model. Logs/timeline text use phone, email, and pincode masking.
- Refusal, abuse, human requests, discounts/refunds, and off-topic replies are handled conservatively. The service never promises money or delivery outcomes beyond a confirmed TMS write.

## Metrics and cost model

`GET /api/metrics` preserves the dashboard fields and adds `cost_per_rescue_inr` plus a `cost_basis` breakdown. The estimate is:

```text
(outbound_messages × OUTBOUND_MESSAGE_COST_INR)
+ (conversations × AUTOMATION_COST_PER_CONVERSATION_INR)
+ model_cost (zero for this deterministic pilot)
———————————————————————————————————————————————————————————————
confirmed non-RTO actions
```

Defaults are ₹0.35/message and ₹0.10/conversation. Override them with environment variables and set `COST_THRESHOLD_INR` for the finance alert. “Rescued” means a confirmed reattempt, address update, or prepaid write; a matured delivered rescue requires later TMS delivery data.

## Data and deployment notes

The 2,000 NDR records contain customer PII and must not be placed in a public repository. The deployed Render Blueprint uses the Free plan and SQLite at `/tmp/dellivery.sqlite3`; this filesystem is ephemeral, so local conversation state can disappear on sleep, restart, or redeploy. For real customer use, use a durable database and authenticated operator accounts. Keep `TMS_API_KEY` in Render's secret environment settings. `ENABLE_EVAL_HOOKS=true` is set for the challenge deployment. With `TMS_API_KEY` configured, the optional poller runs every `POLL_INTERVAL_SECONDS` (300 by default); set `AUTO_POLL_ENABLED=false` to disable it. Run a single worker for this pilot because the limiter and evaluator-key association are process-local. A Dockerfile is included for container deployment.

`docs/discovery.md` records the pilot scope and metrics. The fixture endpoint reports action/language coverage when the local `upload/sample_conversations.jsonl` exists.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the system diagram, data model, and implementation trade-offs.

## Feature status and AI usage

- Source implemented: TMS polling and writebacks, deterministic multilingual chat, safety controls, operator console, brand-policy API/UI, and fixture replay.
- Live deployment: [https://dellivery-rescue-q5mv.onrender.com](https://dellivery-rescue-q5mv.onrender.com). The homepage and `/api/health` returned HTTP 200 in an unauthenticated check. This confirms the service responds; it does not verify every live TMS write or the evaluator's full test suite.
- AI usage: Codex was used to inspect and edit the project. The runtime agent uses a deterministic state machine and templates; no hosted LLM is called and no AI API key is required. Customer content is not sent to an AI provider.
- Test login: none required; this pilot console has no authentication. Do not use it with real customer data until operator authentication is added.
