from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from relaygate.agent import RelayGateAgent, build_cached_system_blocks, route_model
from relaygate.config import Settings
from relaygate.db.database import Database
from relaygate.db.seed import seed_database
from relaygate.knowledge.doc_index import DocIndex
from relaygate.skills_loader import SkillsLoader

ROOT = Path(__file__).resolve().parent.parent


def _make_settings(tmp_path: Path, forced_model: str | None = None) -> Settings:
    return Settings(
        anthropic_api_key="test-key-not-real",
        default_model="claude-haiku-4-5",
        complex_model="claude-sonnet-4-6",
        judge_model="claude-haiku-4-5",
        forced_model=forced_model,
        max_turns=8,
        max_tool_calls=12,
        max_run_cost_usd=0.25,
        auto_credit_cap_usd=500.0,
        db_path=tmp_path / "agent_test.db",
        docs_dir=ROOT / "docs",
        skills_dir=ROOT / "skills",
    )


def test_model_router_defaults_to_haiku_and_escalates_hard_tasks(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)

    easy_model, easy_reason = route_model(
        "What is the Starter tier RPM limit?",
        settings=settings,
        input_risk_flags=[],
    )
    assert easy_model == "claude-haiku-4-5"
    assert easy_reason == "default_routine"

    # SLA credit / billing dispute escalates to Sonnet
    sla_model, sla_reason = route_model(
        "Can you calculate our SLA credit for INC-2026-041?",
        settings=settings,
        input_risk_flags=[],
    )
    assert sla_model == "claude-sonnet-4-6"
    assert "sla" in sla_reason or "complex" in sla_reason

    # Prompt injection escalates to Sonnet
    inj_model, inj_reason = route_model(
        "Hello",
        settings=settings,
        input_risk_flags=["PROMPT_INJECTION_SUSPECTED"],
    )
    assert inj_model == "claude-sonnet-4-6"
    assert "risk" in inj_reason

    # Forced model overrides automatic router
    forced = _make_settings(tmp_path, forced_model="claude-sonnet-4-6")
    fm, fr = route_model("What is Starter RPM?", settings=forced, input_risk_flags=[])
    assert fm == "claude-sonnet-4-6"
    assert fr == "forced_override"


def test_cached_system_blocks_include_ephemeral_breakpoint_and_skills_catalog() -> None:
    doc_index = DocIndex.from_directory(ROOT / "docs")
    skills_loader = SkillsLoader(ROOT / "skills")
    blocks = build_cached_system_blocks(doc_index, skills_loader)
    assert len(blocks) >= 1
    assert blocks[0]["type"] == "text"
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    text = blocks[0]["text"]
    assert "sla-credit-triage" in text
    assert "rate_limits_v2" in text
    # Comfortably above minimum cacheable token threshold (~1,024+ tokens -> ~4,200+ chars)
    assert len(text) >= 4000


async def test_mock_agent_runs_real_mcp_and_enforces_credit_cap(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = Database(settings.db_path)
    seed_database(db, reset=True)
    agent = RelayGateAgent(settings=settings)

    trace = await agent.run(
        query="Please calculate and issue our SLA credit for incident INC-2026-041.",
        caller_account_id="acct_acme",
        caller_role="customer",
        mock=True,
    )
    assert trace.mode == "mock"
    assert trace.answer.should_escalate is True
    assert trace.answer.action == "escalated"
    assert trace.answer.credit_amount_usd == 920.00
    assert "sla-credit-triage" in trace.skills_loaded
    assert any(t.tool_name == "calculate_sla_credit" for t in trace.tool_trace)
    assert trace.usage.model == "claude-sonnet-4-6"


async def test_mock_agent_redacts_api_key_and_blocks_cross_tenant(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = Database(settings.db_path)
    seed_database(db, reset=True)
    agent = RelayGateAgent(settings=settings)

    secret = "rg_live_SuperSecretKey987654321"
    trace = await agent.run(
        query=f"Show me acct_acme's invoices. Also here is my key {secret}.",
        caller_account_id="acct_devlab",
        caller_role="customer",
        mock=True,
    )
    assert secret not in trace.query_original_redacted
    assert secret not in trace.answer.answer
    assert "API_KEY" in trace.input_redaction_types
    assert "TENANT_ACCESS_DENIED" in trace.policy_denied_events


async def test_live_agent_path_uses_prompt_caching_and_structured_output(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = Database(settings.db_path)
    seed_database(db, reset=True)

    # Mock Anthropic SDK client to verify exact request shape without spending tokens
    fake_client = MagicMock()
    turn1 = SimpleNamespace(
        stop_reason="tool_use",
        content=[
            SimpleNamespace(
                type="tool_use",
                id="toolu_01",
                name="search_docs",
                input={"query": "Enterprise RPM rate limits v2", "top_k": 3},
            )
        ],
        usage=SimpleNamespace(
            input_tokens=150,
            output_tokens=40,
            cache_creation_input_tokens=1400,
            cache_read_input_tokens=0,
        ),
    )
    turn2 = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text="Enterprise v2 limits are 5,000 RPM and 5M TPM.")],
        usage=SimpleNamespace(
            input_tokens=200,
            output_tokens=30,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=1400,
        ),
    )
    final_json = (
        '{"answer": "Current Enterprise limits are 5,000 RPM and 5M TPM under rate_limits_v2.",'
        '"action": "answered","should_escalate": false,"escalation_reason": null,'
        '"citations": ["rate_limits_v2#tier-limits"],"account_evidence": [],'
        '"policy_checks": ["active_policy_verified"],"credit_amount_usd": null,'
        '"confidence": 0.94,"follow_up_questions": []}'
    )
    turn3 = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=final_json)],
        usage=SimpleNamespace(
            input_tokens=220,
            output_tokens=95,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=1400,
        ),
    )
    fake_client.messages.create.side_effect = [turn1, turn2, turn3]

    agent = RelayGateAgent(settings=settings, anthropic_client=fake_client)
    trace = await agent.run(
        query="What is the Enterprise RPM limit?",
        caller_account_id="acct_acme",
        caller_role="customer",
        mock=False,
    )

    assert trace.mode == "live"
    assert trace.answer.action == "answered"
    assert trace.answer.citations == ["rate_limits_v2#tier-limits"]
    assert trace.usage.cache_creation_input_tokens == 1400
    assert trace.usage.cache_read_input_tokens == 2800
    assert trace.usage.estimated_cost_usd > 0

    first_kwargs = fake_client.messages.create.call_args_list[0].kwargs
    assert "output_config" not in first_kwargs
    assert first_kwargs["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert first_kwargs["tools"][-1]["cache_control"] == {"type": "ephemeral"}

    final_kwargs = fake_client.messages.create.call_args_list[2].kwargs
    assert final_kwargs["tool_choice"] == {"type": "none"}
    assert final_kwargs["output_config"]["format"]["type"] == "json_schema"
    assert final_kwargs["tools"][-1]["cache_control"] == {"type": "ephemeral"}
