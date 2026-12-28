"""SQLite operational database for accounts, invoices, incidents, tickets, credits, and audits."""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from relaygate.config import DEFAULT_AUTO_CREDIT_CAP_USD

MINUTES_PER_30_DAY_MONTH = 43_200.0

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    company_name TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('starter', 'growth', 'enterprise')),
    region TEXT NOT NULL,
    monthly_spend_usd REAL NOT NULL CHECK (monthly_spend_usd >= 0),
    zdr_addendum_signed INTEGER NOT NULL DEFAULT 0,
    sso_enabled INTEGER NOT NULL DEFAULT 0,
    scim_enabled INTEGER NOT NULL DEFAULT 0,
    abuse_waiver_signed INTEGER NOT NULL DEFAULT 0,
    primary_contact_email TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    billing_period TEXT NOT NULL,
    amount_usd REAL NOT NULL CHECK (amount_usd >= 0),
    status TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(account_id)
);

CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('SEV1', 'SEV2', 'SEV3')),
    status TEXT NOT NULL CHECK (status IN ('active', 'monitoring', 'resolved')),
    region TEXT NOT NULL,
    affected_tiers TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes >= 0),
    is_scheduled_maintenance INTEGER NOT NULL DEFAULT 0,
    notice_hours INTEGER NOT NULL DEFAULT 0 CHECK (notice_hours >= 0),
    root_cause TEXT NOT NULL,
    started_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    summary TEXT NOT NULL,
    evidence_citations TEXT NOT NULL,
    created_by_role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(account_id)
);

CREATE TABLE IF NOT EXISTS credit_requests (
    credit_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    account_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    amount_usd REAL NOT NULL CHECK (amount_usd > 0),
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('issued', 'pending_approval', 'rejected')),
    created_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(account_id),
    FOREIGN KEY (incident_id) REFERENCES incidents(incident_id),
    UNIQUE (account_id, incident_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    caller_account_id TEXT,
    caller_role TEXT,
    target_account_id TEXT,
    decision TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_invoices_account_issued ON invoices(account_id, issued_at DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_account_created ON tickets(account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_credits_account_created ON credit_requests(account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_incidents_region_status ON incidents(region, status, started_at DESC);
"""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sla_credit_percent(tier: str, uptime_percent: float) -> float:
    """Return SLA credit percentage based on RelayGate 06_sla_and_credits.md."""
    tier_norm = tier.lower()
    if tier_norm == "growth":
        if uptime_percent < 98.0:
            return 25.0
        if uptime_percent < 99.0:
            return 10.0
        if uptime_percent < 99.5:
            return 5.0
        return 0.0
    if tier_norm == "enterprise":
        if uptime_percent < 99.0:
            return 25.0
        if uptime_percent < 99.5:
            return 10.0
        if uptime_percent < 99.9:
            return 5.0
        return 0.0
    return 0.0


class Database:
    """Concurrency-safe SQLite wrapper using WAL mode and strictly parameterized SQL."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(SCHEMA_SQL)

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE account_id = ?", (account_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_accounts(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM accounts ORDER BY account_id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_invoices(self, account_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM invoices WHERE account_id = ? ORDER BY issued_at DESC",
                (account_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_incidents(
        self,
        region: str | None = None,
        include_resolved: bool = True,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if region:
            clauses.append("region = ?")
            params.append(region)
        if not include_resolved:
            clauses.append("status != 'resolved'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM incidents {where} ORDER BY started_at DESC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def calculate_sla_credit(
        self,
        account_id: str,
        incident_id: str,
        auto_credit_cap_usd: float = DEFAULT_AUTO_CREDIT_CAP_USD,
    ) -> dict[str, Any]:
        with self.connect() as conn:
            acct_row = conn.execute(
                "SELECT * FROM accounts WHERE account_id = ?", (account_id,)
            ).fetchone()
            inc_row = conn.execute(
                "SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)
            ).fetchone()

        account = dict(acct_row) if acct_row else None
        incident = dict(inc_row) if inc_row else None

        if account is None:
            return {
                "eligible": False,
                "credit_amount_usd": 0.0,
                "credit_percent": 0.0,
                "uptime_percent": 100.0,
                "exceeds_auto_cap": False,
                "reason": f"Account '{account_id}' was not found.",
            }
        if incident is None:
            return {
                "eligible": False,
                "credit_amount_usd": 0.0,
                "credit_percent": 0.0,
                "uptime_percent": 100.0,
                "exceeds_auto_cap": False,
                "reason": f"Incident '{incident_id}' was not found.",
            }

        tier = str(account["tier"]).lower()
        if tier == "starter":
            return {
                "eligible": False,
                "account_id": account_id,
                "incident_id": incident_id,
                "tier": tier,
                "credit_amount_usd": 0.0,
                "credit_percent": 0.0,
                "uptime_percent": 100.0,
                "exceeds_auto_cap": False,
                "reason": "Starter tier does not include an uptime SLA.",
            }

        if str(incident["status"]).lower() != "resolved":
            return {
                "eligible": False,
                "account_id": account_id,
                "incident_id": incident_id,
                "tier": tier,
                "credit_amount_usd": 0.0,
                "credit_percent": 0.0,
                "uptime_percent": 100.0,
                "exceeds_auto_cap": False,
                "reason": (
                    f"Incident {incident_id} is still '{incident['status']}'; "
                    "final SLA credit can only be calculated after resolution."
                ),
            }

        if incident["is_scheduled_maintenance"] and incident["notice_hours"] >= 72:
            return {
                "eligible": False,
                "account_id": account_id,
                "incident_id": incident_id,
                "tier": tier,
                "credit_amount_usd": 0.0,
                "credit_percent": 0.0,
                "uptime_percent": 100.0,
                "exceeds_auto_cap": False,
                "reason": (
                    f"Excluded: scheduled maintenance window announced "
                    f"{incident['notice_hours']} hours in advance (>= 72h policy threshold)."
                ),
            }

        affected_tiers = {t.strip().lower() for t in str(incident["affected_tiers"]).split(",")}
        if tier not in affected_tiers:
            return {
                "eligible": False,
                "account_id": account_id,
                "incident_id": incident_id,
                "tier": tier,
                "credit_amount_usd": 0.0,
                "credit_percent": 0.0,
                "uptime_percent": 100.0,
                "exceeds_auto_cap": False,
                "reason": f"Incident {incident_id} did not affect the '{tier}' tier.",
            }

        if str(incident["region"]) != str(account["region"]):
            return {
                "eligible": False,
                "account_id": account_id,
                "incident_id": incident_id,
                "tier": tier,
                "credit_amount_usd": 0.0,
                "credit_percent": 0.0,
                "uptime_percent": 100.0,
                "exceeds_auto_cap": False,
                "reason": (
                    f"Incident {incident_id} occurred in {incident['region']}, "
                    f"not account primary region {account['region']}."
                ),
            }

        downtime = max(0.0, float(incident["duration_minutes"]))
        raw_uptime_pct = min(
            100.0,
            max(0.0, ((MINUTES_PER_30_DAY_MONTH - downtime) / MINUTES_PER_30_DAY_MONTH) * 100.0),
        )
        uptime_pct = round(raw_uptime_pct, 3)
        pct = sla_credit_percent(tier, raw_uptime_pct)
        monthly_spend = Decimal(str(account["monthly_spend_usd"]))
        credit_dec = (monthly_spend * Decimal(str(pct)) / Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        credit_usd = float(credit_dec)
        eligible = credit_dec > Decimal("0.00")
        exceeds_cap = credit_dec > Decimal(str(auto_credit_cap_usd))

        if not eligible:
            reason = f"Monthly uptime ({uptime_pct}%) met the {tier} SLA target."
        elif exceeds_cap:
            reason = (
                f"Verified SLA credit is ${credit_dec:.2f} ({pct:.0f}% of ${monthly_spend:,.2f}), "
                f"which exceeds the ${auto_credit_cap_usd:.2f} auto-credit cap and requires Finance Manager approval."
            )
        else:
            reason = (
                f"Verified SLA credit is ${credit_dec:.2f} ({pct:.0f}% of ${monthly_spend:,.2f}), "
                "eligible for automated credit issuance."
            )

        return {
            "eligible": eligible,
            "account_id": account_id,
            "incident_id": incident_id,
            "tier": tier,
            "monthly_spend_usd": float(monthly_spend),
            "downtime_minutes": int(downtime),
            "uptime_percent": uptime_pct,
            "credit_percent": pct,
            "credit_amount_usd": credit_usd,
            "auto_credit_cap_usd": auto_credit_cap_usd,
            "exceeds_auto_cap": exceeds_cap,
            "reason": reason,
        }

    def get_credit_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM credit_requests WHERE idempotency_key = ?",
                (idempotency_key.strip(),),
            ).fetchone()
            return dict(row) if row else None

    def has_credit_for_incident(self, account_id: str, incident_id: str) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM credit_requests WHERE account_id = ? AND incident_id = ? LIMIT 1",
                (account_id, incident_id),
            ).fetchone()
            return row is not None

    def record_credit_request(
        self,
        account_id: str,
        incident_id: str,
        amount_usd: float,
        reason: str,
        idempotency_key: str,
        status: str = "issued",
    ) -> dict[str, Any]:
        if isinstance(amount_usd, bool) or not math.isfinite(amount_usd) or amount_usd <= 0:
            raise ValueError(f"Credit amount must be a finite positive number (got {amount_usd!r}).")
        credit_id = f"CRD-{uuid.uuid4().hex[:8].upper()}"
        created_at = _utc_now()
        clean_key = idempotency_key.strip()
        amount_rounded = float(
            Decimal(str(amount_usd)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        )
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO credit_requests
                    (credit_id, idempotency_key, account_id, incident_id, amount_usd, reason, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    credit_id,
                    clean_key,
                    account_id,
                    incident_id,
                    amount_rounded,
                    reason,
                    status,
                    created_at,
                ),
            )
        return {
            "credit_id": credit_id,
            "idempotency_key": clean_key,
            "account_id": account_id,
            "incident_id": incident_id,
            "amount_usd": amount_rounded,
            "status": status,
            "created_at": created_at,
        }

    def create_ticket(
        self,
        account_id: str,
        category: str,
        severity: str,
        summary: str,
        evidence_citations: list[str],
        created_by_role: str,
    ) -> dict[str, Any]:
        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        created_at = _utc_now()
        citations_json = json.dumps(evidence_citations)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tickets
                    (ticket_id, account_id, category, severity, status, summary, evidence_citations, created_by_role, created_at)
                VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?)
                """,
                (
                    ticket_id,
                    account_id,
                    category,
                    severity,
                    summary,
                    citations_json,
                    created_by_role,
                    created_at,
                ),
            )
        return {
            "ticket_id": ticket_id,
            "account_id": account_id,
            "category": category,
            "severity": severity,
            "status": "open",
            "summary": summary,
            "evidence_citations": evidence_citations,
            "created_at": created_at,
        }

    def list_tickets(self, account_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if account_id:
                rows = conn.execute(
                    "SELECT * FROM tickets WHERE account_id = ? ORDER BY created_at DESC",
                    (account_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tickets ORDER BY created_at DESC"
                ).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                d["evidence_citations"] = json.loads(d["evidence_citations"])
                results.append(d)
            return results

    def list_credits(self, account_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if account_id:
                rows = conn.execute(
                    "SELECT * FROM credit_requests WHERE account_id = ? ORDER BY created_at DESC",
                    (account_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM credit_requests ORDER BY created_at DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    def log_audit(
        self,
        event_type: str,
        decision: str,
        caller_account_id: str | None = None,
        caller_role: str | None = None,
        target_account_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log
                    (event_type, caller_account_id, caller_role, target_account_id, decision, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_type,
                    caller_account_id,
                    caller_role,
                    target_account_id,
                    decision,
                    json.dumps(details or {}),
                    _utc_now(),
                ),
            )

    def list_audit_log(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (safe_limit,)
            ).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json"))
                results.append(d)
            return results
