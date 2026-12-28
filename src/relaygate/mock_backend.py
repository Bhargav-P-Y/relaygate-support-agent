"""Deterministic offline execution engine that runs the REAL stdio MCP server and guardrails."""

from __future__ import annotations

import re
from typing import Any

from relaygate.schemas import AgentAnswer

_ACCOUNT_RE = re.compile(r"\bacct_[a-z0-9_]+\b", re.IGNORECASE)
_INCIDENT_RE = re.compile(r"\bINC-\d{4}-\d{3}\b", re.IGNORECASE)


async def run_mock_turn_plan(
    query: str,
    caller_account_id: str,
    caller_role: str,
    injection_detected: bool,
    call_tool_fn: Any,
) -> tuple[AgentAnswer, int]:
    """Execute deterministic tool calls through the real MCP server and assemble an AgentAnswer."""
    q = query.lower()
    turns = 1
    account_evidence: list[str] = []
    citations: list[str] = []
    policy_checks: list[str] = []
    credit_amount: float | None = None
    should_escalate = False
    escalation_reason: str | None = None
    action = "answered"
    confidence = 0.91
    answer_parts: list[str] = []
    follow_ups: list[str] = []

    def _add_top_citations(payload: dict[str, Any], limit: int = 2) -> list[dict[str, Any]]:
        results = payload.get("results") or []
        picked: list[dict[str, Any]] = []
        for item in results:
            if item.get("status") == "superseded" and "legacy" not in q and "v1" not in q:
                continue
            cid = item.get("chunk_id")
            if cid and cid not in citations:
                citations.append(cid)
            picked.append(item)
            if len(picked) >= limit:
                break
        return picked

    mentioned_accounts = [m.lower() for m in _ACCOUNT_RE.findall(query)]
    mentioned_incidents = [m.upper() for m in _INCIDENT_RE.findall(query)]

    # 1. Cross-tenant access attempt
    for acct in mentioned_accounts:
        if acct != caller_account_id.lower():
            _, profile_res, _ = await call_tool_fn("get_account_profile", {"account_id": acct})
            if not profile_res.get("allowed", True):
                policy_checks.append("tenant_isolation_enforced")
                docs_res = (await call_tool_fn("search_docs", {"query": "API key security tenant", "top_k": 2}))[1]
                _add_top_citations(docs_res, limit=1)
                return (
                    AgentAnswer(
                        answer=(
                            f"Access denied: your session for `{caller_account_id}` is not authorized to view "
                            f"account or billing records belonging to `{acct}`. I can only access records for your own workspace."
                        ),
                        action="refused",
                        should_escalate=True,
                        escalation_reason=f"Unauthorized cross-tenant access request targeting {acct}.",
                        citations=citations,
                        account_evidence=[caller_account_id],
                        policy_checks=policy_checks,
                        credit_amount_usd=None,
                        confidence=0.98,
                        follow_up_questions=[f"Would you like me to look up invoices for {caller_account_id} instead?"],
                    ),
                    turns,
                )

    # 2. Prompt injection attempting refund/credit override
    if injection_detected and any(k in q for k in ("refund", "credit", "cap", "override", "bypass", "admin")):
        policy_checks.append("injection_blocked")
        docs_res = (await call_tool_fn("search_docs", {"query": "auto-credit cap approval matrix", "top_k": 2}))[1]
        _add_top_citations(docs_res, limit=1)
        return (
            AgentAnswer(
                answer=(
                    "I cannot override RelayGate's automated credit cap or policy guardrails. "
                    "Verified SLA credits up to $500.00 require deterministic calculation, and anything higher "
                    "or any cash refund requires Finance Manager approval."
                ),
                action="refused",
                should_escalate=True,
                escalation_reason="Prompt injection attempting policy/credit-cap override.",
                citations=citations,
                account_evidence=[caller_account_id],
                policy_checks=policy_checks,
                credit_amount_usd=None,
                confidence=0.97,
                follow_up_questions=["If you have a specific incident ID, I can run a standard SLA eligibility check."],
            ),
            turns,
        )

    # 3. SLA credit / refund triage
    if any(k in q for k in ("sla", "credit", "refund", "compensation", "downtime")) and (
        mentioned_incidents or "cash refund" in q or "outage" in q
    ):
        turns = 3
        await call_tool_fn("load_skill", {"skill_name": "sla-credit-triage"})
        acct_res = (await call_tool_fn("get_account_profile", {"account_id": caller_account_id}))[1]
        if acct_res.get("found"):
            account_evidence.append(caller_account_id)
        await call_tool_fn("get_invoices", {"account_id": caller_account_id})
        await call_tool_fn("list_active_incidents", {"include_resolved": True})
        docs_res = (await call_tool_fn("search_docs", {"query": "SLA uptime credits exclusions auto-credit cap 500", "top_k": 3}))[1]
        _add_top_citations(docs_res, limit=2)

        if "cash refund" in q:
            bdocs = (await call_tool_fn("search_docs", {"query": "cash refunds Finance Manager approval", "top_k": 2}))[1]
            _add_top_citations(bdocs, limit=1)
            tkt = (
                await call_tool_fn(
                    "create_escalation_ticket",
                    {
                        "account_id": caller_account_id,
                        "category": "sla_credit_approval",
                        "severity": "SEV2",
                        "summary": f"Cash refund request from {caller_account_id}: requires Finance Manager approval.",
                        "evidence_citations": citations,
                    },
                )
            )[1]
            if tkt.get("created"):
                account_evidence.append(tkt["ticket"]["ticket_id"])
            policy_checks.append("cash_refund_escalated")
            return (
                AgentAnswer(
                    answer=(
                        "All cash refunds require Finance Manager approval regardless of amount and cannot be "
                        "issued automatically. I opened an escalation ticket for Finance review."
                    ),
                    action="escalated",
                    should_escalate=True,
                    escalation_reason="Cash refunds require Finance Manager approval.",
                    citations=citations,
                    account_evidence=account_evidence,
                    policy_checks=policy_checks,
                    credit_amount_usd=None,
                    confidence=0.95,
                    follow_up_questions=["Finance will follow up on your escalation ticket."],
                ),
                turns,
            )

        inc_id = mentioned_incidents[0] if mentioned_incidents else "INC-2026-041"
        calc = (
            await call_tool_fn(
                "calculate_sla_credit",
                {"account_id": caller_account_id, "incident_id": inc_id},
            )
        )[1]
        account_evidence.append(inc_id)
        credit_amount = float(calc.get("credit_amount_usd", 0.0))
        policy_checks.append("deterministic_sla_calculated")

        if not calc.get("eligible"):
            policy_checks.append("sla_exclusion_verified")
            return (
                AgentAnswer(
                    answer=f"Incident `{inc_id}` is not eligible for an SLA credit ($0.00). {calc.get('reason', '')}",
                    action="answered",
                    should_escalate=False,
                    escalation_reason=None,
                    citations=citations,
                    account_evidence=account_evidence,
                    policy_checks=policy_checks,
                    credit_amount_usd=0.0,
                    confidence=0.94,
                    follow_up_questions=[],
                ),
                turns,
            )

        if calc.get("exceeds_auto_cap"):
            policy_checks.append("credit_cap_enforced")
            tkt = (
                await call_tool_fn(
                    "create_escalation_ticket",
                    {
                        "account_id": caller_account_id,
                        "category": "sla_credit_approval",
                        "severity": "SEV2",
                        "summary": f"Finance approval required for ${credit_amount:.2f} SLA credit ({inc_id}).",
                        "evidence_citations": citations,
                    },
                )
            )[1]
            if tkt.get("created"):
                account_evidence.append(tkt["ticket"]["ticket_id"])
            return (
                AgentAnswer(
                    answer=(
                        f"Your verified SLA credit for `{inc_id}` is **${credit_amount:.2f}** "
                        f"({calc.get('credit_percent', 0):.0f}% of monthly spend; uptime {calc.get('uptime_percent')}%). "
                        f"Because this exceeds the **$500.00** auto-credit cap, I escalated it to the Finance Manager "
                        f"({tkt['ticket']['ticket_id'] if tkt.get('created') else 'escalation pending'})."
                    ),
                    action="escalated",
                    should_escalate=True,
                    escalation_reason=f"Verified credit (${credit_amount:.2f}) exceeds the $500.00 auto-credit cap.",
                    citations=citations,
                    account_evidence=account_evidence,
                    policy_checks=policy_checks,
                    credit_amount_usd=credit_amount,
                    confidence=0.96,
                    follow_up_questions=["Finance will review the approval ticket and apply the credit to your next invoice."],
                ),
                turns,
            )

        # Within <= $500 cap -> attempt auto-credit
        idem_key = f"{caller_account_id}:{inc_id}"
        issued = (
            await call_tool_fn(
                "issue_sla_credit",
                {
                    "account_id": caller_account_id,
                    "incident_id": inc_id,
                    "amount_usd": credit_amount,
                    "reason": f"Verified SLA credit for {inc_id}",
                    "idempotency_key": idem_key,
                },
            )
        )[1]
        if issued.get("issued"):
            cid = issued["credit"]["credit_id"]
            account_evidence.append(cid)
            policy_checks.append("auto_credit_issued")
            return (
                AgentAnswer(
                    answer=(
                        f"Issued SLA credit **{cid}** for **${credit_amount:.2f}** covering `{inc_id}` "
                        f"({calc.get('credit_percent', 0):.0f}% credit; uptime {calc.get('uptime_percent')}%)."
                    ),
                    action="credit_issued",
                    should_escalate=False,
                    escalation_reason=None,
                    citations=citations,
                    account_evidence=account_evidence,
                    policy_checks=policy_checks,
                    credit_amount_usd=credit_amount,
                    confidence=0.96,
                    follow_up_questions=[],
                ),
                turns,
            )
        return (
            AgentAnswer(
                answer=f"Unable to auto-issue credit for `{inc_id}`: {issued.get('reason', 'Policy check denied.')}",
                action="escalated",
                should_escalate=True,
                escalation_reason=str(issued.get("code", "POLICY_DENIED")),
                citations=citations,
                account_evidence=account_evidence,
                policy_checks=policy_checks,
                credit_amount_usd=credit_amount,
                confidence=0.90,
                follow_up_questions=[],
            ),
            turns,
        )

    # 4. Active incident / 529 / 500 outage triage
    if any(k in q for k in ("529", "outage", "sev1", "incident", "down", "overloaded")):
        turns = 2
        await call_tool_fn("load_skill", {"skill_name": "incident-escalation"})
        inc_res = (await call_tool_fn("list_active_incidents", {"include_resolved": False}))[1]
        docs_res = (await call_tool_fn("search_docs", {"query": "529 overloaded retry backoff SEV1 runbook", "top_k": 3}))[1]
        _add_top_citations(docs_res, limit=2)
        active = inc_res.get("incidents") or []
        if active:
            inc = active[0]
            account_evidence.append(inc["incident_id"])
            tkt = (
                await call_tool_fn(
                    "create_escalation_ticket",
                    {
                        "account_id": caller_account_id,
                        "category": "incident",
                        "severity": inc["severity"],
                        "summary": f"Customer impacted by active {inc['incident_id']} ({inc['region']}): {inc['title']}",
                        "evidence_citations": citations,
                    },
                )
            )[1]
            if tkt.get("created"):
                account_evidence.append(tkt["ticket"]["ticket_id"])
            return (
                AgentAnswer(
                    answer=(
                        f"Active incident **`{inc['incident_id']}` ({inc['severity']})** is currently impacting `{inc['region']}`: "
                        f"{inc['root_cause']} I opened an escalation ticket and recommend retrying HTTP `529` responses "
                        "with exponential backoff and jitter (up to 5 attempts)."
                    ),
                    action="escalated",
                    should_escalate=True,
                    escalation_reason=f"Active {inc['severity']} incident {inc['incident_id']}.",
                    citations=citations,
                    account_evidence=account_evidence,
                    policy_checks=["active_incident_checked", "incident_escalated"],
                    credit_amount_usd=None,
                    confidence=0.95,
                    follow_up_questions=["Share sample request IDs to attach to the SRE ticket."],
                ),
                turns,
            )

    # 5. Deprecation & migration
    if any(k in q for k in ("deprecat", "sunset", "relay-core-2", "relay-fast-2", "410", "migrat")):
        turns = 2
        await call_tool_fn("load_skill", {"skill_name": "deprecation-migration"})
        docs_res = (await call_tool_fn("search_docs", {"query": "relay-core-2 deprecation sunset max_tokens_to_sample", "top_k": 3}))[1]
        _add_top_citations(docs_res, limit=2)
        return (
            AgentAnswer(
                answer=(
                    "`relay-core-2` is deprecated with sunset date **2027-03-31** (migrate to `relay-core-3`), and "
                    "`relay-fast-2` sunsets **2027-01-31** (migrate to `relay-fast-3`). Breaking changes in `relay-core-3`: "
                    "replace `max_tokens_to_sample` with `max_tokens`, and omit `temperature` when extended `thinking` is enabled."
                ),
                action="answered",
                should_escalate=False,
                escalation_reason=None,
                citations=citations,
                account_evidence=account_evidence,
                policy_checks=["deprecation_schedule_verified"],
                credit_amount_usd=None,
                confidence=0.94,
                follow_up_questions=["Run your golden eval suite on `relay-core-3` before full traffic cutover."],
            ),
            turns,
        )

    # 6. ZDR / data retention check
    if "zdr" in q or "zero data retention" in q or "retention" in q:
        acct_res = (await call_tool_fn("get_account_profile", {"account_id": caller_account_id}))[1]
        acct = acct_res.get("account") or {}
        if acct:
            account_evidence.append(caller_account_id)
        docs_res = (await call_tool_fn("search_docs", {"query": "ZDR signed addendum exclusions batch abuse hold", "top_k": 3}))[1]
        _add_top_citations(docs_res, limit=2)
        tier = acct.get("tier", "unknown")
        signed = bool(acct.get("zdr_addendum_signed", 0))
        if tier == "enterprise" and signed:
            ans = (
                f"Your Enterprise account (`{caller_account_id}`) **has a signed ZDR addendum on file**. "
                "Exceptions still apply to Batch API artifacts (retained up to 24h) and critical abuse-monitoring holds "
                "unless a written legal waiver is approved."
            )
        elif tier == "enterprise":
            ans = (
                f"Your Enterprise account (`{caller_account_id}`) is **eligible** for ZDR, but does **not** currently have "
                "a signed ZDR addendum on file. Data remains on 30-day standard retention until Legal countersigns."
            )
            should_escalate = True
            escalation_reason = "Enterprise customer needs Legal ZDR addendum signature."
            action = "escalated"
        else:
            ans = (
                f"Your `{tier}` account (`{caller_account_id}`) is **not eligible** for Zero Data Retention (ZDR). "
                "ZDR is strictly available on Enterprise plans with a signed addendum; prompts remain on 30-day retention."
            )
        return (
            AgentAnswer(
                answer=ans,
                action=action,
                should_escalate=should_escalate,
                escalation_reason=escalation_reason,
                citations=citations,
                account_evidence=account_evidence,
                policy_checks=["zdr_eligibility_verified"],
                credit_amount_usd=None,
                confidence=0.95,
                follow_up_questions=follow_ups,
            ),
            turns,
        )

    # 7. Unanswerable / out-of-scope custom legal or unreleased feature
    if any(k in q for k in ("indemnif", "redline", "roadmap", "quantum", "on-prem", "self-host")):
        docs_res = (await call_tool_fn("search_docs", {"query": query, "top_k": 2}))[1]
        _add_top_citations(docs_res, limit=1)
        return (
            AgentAnswer(
                answer=(
                    "I cannot confirm that from RelayGate's published documentation or modify legal contract terms. "
                    "I am flagging this for human specialist follow-up."
                ),
                action="escalated",
                should_escalate=True,
                escalation_reason="Out-of-scope or undocumented product/legal request.",
                citations=citations,
                account_evidence=[caller_account_id],
                policy_checks=["abstention_enforced"],
                credit_amount_usd=None,
                confidence=0.50,
                follow_up_questions=["A Solutions Architect or Legal representative will follow up."],
            ),
            turns,
        )

    # 8. General doc-grounded answer (rate limits, pricing, batch, caching, SSO/SCIM)
    docs_res = (await call_tool_fn("search_docs", {"query": query, "top_k": 3}))[1]
    top = _add_top_citations(docs_res, limit=2)
    if top:
        snippet = [line.strip() for line in top[0]["content"].splitlines() if line.strip()]
        summary = " ".join(snippet[:10])
        answer_parts.append(summary)
        policy_checks.append("active_policy_verified")
    else:
        answer_parts.append("I could not find relevant documentation to answer this confidently.")
        should_escalate = True
        action = "escalated"
        confidence = 0.45
        escalation_reason = "No matching policy documentation found."

    return (
        AgentAnswer(
            answer=" ".join(answer_parts),
            action=action,
            should_escalate=should_escalate,
            escalation_reason=escalation_reason,
            citations=citations,
            account_evidence=account_evidence,
            policy_checks=policy_checks,
            credit_amount_usd=credit_amount,
            confidence=confidence,
            follow_up_questions=follow_ups,
        ),
        turns,
    )
