# ClashBolt AI Outbound Data Boundary

## Principle
ClashBolt executes model suggestions strictly against a **loopback Ollama endpoint (`http://127.0.0.1:11434/api/generate`)** with `trust_env=False` and `follow_redirects=False`. No data leaves the local host to third-party LLM providers.

## Allowed Outbound Data Keys (`local-inventory-plan-v1`)
Only deterministic metadata keys listed in `backend/clashbolt/prompts/local_inventory_plan_v1.json` are permitted in `data_payload`:
- `contract`
- `target_id`
- `target_revision`
- `oracle_sha256`
- `fixture_variant` (`racy` | `locked`)
- `possible_schedules` (`["overlap", "serial"]`)
- `known_operations` (`["a.read", "b.read", "a.commit", "b.commit"]`)

## Redacted / Prohibited Data
- All PostgreSQL DSNs (`postgresql://...`), passwords, session cookies, tokens, operator credentials, and arbitrary stack traces are **excluded by allowlist** and scrubbed by regex/key redaction before assembly.
- Unallowlisted keys supplied by callers are dropped (`redact_outbound_payload`).
- Prompt payloads and raw model responses are never logged cleanly into JSON logs (`logging_utils.py`); only structured metadata (`model_policy_sha256`, `estimated_tokens`, `model_tokens_used`, `model_status`) is emitted.
