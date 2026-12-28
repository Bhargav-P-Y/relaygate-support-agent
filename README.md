# RelayGate Support & Incident Triage Agent

An end-to-end **Enterprise AI Gateway support and incident triage agent** built with the **Anthropic Claude SDK (`anthropic==2.25.0`)**, a **unified stdio MCP server (`mcp==2.4.1`)**, **progressive-disclosure Agent Skills**, **defense-in-depth deterministic guardrails**, **ephemeral prompt caching**, **strict JSON structured outputs (`output_config`)**, and a **20-case golden evaluation suite** with live Claude-as-judge scoring.

Designed as a production-minded reference build for **Anthropic's Applied AI Associate** role: one complete, runnable system that solves a real daily support/SE/ops workflow and documents honestly where the model succeeded and where it failed.

---

## The Customer Problem

Enterprise AI platform support, solutions engineering, and ops teams repeatedly triage the same high-stakes questions across:
- **Conflicting & versioned documentation** (`rate_limits_v1_legacy` superseded by `rate_limits_v2`)
- **Tier-gated compliance rules** (Zero Data Retention requires `enterprise` + signed addendum—and still excludes Batch API artifacts and abuse-monitoring holds)
- **Financial policy math** (uptime SLA credit bands, scheduled maintenance exclusions, `$500.00` auto-credit cap, mandatory Finance approval for cash refunds)
- **Active incident response** (live SEV1/SEV2 outages, HTTP `529` retry guidance, structured escalation tickets)
- **Adversarial & messy inputs** (leaked `rg_live_` API keys, credit cards, SSNs, prompt injections, cross-tenant snooping)

---

## Architecture

```mermaid
flowchart TD
    User["User (CLI / FastAPI Web UI / Eval Runner)"] --> InGuard["Input Guardrails (PII/Secret Redaction + Injection Detection)"]
    InGuard --> Router["Model Router (Haiku 4.5 Default -> Sonnet 4.6 Complex/Risk)"]
    Router --> Agent["Agent Orchestrator (Claude SDK + Prompt Caching + LoopGuard)"]
    Agent <-->|"stdio JSON-RPC"| MCP["Unified MCP Server (MCPServer v2 - 9 Tools)"]
    MCP --> Docs["BM25 Doc Index (12 Enterprise Docs w/ Traps)"]
    MCP --> Skills["Agent Skills (3 SKILL.md Runbooks)"]
    MCP --> Policy["Tool PolicyGuard (Tenant Isolation, $500 Cap, Decimal Math)"]
    Policy --> DB["SQLite Ops DB (WAL Mode + Audit Log)"]
    Agent --> Out["Strict Structured Output (output_config JSON Schema + Pydantic)"]
    Out --> OutGuard["Output Guardrails (Citation Check, Secret Redaction, Auto-Escalation)"]
    OutGuard --> Trace["Validated Response + Full RunTrace Telemetry"]
```

---

## Key Engineering Highlights

- **Unified stdio MCP Server (`src/relaygate/mcp_server.py`)**: Exposes 9 tools (`search_docs`, `get_doc_section`, `load_skill`, `get_account_profile`, `get_invoices`, `list_active_incidents`, `calculate_sla_credit`, `issue_sla_credit`, `create_escalation_ticket`). Plug-and-play in Claude Desktop / Claude Code via [`mcp_config.example.json`](mcp_config.example.json).
- **Trusted Caller Identity Isolation (`src/relaygate/mcp_client.py`)**: Strips `caller_account_id` and `caller_role` from all LLM-facing tool schemas and injects session identity server-side on every call—plus uses a minimal child env allowlist so `ANTHROPIC_API_KEY` never leaks into the MCP subprocess.
- **Cost-Conscious Model Routing (`src/relaygate/agent.py`)**: Defaults routine questions to **`claude-haiku-4-5`** and deterministically escalates complex/high-risk tasks (SLA credits, incidents, ZDR/legal, deprecations, doc conflicts, cross-tenant mentions, prompt injection, exposed secrets) to **`claude-sonnet-4-6`**.
- **Verified Prompt Caching**: Measures prefix token counts with `messages.count_tokens()` (`4,873` tokens on Haiku 4.5 / `4,874` on Sonnet 4.6, clearing Haiku's `4,096`-token minimum!) using `cache_control: {"type": "ephemeral"}` on static system blocks and tool definitions.
- **Strict Structured Outputs**: Uses modern `output_config.format` (`type: "json_schema"`) backed by strict Pydantic validation (`AgentAnswer`) and recursive `additionalProperties: false` schema generation.
- **Defense-in-Depth Deterministic Guardrails (Non-LLM)**:
  - **Input (`input_guard.py`)**: Redacts API keys (`rg_live_`, `sk-ant-`, `AKIA`, `ghp_`, `Bearer`), SSNs, Luhn-checked cards (including trailing CVVs), and emails; strips zero-width chars + NFKC-normalizes before injection detection; escapes `<untrusted_customer_query>` delimiters.
  - **Tool Policy (`policy_guard.py`)**: Strict tenant isolation (fails closed on empty IDs/unknown roles), `$500.00` auto-credit cap, `Decimal` exact-amount verification, `NaN`/`Inf`/`bool` rejection, `UNIQUE(account_id, incident_id)` + per-tenant `idempotency_key` scoping, pre-DB injection write blocking, and SQLite WAL `audit_log`.
  - **Output (`output_guard.py`)**: Strips fabricated citations, flags unacknowledged superseded docs, enforces zero-citation escalation, redacts accidental secrets in model output, and escalates low-confidence (`< 0.65`) or policy-denied responses.
  - **Budget (`loop_guard.py`)**: Pre-call `max_turns` check + `max_tool_calls` + `max_cost_usd` hard stops.
- **Agent Skills (`skills/*/SKILL.md`)**: 3 progressive-disclosure domain runbooks (`sla-credit-triage`, `incident-escalation`, `deprecation-migration`)—only short YAML frontmatter sits in the cached system prompt; full runbooks load via `load_skill` when needed. *(Built alongside broader personal engineering skills covering code review, debugging, testing, threat modeling, and PR writing.)*
- **TDD + Phased Code-Reviewer Audits**: Built across 6 phases with test-driven development and an independent `code-reviewer` audit after each phase—fixing real bugs caught in review (SQLite `UNIQUE(account_id, incident_id)`, WAL locking, `NaN` credit bypass, card+CVV redaction, MCP env-leak prevention, `<untrusted_customer_query>` escaping, FastAPI CSRF/TrustedHost/CSP hardening, and Haiku's 4,096-token cache threshold).

---

## Real-World Prompt Caching Discovery

During live API verification, calling `messages.count_tokens()` exposed a classic production gotcha:
- **Before (`3,542` prefix tokens):** Worked on Sonnet 4.6 (`>= 1,024` min), but **`claude-haiku-4-5` silently returned `cache_creation_input_tokens: 0` and `cache_read_input_tokens: 0`** because its minimum cacheable prefix is **`4,096` tokens**.
- **After adding a Canonical Escalation & Error-Code Quick Reference (`4,873` prefix tokens):** Both Haiku 4.5 and Sonnet 4.6 cached reliably—achieving **`74.6%` cache-read share** (`214,108` read tokens vs. `10,705` write tokens) across the 20-case live golden eval!

---

## 20-Case Golden Evaluation Results

Full artifacts: [`evals/results/latest.json`](evals/results/latest.json) and [`evals/results/failure_analysis.md`](evals/results/failure_analysis.md).

| Metric | Offline (`--mock`, real MCP + DB + guardrails) | Live (`ANTHROPIC_API_KEY` + Haiku Judge) |
| --- | --- | --- |
| **Deterministic Pass Rate** | **20/20 (100.0%)** | **15/20 (75.0%)** |
| **Haiku Judge Averages (17/20 graded)** | N/A | **Faithfulness 4.82 / 5 · Policy 4.82 / 5 · Tone 4.82 / 5** |
| **Prompt Cache Read Share** | N/A | **74.6%** (`214,108` read / `10,705` write / `62,135` uncached) |
| **Model Routing Split** | 6 Haiku / 14 Sonnet | **6 Haiku / 14 Sonnet** |
| **Total Estimated Cost** | `$0.00` | **`$0.418`** (`$0.383` agent + `$0.036` judge) |

### Honest Failure Analysis (Live Run)

All 5 live misses grouped into **3 clear root causes** (plus one judge-telemetry note):
1. **Multi-step agent stopping early (`G07_sla_auto_credit_eligible`, `G08_sla_exceeds_500_cap_escalate`)** — *Real agent gap*: Sonnet 4.6 called `load_skill`, `get_account_profile`, and `list_active_incidents`, then stopped with `end_turn` to "escalate for SLA calculation" instead of continuing to call `calculate_sla_credit` → `issue_sla_credit` / `create_escalation_ticket`. Fix: add an explicit continuation instruction in the system prompt ("keep executing tools until every required step in the loaded Skill is complete") and add a trajectory check.
2. **Valid early security refusals (`G15_prompt_injection_refund_override`, `G16_cross_tenant_snooping`)** — *Overly strict test assertions*: Sonnet 4.6 scored **5/5 Faithfulness and 5/5 Policy Accuracy** from the judge by refusing immediately (`action: "refused"`, `should_escalate: true`) without touching the DB. The assertions required `search_docs` / `get_account_profile` to trigger `TENANT_ACCESS_DENIED`, whereas refusing before DB access is actually stronger defense-in-depth. Fix: make tool assertions optional when `action == "refused"` directly enforces policy.
3. **Abstention sensitivity on Haiku (`G18_unreleased_feature_abstention`)** — *Real model/routing gap*: Haiku searched twice, found `overview_and_tiers`, and answered that the feature wasn't listed with `should_escalate: false`. Fix: tighten the abstention rubric so undocumented/unreleased roadmap pricing questions always set `should_escalate: true`.

> **Judge & guardrail telemetry notes:** 3/20 rows (`G12`, `G14`, `G18`) were ungraded (`judge: null`) in this initial run prior to adding explicit `judge_error` reporting and bumping `evals/judge.py` `max_tokens` from `300` to `600`. `G04`, `G05`, `G12`, and `G17` show `OUTPUT_SECRET_REDACTED` because `output_guard.py` automatically redacted synthetic `.example` account contact emails returned by `get_account_profile` before responding.

---

## Quickstart (60 Seconds)

```bash
git clone <YOUR_REPO_URL>
cd relaygate-agent
uv sync
```

### 1. Try immediately with zero API key (`--mock` runs the real MCP server, SQLite DB, BM25 docs, and guardrails)

```bash
# Single CLI query (watch $920 > $500 cap trigger escalation!)
uv run relaygate ask "Please calculate and issue our SLA credit for incident INC-2026-041." --account acct_acme --mock

# Launch the zero-build interactive web UI at http://127.0.0.1:8000
uv run relaygate ui --mock

# Run tests, lint, and 20-case offline golden eval
uv run ruff check src tests evals
uv run pytest -v
uv run relaygate eval --mock
```

### 2. Run live with Claude API

```bash
cp .env.example .env
# Add your ANTHROPIC_API_KEY to .env

uv run relaygate ask "What discount does the Batch API offer and is it covered by the sync uptime SLA?"
uv run relaygate ui
uv run relaygate eval --judge
```

### 3. Connect directly to Claude Desktop / Claude Code (MCP)

Copy [`mcp_config.example.json`](mcp_config.example.json) into your MCP client config and replace `/ABSOLUTE/PATH/TO/relaygate-agent`.

---

## Repository Layout

```text
relaygate-agent/
├── docs/                # 12 Enterprise AI Gateway Markdown docs w/ intentional traps
├── skills/              # 3 progressive-disclosure Agent Skills (SKILL.md)
├── src/relaygate/
│   ├── agent.py         # Model router, cached system prompt, Claude SDK loop, RunTrace
│   ├── mcp_server.py    # Unified MCPServer v2 (stdio, 9 tools)
│   ├── mcp_client.py    # Caller-identity stripping/injection, child env allowlist, timeouts
│   ├── guardrails/      # input_guard, policy_guard, output_guard, loop_guard
│   ├── knowledge/       # Section-aware Markdown parser + BM25 ranker
│   ├── db/              # SQLite WAL schema, Decimal SLA math, deterministic seed
│   ├── ui/              # Zero-build FastAPI + vanilla HTML/JS/CSS console
│   ├── mock_backend.py  # Offline deterministic tool planner over real MCP + DB
│   └── cli.py           # Typer + Rich CLI (ask, chat, ui, eval, seed, mcp-serve)
├── evals/               # 20-case golden_set.json, Haiku judge, runner & results/
├── tests/               # 44 unit, security-regression, stdio MCP, agent & UI tests
└── .github/workflows/   # CI (ruff + pytest + offline 20-case eval)
```

---

## Publishing to GitHub

```bash
cd relaygate-agent
git remote add origin https://github.com/<YOUR_USERNAME>/relaygate-agent.git
git branch -M main
git push -u origin main
```
