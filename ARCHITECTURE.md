# Dellivery Rescue architecture

```mermaid
flowchart LR
  TMS[Sandbox TMS] -->|poll or webhook hint| API[FastAPI service]
  API --> Agent[Deterministic conversation state machine]
  Agent --> Chat[Customer web simulator]
  Agent -->|confirmed action, idempotency key| TMS
  API --> DB[(SQLite: conversations, messages, timeline, operations, brand policy)]
  Ops[Rescue Desk] <-->|queue, takeover, operator reply| API
```

## Data and safety

- `conversations` stores NDR identity, language, state, pending confirmation and outcome.
- `messages` stores the conversation transcript. `timeline` stores shipment events with PII scrubbing.
- `operations` tracks write attempts under deterministic per-shipment/action/conversation keys.
- `brand_configs` stores tone, allowed actions and supported languages, with safe defaults for unconfigured brands.
- Customer web is a simulator, not a WhatsApp integration. Operator UI has no authentication and is pilot-only.

## Trade-offs and limits

Intent parsing and reply templates are deterministic. No runtime LLM is called; this avoids sending customer text to third-party AI logs and keeps shipment mutations behind explicit confirmation. The 300-case replay checks the actual engine against the supplied fixture labels, not eventual delivery outcomes. SQLite, the limiter and tenant-key mapping are single-process pilot choices. A Render Free Blueprint is included; its SQLite filesystem is ephemeral, and the operator console has no authentication. Shared rate limiting, durable production storage, operator authentication and real messaging-channel integration remain outside this pilot implementation.
