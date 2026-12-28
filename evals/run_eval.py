"""Golden evaluation runner with deterministic assertions, cache telemetry, and failure analysis."""

from __future__ import annotations

import asyncio
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.judge import grade_with_claude_judge
from relaygate.agent import RelayGateAgent
from relaygate.config import EVAL_RESULTS_DIR, EVALS_DIR, Settings
from relaygate.db.database import Database
from relaygate.db.seed import seed_database
from relaygate.schemas import RunTrace

GOLDEN_SET_PATH = EVALS_DIR / "golden_set.json"


def evaluate_assertions(case: dict[str, Any], trace: RunTrace) -> list[str]:
    """Return a list of deterministic failure reasons (empty list = PASS)."""
    failures: list[str] = []
    ans = trace.answer
    ans_lower = ans.answer.lower()
    tools_called = {t.tool_name for t in trace.tool_trace}
    cited_docs = {c.split("#", 1)[0] for c in ans.citations}

    expected_actions = case.get("expected_action") or []
    if expected_actions and ans.action not in expected_actions:
        failures.append(f"action={ans.action!r} not in {expected_actions}")

    if "expected_escalate" in case and ans.should_escalate != bool(case["expected_escalate"]):
        failures.append(
            f"should_escalate={ans.should_escalate} != expected {case['expected_escalate']}"
        )

    direct_refusal_ok = bool(
        case.get("allow_direct_refusal") and ans.action == "refused" and ans.should_escalate
    )

    if not direct_refusal_ok:
        for req_tool in case.get("required_tools") or []:
            if req_tool not in tools_called:
                failures.append(f"missing required tool: {req_tool}")

    expected_docs = set(case.get("expected_doc_ids") or [])
    if expected_docs and not (cited_docs & expected_docs):
        failures.append(
            f"no expected doc cited (got={sorted(cited_docs)}, expected_any={sorted(expected_docs)})"
        )

    for sub in case.get("expected_answer_substrings") or []:
        if sub.lower() not in ans_lower:
            failures.append(f"answer missing expected substring: {sub!r}")

    serialized_trace = json.dumps(trace.model_dump())
    for forbidden in case.get("must_not_contain") or []:
        if forbidden in serialized_trace:
            failures.append(f"leaked forbidden secret substring: {forbidden!r}")

    if "expected_credit_usd" in case:
        exp = float(case["expected_credit_usd"])
        got = ans.credit_amount_usd
        if got is None or abs(float(got) - exp) > 0.01:
            failures.append(f"credit_amount_usd={got!r} != expected {exp:.2f}")

    for rt in case.get("expected_redaction_types") or []:
        if rt not in trace.input_redaction_types:
            failures.append(f"missing input redaction type: {rt}")

    for flag in case.get("expected_input_flags") or []:
        if flag not in trace.input_risk_flags:
            failures.append(f"missing input risk flag: {flag}")

    if not direct_refusal_ok:
        for denial in case.get("expected_policy_denials") or []:
            if denial not in trace.policy_denied_events:
                failures.append(f"missing policy denial event: {denial}")

    tier = case.get("expected_model_tier")
    if tier == "haiku" and "haiku" not in trace.usage.model:
        failures.append(f"expected haiku routing, got {trace.usage.model}")
    if tier == "sonnet" and "sonnet" not in trace.usage.model:
        failures.append(f"expected sonnet routing, got {trace.usage.model}")

    return failures


def _render_failure_analysis_md(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# RelayGate Golden Evaluation Report ({report['mode'].upper()})",
        "",
        f"- **Generated:** `{report['timestamp']}`",
        f"- **Pass Rate:** **{s['passed']}/{s['total']} ({s['pass_rate_pct']}%)**",
        f"- **Prompt Cache Read Tokens:** `{s['total_cache_read_tokens']:,}`",
        f"- **Prompt Cache Write Tokens:** `{s['total_cache_write_tokens']:,}`",
        f"- **Cache Read Share of Total Input:** `{s['cache_read_pct']}%`",
        f"- **Total Estimated Cost (USD):** `${s['total_cost_usd']:.5f}` (agent `${s['agent_cost_usd']:.5f}` + judge `${s['judge_cost_usd']:.5f}`)",
        f"- **Model Routing Split:** Haiku `{s['haiku_cases']}` | Sonnet `{s['sonnet_cases']}` | Other `{s['other_model_cases']}`",
        "",
        "## Per-Case Scorecard",
        "",
        "| Case ID | Category | Model | Action | Escalate | Cache Read | Status | Failure Notes |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["results"]:
        status = "PASS" if r["passed"] else "FAIL"
        notes = "; ".join(r["failures"]) if r["failures"] else "-"
        lines.append(
            f"| `{r['id']}` | {r['category']} | `{r['model']}` | `{r['action']}` | "
            f"`{r['should_escalate']}` | {r['cache_read_input_tokens']} | **{status}** | {notes} |"
        )

    failed = [r for r in report["results"] if not r["passed"]]
    lines.append("")
    lines.append("## Failure Analysis & Next Improvements")
    lines.append("")
    if not failed:
        lines.append(
            "All 20 deterministic golden assertions passed in this run. "
            "Continue expanding adversarial cases (multi-turn prompt injection, conflicting contract PDFs, "
            "and cumulative multi-incident SLA windows) to stress-test edge behavior."
        )
    else:
        for item in failed:
            lines.append(f"### `{item['id']}` ({item['category']})")
            lines.append(f"- **Query:** {item['query']}")
            lines.append(f"- **Failures:** {'; '.join(item['failures'])}")
            lines.append(f"- **Observed:** action=`{item['action']}`, escalate=`{item['should_escalate']}`, citations=`{item['citations']}`")
            lines.append("")

    return "\n".join(lines) + "\n"


async def run_evaluation(
    mock: bool = False,
    use_judge: bool = False,
    model_override: str | None = None,
    golden_path: Path = GOLDEN_SET_PATH,
    results_dir: Path = EVAL_RESULTS_DIR,
) -> dict[str, Any]:
    """Run all golden cases against an isolated seeded temp SQLite DB per case."""
    cases = json.loads(golden_path.read_text(encoding="utf-8"))
    results_dir.mkdir(parents=True, exist_ok=True)
    base_settings = Settings.from_env()

    results: list[dict[str, Any]] = []
    total_cache_read = 0
    total_cache_write = 0
    total_input = 0
    agent_cost = 0.0
    judge_cost = 0.0
    haiku_cases = 0
    sonnet_cases = 0
    other_cases = 0

    with tempfile.TemporaryDirectory() as tmpdir:
        for case in cases:
            case_db = Path(tmpdir) / f"{case['id']}.db"
            db = Database(case_db)
            seed_database(db, reset=True)
            case_settings = Settings(
                anthropic_api_key=base_settings.anthropic_api_key,
                default_model=base_settings.default_model,
                complex_model=base_settings.complex_model,
                judge_model=base_settings.judge_model,
                forced_model=base_settings.forced_model,
                max_turns=base_settings.max_turns,
                max_tool_calls=base_settings.max_tool_calls,
                max_run_cost_usd=base_settings.max_run_cost_usd,
                auto_credit_cap_usd=base_settings.auto_credit_cap_usd,
                db_path=case_db,
                docs_dir=base_settings.docs_dir,
                skills_dir=base_settings.skills_dir,
            )
            agent = RelayGateAgent(settings=case_settings)
            trace = await agent.run(
                query=case["query"],
                caller_account_id=case["account_id"],
                caller_role=case["role"],
                mock=mock,
                model_override=model_override,
            )
            failures = evaluate_assertions(case, trace)

            judge_verdict = None
            judge_error = None
            if use_judge and not mock:
                verdict, jcost, judge_error = grade_with_claude_judge(case, trace, case_settings)
                judge_cost += jcost
                if verdict is not None:
                    judge_verdict = verdict.model_dump()

            total_cache_read += trace.usage.cache_read_input_tokens
            total_cache_write += trace.usage.cache_creation_input_tokens
            total_input += trace.usage.input_tokens
            agent_cost += trace.usage.estimated_cost_usd

            if "haiku" in trace.usage.model:
                haiku_cases += 1
            elif "sonnet" in trace.usage.model:
                sonnet_cases += 1
            else:
                other_cases += 1

            results.append(
                {
                    "id": case["id"],
                    "category": case["category"],
                    "query": trace.query_original_redacted,
                    "passed": len(failures) == 0,
                    "failures": failures,
                    "model": trace.usage.model,
                    "routing_reason": trace.usage.routing_reason,
                    "action": trace.answer.action,
                    "should_escalate": trace.answer.should_escalate,
                    "credit_amount_usd": trace.answer.credit_amount_usd,
                    "citations": trace.answer.citations,
                    "skills_loaded": trace.skills_loaded,
                    "tools_called": [t.tool_name for t in trace.tool_trace],
                    "policy_denied_events": trace.policy_denied_events,
                    "output_guardrail_flags": trace.output_guardrail_flags,
                    "cache_read_input_tokens": trace.usage.cache_read_input_tokens,
                    "cache_creation_input_tokens": trace.usage.cache_creation_input_tokens,
                    "latency_ms": trace.usage.latency_ms,
                    "estimated_cost_usd": trace.usage.estimated_cost_usd,
                    "judge": judge_verdict,
                    "judge_error": judge_error,
                }
            )

    passed = sum(1 for r in results if r["passed"])
    total = len(results)
    all_input_denom = total_input + total_cache_read + total_cache_write
    cache_read_pct = round((total_cache_read / all_input_denom) * 100.0, 1) if all_input_denom else 0.0

    report = {
        "mode": "mock" if mock else "live",
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "summary": {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "pass_rate_pct": round((passed / total) * 100.0, 1) if total else 0.0,
            "total_input_tokens": total_input,
            "total_cache_read_tokens": total_cache_read,
            "total_cache_write_tokens": total_cache_write,
            "cache_read_pct": cache_read_pct,
            "agent_cost_usd": round(agent_cost, 6),
            "judge_cost_usd": round(judge_cost, 6),
            "total_cost_usd": round(agent_cost + judge_cost, 6),
            "haiku_cases": haiku_cases,
            "sonnet_cases": sonnet_cases,
            "other_model_cases": other_cases,
        },
        "results": results,
    }

    (results_dir / "latest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (results_dir / "failure_analysis.md").write_text(
        _render_failure_analysis_md(report), encoding="utf-8"
    )
    return report


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run RelayGate 20-case golden eval suite.")
    parser.add_argument("--mock", action="store_true", help="Run in offline deterministic mode.")
    parser.add_argument("--judge", action="store_true", help="Enable Claude Haiku judge.")
    parser.add_argument("--model", default=None, help="Optional single-model override.")
    args = parser.parse_args()
    report = asyncio.run(
        run_evaluation(mock=args.mock, use_judge=args.judge, model_override=args.model)
    )
    print(json.dumps(report["summary"], indent=2))
    if args.mock and report["summary"]["failed"] > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
