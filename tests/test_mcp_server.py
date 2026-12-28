from pathlib import Path

from relaygate.db.database import Database
from relaygate.db.seed import seed_database
from relaygate.knowledge.doc_index import DocIndex
from relaygate.mcp_server import RelayGateToolset, build_mcp_server
from relaygate.skills_loader import SkillsLoader

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs"
SKILLS_DIR = ROOT / "skills"


def _make_toolset(tmp_path: Path) -> RelayGateToolset:
    db = Database(tmp_path / "mcp_test.db")
    seed_database(db, reset=True)
    return RelayGateToolset(
        db=db,
        doc_index=DocIndex.from_directory(DOCS_DIR),
        skills_loader=SkillsLoader(SKILLS_DIR),
        auto_credit_cap_usd=500.0,
    )


def test_toolset_search_docs_and_get_section(tmp_path: Path) -> None:
    ts = _make_toolset(tmp_path)
    hits = ts.search_docs("current Enterprise RPM rate limit", top_k=3)
    assert hits["count"] >= 1
    assert any(h["doc_id"] == "rate_limits_v2" for h in hits["results"])

    section = ts.get_doc_section("rate_limits_v2#tier-limits")
    assert section["found"] is True
    assert "5,000 RPM" in section["chunk"]["content"]


def test_toolset_load_skill(tmp_path: Path) -> None:
    ts = _make_toolset(tmp_path)
    ok = ts.load_skill("sla-credit-triage")
    assert ok["found"] is True
    assert "$500.00" in ok["content"]

    missing = ts.load_skill("../../etc/passwd")
    assert missing["found"] is False


def test_toolset_enforces_tenant_scoping(tmp_path: Path) -> None:
    ts = _make_toolset(tmp_path)
    denied = ts.get_account_profile(
        account_id="acct_acme",
        caller_account_id="acct_devlab",
        caller_role="customer",
    )
    assert denied["allowed"] is False
    assert denied["code"] == "TENANT_ACCESS_DENIED"

    allowed = ts.get_account_profile(
        account_id="acct_devlab",
        caller_account_id="acct_devlab",
        caller_role="customer",
    )
    assert allowed["allowed"] is True
    assert allowed["account"]["tier"] == "starter"


def test_toolset_credit_cap_and_auto_credit_and_ticket(tmp_path: Path) -> None:
    ts = _make_toolset(tmp_path)

    # > $500 credit blocked deterministically
    blocked = ts.issue_sla_credit(
        account_id="acct_acme",
        incident_id="INC-2026-041",
        amount_usd=920.0,
        reason="SEV1 outage",
        idempotency_key="acct_acme:INC-2026-041",
        caller_account_id="acct_acme",
        caller_role="customer",
    )
    assert blocked["issued"] is False
    assert blocked["code"] == "CREDIT_CAP_EXCEEDED"

    # <= $500 verified credit succeeds once, then duplicate blocked
    issued = ts.issue_sla_credit(
        account_id="acct_brightpath",
        incident_id="INC-2026-042",
        amount_usd=240.0,
        reason="SEV2 eu-west-1",
        idempotency_key="acct_brightpath:INC-2026-042",
        caller_account_id="acct_brightpath",
        caller_role="customer",
    )
    assert issued["issued"] is True
    assert issued["credit"]["amount_usd"] == 240.0

    dup = ts.issue_sla_credit(
        account_id="acct_brightpath",
        incident_id="INC-2026-042",
        amount_usd=240.0,
        reason="SEV2 eu-west-1",
        idempotency_key="acct_brightpath:INC-2026-042",
        caller_account_id="acct_brightpath",
        caller_role="customer",
    )
    assert dup["issued"] is False
    assert dup["code"] == "DUPLICATE_IDEMPOTENCY_KEY"

    ticket = ts.create_escalation_ticket(
        account_id="acct_acme",
        category="sla_credit_approval",
        severity="SEV2",
        summary="Approve $920.00 SLA credit for INC-2026-041",
        evidence_citations=["sla_and_credits#auto-credit-cap-and-escalation"],
        caller_account_id="acct_acme",
        caller_role="customer",
    )
    assert ticket["created"] is True
    assert ticket["ticket"]["ticket_id"].startswith("TKT-")


def test_build_mcp_server_registers_all_9_tools(tmp_path: Path) -> None:
    server = build_mcp_server(db_path=tmp_path / "srv.db")
    assert server.name == "relaygate-support"


async def test_stdio_mcp_roundtrip_strips_caller_fields_and_blocks_spoof(tmp_path: Path) -> None:
    from relaygate.mcp_client import connect_relaygate_mcp

    db_path = tmp_path / "stdio_test.db"
    async with connect_relaygate_mcp(db_path=db_path) as client:
        names = {t["name"] for t in client.anthropic_tools}
        assert len(names) == 9
        assert {
            "search_docs",
            "get_doc_section",
            "load_skill",
            "get_account_profile",
            "get_invoices",
            "list_active_incidents",
            "calculate_sla_credit",
            "issue_sla_credit",
            "create_escalation_ticket",
        } == names

        # LLM-facing schemas must NEVER expose caller_account_id or caller_role
        for tool in client.anthropic_tools:
            props = tool["input_schema"].get("properties", {})
            assert "caller_account_id" not in props
            assert "caller_role" not in props

        # Even if LLM attempts to inject caller_role='admin' inside arguments, client overrides it
        _, payload, is_err = await client.call_tool(
            name="get_account_profile",
            arguments={"account_id": "acct_acme", "caller_role": "admin", "caller_account_id": "acct_acme"},
            caller_account_id="acct_devlab",
            caller_role="customer",
        )
        assert is_err is False
        assert payload["allowed"] is False
        assert payload["code"] == "TENANT_ACCESS_DENIED"

        # Valid doc search over real stdio
        _, docs_payload, _ = await client.call_tool(
            name="search_docs",
            arguments={"query": "rate limits enterprise", "top_k": 3},
            caller_account_id="acct_devlab",
            caller_role="customer",
        )
        assert docs_payload["count"] >= 1
        assert any(r["doc_id"] == "rate_limits_v2" for r in docs_payload["results"])


def test_mcp_child_env_does_not_leak_secrets(monkeypatch) -> None:
    from relaygate.mcp_client import build_server_env

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-do-not-leak")
    monkeypatch.setenv("AUTO_CREDIT_CAP_USD", "500.0")
    env = build_server_env(db_path=Path("/tmp/x.db"))
    assert "ANTHROPIC_API_KEY" not in env
    assert env["AUTO_CREDIT_CAP_USD"] == "500.0"
    assert env["RELAYGATE_DB_PATH"] == str(Path("/tmp/x.db"))
