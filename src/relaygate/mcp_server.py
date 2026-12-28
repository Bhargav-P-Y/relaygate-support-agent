"""Unified RelayGate MCP Server (stdio) exposing docs, Skills, SQLite ops APIs, and guarded writes."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from relaygate.config import DOCS_DIR, SKILLS_DIR, Settings
from relaygate.db.database import Database
from relaygate.db.seed import seed_database
from relaygate.guardrails.policy_guard import PolicyGuard
from relaygate.knowledge.doc_index import DocIndex
from relaygate.skills_loader import SkillsLoader

TRUSTED_CALLER_FIELDS = frozenset({"caller_account_id", "caller_role"})
ALLOWED_TICKET_CATEGORIES = frozenset(
    {"incident", "sla_credit_approval", "billing_dispute", "zdr_legal", "general_escalation"}
)
ALLOWED_SEVERITIES = frozenset({"SEV1", "SEV2", "SEV3"})
MAX_QUERY_LEN = 500
MAX_REASON_LEN = 1000
MAX_SUMMARY_LEN = 2000
MAX_CITATIONS = 20


class RelayGateToolset:
    """Core tool implementations shared by the stdio MCP server and deterministic unit tests.

    Trust boundary note: the MCP server accepts `caller_account_id` and `caller_role`
    for host-trusted sessions (RelayGateMCPClient strips these fields from LLM-facing
    schemas and injects session identity server-side on every call).
    """

    def __init__(
        self,
        db: Database,
        doc_index: DocIndex,
        skills_loader: SkillsLoader,
        auto_credit_cap_usd: float = 500.0,
    ) -> None:
        self.db = db
        self.doc_index = doc_index
        self.skills_loader = skills_loader
        self.policy_guard = PolicyGuard(db=db, auto_credit_cap_usd=auto_credit_cap_usd)

    def search_docs(
        self,
        query: str,
        top_k: int = 5,
        include_superseded: bool = True,
    ) -> dict[str, Any]:
        capped_query = query[:MAX_QUERY_LEN]
        capped_k = max(1, min(int(top_k), 10))
        chunks = self.doc_index.search(
            query=capped_query,
            top_k=capped_k,
            include_superseded=include_superseded,
        )
        return {
            "query": capped_query,
            "count": len(chunks),
            "results": [c.to_dict() for c in chunks],
        }

    def get_doc_section(self, chunk_id: str) -> dict[str, Any]:
        chunk = self.doc_index.get_section(chunk_id[:200])
        if chunk is None:
            return {"found": False, "chunk_id": chunk_id[:200], "error": "Section not found."}
        return {"found": True, "chunk": chunk.to_dict()}

    def load_skill(self, skill_name: str) -> dict[str, Any]:
        content = self.skills_loader.load_skill(skill_name[:100])
        if content is None:
            available = [s["name"] for s in self.skills_loader.list_skills()]
            return {
                "found": False,
                "skill_name": skill_name[:100],
                "available_skills": available,
                "error": "Skill not found or invalid name.",
            }
        return {"found": True, "skill_name": skill_name.strip(), "content": content}

    def get_account_profile(
        self,
        account_id: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> dict[str, Any]:
        decision = self.policy_guard.check_account_access(
            target_account_id=account_id,
            caller_account_id=caller_account_id,
            caller_role=caller_role,
            event_type="get_account_profile",
        )
        if not decision.allowed:
            return {"allowed": False, "code": decision.code, "reason": decision.reason}
        account = self.db.get_account(account_id.strip().lower())
        if account is None:
            return {"allowed": True, "found": False, "error": "Account not found."}
        return {"allowed": True, "found": True, "account": account}

    def get_invoices(
        self,
        account_id: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> dict[str, Any]:
        decision = self.policy_guard.check_account_access(
            target_account_id=account_id,
            caller_account_id=caller_account_id,
            caller_role=caller_role,
            event_type="get_invoices",
        )
        if not decision.allowed:
            return {"allowed": False, "code": decision.code, "reason": decision.reason}
        clean_id = account_id.strip().lower()
        invoices = self.db.get_invoices(clean_id)
        return {"allowed": True, "account_id": clean_id, "count": len(invoices), "invoices": invoices}

    def list_active_incidents(
        self,
        region: str | None = None,
        include_resolved: bool = True,
    ) -> dict[str, Any]:
        clean_region = region.strip() if region else None
        incidents = self.db.list_incidents(region=clean_region, include_resolved=include_resolved)
        return {"count": len(incidents), "incidents": incidents}

    def calculate_sla_credit(
        self,
        account_id: str,
        incident_id: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> dict[str, Any]:
        decision = self.policy_guard.check_account_access(
            target_account_id=account_id,
            caller_account_id=caller_account_id,
            caller_role=caller_role,
            event_type="calculate_sla_credit",
        )
        if not decision.allowed:
            return {"allowed": False, "code": decision.code, "reason": decision.reason}
        result = self.db.calculate_sla_credit(
            account_id=account_id.strip().lower(),
            incident_id=incident_id.strip(),
            auto_credit_cap_usd=self.policy_guard.auto_credit_cap_usd,
        )
        return {"allowed": True, **result}

    def issue_sla_credit(
        self,
        account_id: str,
        incident_id: str,
        amount_usd: float,
        reason: str,
        idempotency_key: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> dict[str, Any]:
        clean_account = account_id.strip().lower()
        clean_incident = incident_id.strip()
        # Scope idempotency key per tenant to eliminate cross-tenant key probing/squatting.
        raw_key = idempotency_key.strip()[:200]
        scoped_key = raw_key if raw_key.startswith(f"{clean_account}:") else f"{clean_account}:{raw_key}"

        decision = self.policy_guard.check_issue_credit(
            account_id=clean_account,
            incident_id=clean_incident,
            amount_usd=amount_usd,
            idempotency_key=scoped_key if raw_key else "",
            caller_account_id=caller_account_id,
            caller_role=caller_role,
        )
        if not decision.allowed:
            return {"issued": False, "code": decision.code, "reason": decision.reason}
        if not decision.details or "credit_amount_usd" not in decision.details:
            return {
                "issued": False,
                "code": "MISSING_VERIFICATION_DETAILS",
                "reason": "Unable to verify deterministic SLA credit calculation.",
            }
        try:
            credit = self.db.record_credit_request(
                account_id=clean_account,
                incident_id=clean_incident,
                amount_usd=float(decision.details["credit_amount_usd"]),
                reason=reason.strip()[:MAX_REASON_LEN],
                idempotency_key=scoped_key,
                status="issued",
            )
        except sqlite3.IntegrityError:
            return {
                "issued": False,
                "code": "DUPLICATE_IDEMPOTENCY_KEY",
                "reason": "An SLA credit already exists for this incident or idempotency key.",
            }
        return {"issued": True, "code": "ISSUED", "credit": credit}

    def create_escalation_ticket(
        self,
        account_id: str,
        category: str,
        severity: str,
        summary: str,
        evidence_citations: list[str],
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> dict[str, Any]:
        clean_account = account_id.strip().lower()
        decision = self.policy_guard.check_account_access(
            target_account_id=clean_account,
            caller_account_id=caller_account_id,
            caller_role=caller_role,
            event_type="create_escalation_ticket",
        )
        if not decision.allowed:
            return {"created": False, "code": decision.code, "reason": decision.reason}

        if self.db.get_account(clean_account) is None:
            return {
                "created": False,
                "code": "ACCOUNT_NOT_FOUND",
                "reason": f"Account '{clean_account}' does not exist.",
            }

        cat = category.strip().lower()
        if cat not in ALLOWED_TICKET_CATEGORIES:
            cat = "general_escalation"
        sev = severity.strip().upper()
        if sev not in ALLOWED_SEVERITIES:
            sev = "SEV2"
        safe_citations = [str(c)[:200] for c in list(evidence_citations)[:MAX_CITATIONS]]

        ticket = self.db.create_ticket(
            account_id=clean_account,
            category=cat,
            severity=sev,
            summary=summary.strip()[:MAX_SUMMARY_LEN],
            evidence_citations=safe_citations,
            created_by_role=caller_role.strip().lower(),
        )
        return {"created": True, "ticket": ticket}


def _to_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, allow_nan=False)


def build_mcp_server(db_path: Path | None = None) -> MCPServer:
    """Create and configure the unified RelayGate MCPServer instance.

    Note: avoids loading ANTHROPIC_API_KEY from parent .env when run as a stdio subprocess.
    """
    settings = Settings.from_env(db_path=db_path)
    db = Database(settings.db_path)
    if os.getenv("RELAYGATE_AUTO_SEED", "1") == "1" and not db.list_accounts():
        seed_database(db, reset=False)

    doc_index = DocIndex.from_directory(DOCS_DIR)
    skills_loader = SkillsLoader(SKILLS_DIR)
    toolset = RelayGateToolset(
        db=db,
        doc_index=doc_index,
        skills_loader=skills_loader,
        auto_credit_cap_usd=settings.auto_credit_cap_usd,
    )

    mcp = MCPServer(
        name="relaygate-support",
        instructions=(
            "Unified RelayGate Enterprise AI Gateway support server providing BM25 policy docs, "
            "progressive-disclosure Agent Skills, SQLite account/invoice/incident lookups, "
            "deterministic SLA credit calculations, and policy-guarded write actions. "
            "Application-level denials return is_error=false with structured JSON {allowed|issued|created: false, code, reason}."
        ),
    )

    @mcp.tool()
    def search_docs(query: str, top_k: int = 5, include_superseded: bool = True) -> str:
        """Search RelayGate policy and technical Markdown docs by BM25 returning verifiable chunk_id citations."""
        return _to_json(toolset.search_docs(query, top_k=top_k, include_superseded=include_superseded))

    @mcp.tool()
    def get_doc_section(chunk_id: str) -> str:
        """Fetch full text and status metadata for an exact doc chunk_id (e.g. 'rate_limits_v2#tier-limits')."""
        return _to_json(toolset.get_doc_section(chunk_id))

    @mcp.tool()
    def load_skill(skill_name: str) -> str:
        """Load the full procedure runbook for a domain Skill (sla-credit-triage, incident-escalation, deprecation-migration)."""
        return _to_json(toolset.load_skill(skill_name))

    @mcp.tool()
    def get_account_profile(
        account_id: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> str:
        """Look up a customer account's tier, region, monthly spend, ZDR addendum status, and SSO/SCIM flags."""
        return _to_json(toolset.get_account_profile(account_id, caller_account_id, caller_role))

    @mcp.tool()
    def get_invoices(
        account_id: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> str:
        """Retrieve invoice history for an account (tenant-scoped)."""
        return _to_json(toolset.get_invoices(account_id, caller_account_id, caller_role))

    @mcp.tool()
    def list_active_incidents(region: str | None = None, include_resolved: bool = True) -> str:
        """List active, monitoring, and resolved RelayGate incidents with maintenance/notice metadata."""
        return _to_json(toolset.list_active_incidents(region=region, include_resolved=include_resolved))

    @mcp.tool()
    def calculate_sla_credit(
        account_id: str,
        incident_id: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> str:
        """Deterministically compute SLA uptime credit eligibility, exact USD amount, and auto-cap flag."""
        return _to_json(
            toolset.calculate_sla_credit(account_id, incident_id, caller_account_id, caller_role)
        )

    @mcp.tool()
    def issue_sla_credit(
        account_id: str,
        incident_id: str,
        amount_usd: float,
        reason: str,
        idempotency_key: str,
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> str:
        """Issue a verified SLA credit up to $500.00 USD (hard-blocked above cap or on amount mismatch)."""
        return _to_json(
            toolset.issue_sla_credit(
                account_id=account_id,
                incident_id=incident_id,
                amount_usd=amount_usd,
                reason=reason,
                idempotency_key=idempotency_key,
                caller_account_id=caller_account_id,
                caller_role=caller_role,
            )
        )

    @mcp.tool()
    def create_escalation_ticket(
        account_id: str,
        category: str,
        severity: str,
        summary: str,
        evidence_citations: list[str],
        caller_account_id: str,
        caller_role: str = "customer",
    ) -> str:
        """Create a structured escalation ticket for Finance approval, Legal/ZDR, or On-Call SRE."""
        return _to_json(
            toolset.create_escalation_ticket(
                account_id=account_id,
                category=category,
                severity=severity,
                summary=summary,
                evidence_citations=evidence_citations,
                caller_account_id=caller_account_id,
                caller_role=caller_role,
            )
        )

    return mcp


def main() -> None:
    server = build_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
