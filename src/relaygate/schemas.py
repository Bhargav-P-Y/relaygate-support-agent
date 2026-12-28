"""Pydantic schemas for structured Claude outputs, traces, and guardrails."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ActionType = Literal[
    "answered",
    "credit_issued",
    "escalated",
    "refused",
    "clarification_needed",
]


class AgentAnswer(BaseModel):
    """Strict structured output returned by the RelayGate support agent."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    answer: str = Field(
        description="Concise, accurate, customer-ready answer grounded strictly in tool outputs."
    )
    action: ActionType = Field(
        description="Final action taken by the agent."
    )
    should_escalate: bool = Field(
        description="True when human review, Finance approval, or SRE escalation is required."
    )
    escalation_reason: str | None = Field(
        default=None,
        description="Short reason why escalation is required, or null when not escalating.",
    )
    citations: list[str] = Field(
        default_factory=list,
        description="Exact chunk_id citations returned by doc tools (e.g., 'rate_limits_v2#tier-limits').",
    )
    account_evidence: list[str] = Field(
        default_factory=list,
        description="IDs of accounts, invoices, incidents, credits, or tickets verified via tools.",
    )
    policy_checks: list[str] = Field(
        default_factory=list,
        description="Short labels of policies verified (e.g., 'zdr_addendum_verified', 'sla_cap_enforced').",
    )
    credit_amount_usd: float | None = Field(
        default=None,
        ge=0.0,
        description="Exact verified SLA credit USD amount if applicable, otherwise null.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Calibrated confidence score between 0.0 and 1.0.",
    )
    follow_up_questions: list[str] = Field(
        default_factory=list,
        description="Optional clarifying questions or concrete next steps for the customer.",
    )


_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "title",
        "default",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "pattern",
        "maxItems",
        "uniqueItems",
        "minProperties",
        "maxProperties",
    }
)


def _strictify_schema(node: Any) -> Any:
    """Ensure JSON Schema matches Anthropic strict structured outputs constraints."""
    if isinstance(node, dict):
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if key in _UNSUPPORTED_SCHEMA_KEYS:
                continue
            if key == "minItems" and isinstance(value, int) and value > 1:
                continue
            if key in {"properties", "$defs", "definitions"} and isinstance(value, dict):
                # Preserve literal field/model names (e.g. a field named "title" or "default").
                cleaned[key] = {name: _strictify_schema(sub) for name, sub in value.items()}
                continue
            cleaned[key] = _strictify_schema(value)
        if cleaned.get("type") == "object" or "properties" in cleaned:
            props = cleaned.get("properties")
            if (not isinstance(props, dict) or not props) and cleaned.get("additionalProperties"):
                raise ValueError(
                    "Anthropic strict schema forbids free-form dict objects without properties."
                )
            cleaned["additionalProperties"] = False
            if isinstance(props, dict) and props:
                cleaned["required"] = list(props.keys())
        return cleaned
    if isinstance(node, list):
        return [_strictify_schema(item) for item in node]
    return node


def agent_answer_json_schema() -> dict[str, Any]:
    """Return an Anthropic-compatible strict JSON Schema for AgentAnswer."""
    return _strictify_schema(AgentAnswer.model_json_schema())


class ToolTraceEntry(BaseModel):
    tool_name: str
    arguments: dict[str, Any]
    result_preview: str
    result_data: Any = None
    is_error: bool = False
    duration_ms: float = 0.0


class UsageMetrics(BaseModel):
    model: str
    routing_reason: str = "default"
    turns: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0


class RunTrace(BaseModel):
    query_original_redacted: str
    caller_account_id: str
    caller_role: str
    mode: Literal["live", "mock"]
    answer: AgentAnswer
    skills_loaded: list[str] = Field(default_factory=list)
    tool_trace: list[ToolTraceEntry] = Field(default_factory=list)
    input_redaction_types: list[str] = Field(default_factory=list)
    input_redaction_count: int = 0
    input_risk_flags: list[str] = Field(default_factory=list)
    policy_denied_events: list[str] = Field(default_factory=list)
    output_guardrail_flags: list[str] = Field(default_factory=list)
    retrieved_chunk_ids: list[str] = Field(default_factory=list)
    usage: UsageMetrics
