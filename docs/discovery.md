# Dellivery NDR rescue pilot — discovery

## Users and workflow

**Primary users:** customers with a failed COD delivery; the 40-person NDR desk; Dellivery operations leadership; brand operations teams. The customer needs a simple, language-matched path to fix a delivery. The desk needs one queue, a readable conversation timeline, and a way to take over. Leadership needs outcomes they can reconcile to TMS records.

**Today:** courier marks an NDR → records land in a spreadsheet/TMS → desk agents call manually (about 35% reached, often after RTO has started) → staff arrange another slot, correct an address, or record refusal → outcomes are written back inconsistently. The TMS webhook is lossy, so polling remains the source of truth.

## Pilot scope

In scope: poll and paginate open NDRs, optionally accept webhook hints; start a language-aware chat; support reattempt, address correction with pincode serviceability, prepaid switch, RTO/refusal, opt-out, one reminder, and human takeover; write confirmed outcomes to TMS; keep a per-shipment audit timeline; report queue and outcome metrics. The customer channel is a WhatsApp-style web chat simulator for the pilot, not a claim of production WhatsApp delivery.

Out of scope: refunds, discounts, payment collection/link handling, courier dispatch, changing brand policy, unattended RTO for ambiguous responses, and production WhatsApp onboarding. Voice is deferred until chat consent, suppression, and outcome quality are proven.

## Success measures

Baseline from the brief: 18% of COD orders fail first attempt; pilot-brand RTO is 31%; manual reach is about 35%; return cost is ₹150–₹200. Track:

| Measure | Definition | Pilot target |
|---|---|---|
| RTO rate | RTO shipments / eligible pilot shipments | Below 24% in 4 weeks (from 31%) |
| Reattempt success | Successful delivered reattempts / completed reattempts | Above 70% |
| Median time to resolve | First NDR timestamp to confirmed outcome | Under 2 hours |
| Contacted | Unique NDRs receiving a delivered chat message | Report daily; segment by language/reason |
| Rescued | Confirmed non-RTO action later delivered | Report with denominator and matured cohort |
| Cost per rescue | (messaging + model + service cost) / confirmed non-RTO action; report a matured delivered cohort separately | Explain any result above ₹10 |

Week 1 also measures response rate, pincode rejection rate, customer confirmation rate, duplicate write count (must be zero), opt-out suppression (must be 100%), and human takeover rate.

## Risks and controls

- **Dropped webhook / incomplete feed:** scheduled paginated polling is authoritative; webhook is only a latency hint.
- **Flaky TMS / lost write response:** bounded retries, `Retry-After`, per-key rate limiting, deterministic idempotency keys, and timeline reconciliation before considering a new operation.
- **Wrong slot or address:** parse, validate date (IST, today–3 days, not Sunday), check serviceability, summarize, and ask explicit confirmation before writing.
- **Duplicate courier booking:** stable idempotency key for a logical operation; never create a new key to retry the same action.
- **Privacy:** no third-party LLM in the pilot; local deterministic routing/templates. Redact phone, email, and address-like strings from application logs. Keep contact/address only in local operational storage and TMS requests.
- **Abuse / coercion / ambiguity:** calm close on abuse; never argue with refusal; ambiguous intent goes to ops. Never promise refunds, discounts, or free delivery.
- **STOP:** normalize STOP case/punctuation, persist suppression, call TMS opt-out, and block all future outbound messages and reminders.
- **No reply:** at most one reminder, then hand to ops.

The pilot cost estimate is configurable: outbound messages × `OUTBOUND_MESSAGE_COST_INR` plus conversations × `AUTOMATION_COST_PER_CONVERSATION_INR` plus model cost (zero for the deterministic implementation), divided by confirmed non-RTO actions. It is a finance estimate, not a claim of eventual delivery.

## Rollout gates

Start with a small brand cohort and monitored queue. Reconcile every write to TMS, review language and outcome samples daily, and pause automated writes if duplicate writes, opt-out leakage, or incorrect address/slot confirmation occurs. Expand only after week-1 quality and cost are understood.
