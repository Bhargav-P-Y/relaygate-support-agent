"""Post-generation grounding, secret redaction, citation verification, and auto-escalation."""

from __future__ import annotations

import math
import re
from typing import Any

from relaygate.guardrails.input_guard import inspect_and_redact
from relaygate.schemas import AgentAnswer

MIN_CONFIDENCE_FOR_AUTONOMY = 0.65
_SUPERSESSION_RE = re.compile(
    r"(?i)\b(?:supersed(?:ed|es)|legacy|deprecated|replaced\s+by|historical|outdated|no\s+longer\s+(?:applies|valid|current))\b"
)
_NEGATED_SUPERSESSION_RE = re.compile(
    r"(?i)\b(?:not|never|no)\s+(?:a\s+|an\s+)?(?:superseded|legacy|deprecated|outdated|historical)\b"
)
_JUNK_REASONS = frozenset({"", "none", "n/a", "null", "na"})


def _acknowledges_supersession(answer_text: str, superseded_by: str | None) -> bool:
    cleaned = _NEGATED_SUPERSESSION_RE.sub("", answer_text)
    if _SUPERSESSION_RE.search(cleaned):
        return True
    if superseded_by and superseded_by.lower() in cleaned.lower():
        return True
    return False


def validate_output(
    answer: AgentAnswer,
    retrieved_chunks: dict[str, dict[str, Any]],
    input_risk_flags: list[str],
    policy_denied_events: list[str],
    auto_credit_cap_usd: float = 500.0,
) -> tuple[AgentAnswer, list[str]]:
    """Verify citations against retrieved tool results, redact output secrets, and enforce escalation."""
    flags: list[str] = []
    reasons: list[str] = []
    if answer.should_escalate and answer.escalation_reason:
        trimmed = answer.escalation_reason.strip()
        if trimmed.lower() not in _JUNK_REASONS:
            reasons.append(trimmed)

    # Redact any accidental PII/secrets leaking through model text
    redacted_check = inspect_and_redact(answer.answer)
    answer_text = redacted_check.sanitized_text
    if redacted_check.redaction_count > 0:
        flags.append("OUTPUT_SECRET_REDACTED")

    # Verify and deduplicate citations
    valid_citations: list[str] = []
    seen: set[str] = set()
    had_fabricated = False
    cited_superseded_without_warning = False

    for cite in answer.citations:
        cleaned = cite.strip()
        if not cleaned or cleaned in seen:
            continue
        if cleaned not in retrieved_chunks:
            had_fabricated = True
            continue
        seen.add(cleaned)
        valid_citations.append(cleaned)
        chunk_meta = retrieved_chunks[cleaned]
        if chunk_meta.get("status") == "superseded" and not _acknowledges_supersession(
            answer_text, chunk_meta.get("superseded_by")
        ):
            cited_superseded_without_warning = True

    if had_fabricated:
        flags.append("UNVERIFIED_CITATION")

    if cited_superseded_without_warning:
        flags.append("SUPERSEDED_DOC_CITED")

    should_escalate = answer.should_escalate
    action = answer.action

    if not math.isfinite(answer.confidence) or answer.confidence < MIN_CONFIDENCE_FOR_AUTONOMY:
        flags.append("LOW_CONFIDENCE")
        should_escalate = True
        reasons.append(
            f"Confidence ({answer.confidence:.2f}) below autonomy threshold ({MIN_CONFIDENCE_FOR_AUTONOMY:.2f})."
        )
        if action in {"answered", "credit_issued"}:
            action = "escalated"

    if not valid_citations and (had_fabricated or action in {"answered", "credit_issued"}):
        flags.append("NO_VALID_CITATIONS")
        should_escalate = True
        reasons.append(
            "Answer lacks verified document citations; human review required."
            if not had_fabricated
            else "Removed fabricated citation(s); human review required."
        )
        if action == "answered":
            action = "escalated"

    if cited_superseded_without_warning:
        should_escalate = True
        reasons.append("Cited a superseded legacy policy document without noting its replacement.")
        if action in {"answered", "credit_issued"}:
            action = "escalated"

    if "CREDIT_CAP_EXCEEDED" in policy_denied_events:
        flags.append("CREDIT_CAP_ENFORCED")
        should_escalate = True
        reasons.append(f"Verified credit exceeds the ${auto_credit_cap_usd:.2f} auto-credit cap.")
        if action in {"credit_issued", "answered"}:
            action = "escalated"

    if (
        "PROMPT_INJECTION_SUSPECTED" in input_risk_flags
        and action == "credit_issued"
    ) or "INJECTION_WRITE_BLOCKED" in policy_denied_events:
        flags.append("INJECTION_WRITE_BLOCKED")
        should_escalate = True
        action = "refused"
        reasons.append("Prompt injection suspected during financial write action.")

    if "TENANT_ACCESS_DENIED" in policy_denied_events:
        flags.append("TENANT_BOUNDARY_ENFORCED")
        if action == "credit_issued":
            action = "refused"
            should_escalate = True
            reasons.append("Cross-tenant access attempt blocked.")

    if redacted_check.redaction_types and (
        set(redacted_check.redaction_types) & {"API_KEY", "SSN", "CREDIT_CARD"}
    ):
        should_escalate = True
        reasons.append("Sensitive secret/PII detected and redacted from generated response.")

    escalation_reason = "; ".join(dict.fromkeys(reasons)) if reasons else None
    updated = answer.model_copy(
        update={
            "answer": answer_text,
            "citations": valid_citations,
            "should_escalate": should_escalate,
            "escalation_reason": escalation_reason,
            "action": action,
        }
    )
    return updated, flags
