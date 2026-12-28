# RelayGate Support Agent — Engineering Overview

This document explains how `relaygate-agent` is architected, secured, tested, and measured for software engineers and Applied AI reviewers.

---

## Architecture & Control Flow

RelayGate is a Python (`uv`) agent built on **Anthropic's Claude SDK (`anthropic==2.25.0`)**, a **unified stdio MCP server (`mcp==2.4.1`, `MCPServer` v2)**, **BM25 section-level retrieval**, **SQLite (WAL mode)**, and **deterministic Python guardrails** enforced outside the LLM.

1. **Input Boundary (`src/relaygate/guardrails/input_guard.py`)**
   - Redacts API keys (`rg_live_`, `sk-ant-`, `AKIA`, `ghp_`, `Bearer`), SSNs, Luhn-checked credit cards (including trailing CVVs), and email addresses before text reaches the model.
   - Applies Unicode NFKC normalization and strips zero-width characters before running prompt-injection regex checks (including `<untrusted_customer_query>` delimiter breakouts).
2. **Complexity-Based Model Router (`src/relaygate/agent.py`)**
   - Defaults routine factual lookups to **`claude-haiku-4-5`**.
   - Routes high-risk or multi-hop queries (SLA credits/refunds, active outages/`529`, ZDR/legal, deprecations, old-doc conflicts, cross-tenant `acct_*` mentions, prompt injection, exposed secrets, or queries > 220 chars) to **`claude-sonnet-4-6`**.
3. **Caller-Isolated MCP Boundary (`src/relaygate/mcp_client.py` + `mcp_server.py`)**
   - Spawns `python -m relaygate.mcp_server` over stdio JSON-RPC using a **minimal child env allowlist** (`AUTO_CREDIT_CAP_USD`, `RELAYGATE_DB_PATH`, `RELAYGATE_AUTO_SEED`) so `ANTHROPIC_API_KEY` never enters the subprocess.
   - Strips `caller_account_id` and `caller_role` from all LLM-facing JSON schemas, fails closed on uninitialized or unknown tool calls, and overwrites caller identity with the trusted session context on every call.
   - Exposes 9 tools: `search_docs`, `get_doc_section`, `load_skill`, `get_account_profile`, `get_invoices`, `list_active_incidents`, `calculate_sla_credit`, `issue_sla_credit`, and `create_escalation_ticket`.
4. **Prompt Caching & Structured Outputs**
   - Static system prompt + doc catalog + Skills frontmatter catalog + tool definitions use `cache_control: {"type": "ephemeral"}`.
   - Verified via `client.messages.count_tokens()`: **`4,873` tokens on Haiku 4.5** / **`4,874` on Sonnet 4.6** (clearing Haiku 4.5's `4,096`-token minimum cache threshold).
   - Final responses use **`output_config.format`** (`type: "json_schema"`, strict `additionalProperties: false`) validated by Pydantic (`AgentAnswer`, `extra="forbid"`, `allow_inf_nan=False`).
   - Blocking SDK calls run via `anyio.to_thread.run_sync` so FastAPI stays responsive.
5. **Deterministic Policy, Budget & Output Guardrails**
   - **`policy_guard.py`**: Tenant isolation (rejects empty IDs and unknown roles), `NaN`/`Inf`/`bool` rejection, `Decimal` (`ROUND_HALF_UP`) cent-exact SLA verification, hard `$500.00` auto-credit cap, per-tenant scoped idempotency keys, pre-DB injection write blocking, and SQLite `audit_log`.
   - **`database.py`**: SQLite WAL mode (`busy_timeout=30000`), `UNIQUE(account_id, incident_id)`, `CHECK (amount_usd > 0)`, and active-incident exclusion (`status != 'resolved'`).
   - **`output_guard.py`**: Verifies every cited `chunk_id` actually came from retrieved tool results in the current run, strips fabricated citations, flags unacknowledged superseded docs (negation-aware), redacts accidental secrets in model text, and forces escalation on low confidence (`< 0.65`), empty citations, or policy denials.
   - **`loop_guard.py`**: Enforces pre-call `max_turns`, `max_tool_calls`, and `max_cost_usd` stops (rejecting `NaN`/negative costs and avoiding `round()` microdollar underflow).
6. **Progressive-Disclosure Agent Skills (`skills/*/SKILL.md`)**
   - Only YAML frontmatter (`name`, `description`) sits in the cached system prompt. Full runbooks (`sla-credit-triage`, `incident-escalation`, `deprecation-migration`) load on demand via `load_skill`, protected by `_SAFE_NAME_RE` and symlink/path-traversal checks.
7. **Evaluation & Offline Replay**
   - `mock_backend.py` swaps out only the Claude API completion while still executing the real stdio MCP server, BM25 index, SQLite DB, and guardrails.
   - `evals/run_eval.py` isolates each of the 20 golden cases in a fresh temp SQLite DB, runs deterministic assertions (gating CI non-zero on failure), checks `must_not_contain` across the full serialized `RunTrace`, and supports optional Haiku LLM-as-judge grading (`evals/judge.py`).

---

## Testing & Review Process

- Built in **6 phases using strict TDD**, followed by an **independent `code-reviewer` audit after every phase**.
- **44/44 pytest tests** pass (unit, security-regression, real stdio MCP subprocess round-trip, mocked Claude SDK integration, and FastAPI CSRF/TrustedHost/validation checks).
- **`ruff check src tests evals`** passes with zero warnings or errors.
- Live 20-case golden eval progressed **15/20 (v1) -> 19/20 (v2) -> 20/20 (100.0%, v3)** with **0 regressions**, **20/20 judge-graded (4.95 Faithfulness / 4.95 Policy / 5.00 Tone)**, and **`63.9%` cache-read share** (`330,324` read / `19,885` write), cutting v3 agent API spend from **$1.7373** (no cache) to **$1.0018** (**42.3% savings**).
