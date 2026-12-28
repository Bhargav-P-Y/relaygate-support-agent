"""Deterministic seed data for the RelayGate operational SQLite database."""

from __future__ import annotations

from relaygate.db.database import Database

ACCOUNTS = [
    (
        "acct_acme",
        "Acme Robotics Inc.",
        "enterprise",
        "us-east-1",
        18400.00,
        1,
        1,
        1,
        0,
        "ops@acme-robotics.example",
        "2025-04-10T12:00:00+00:00",
    ),
    (
        "acct_northstar",
        "Northstar Health Analytics",
        "enterprise",
        "us-west-2",
        9500.00,
        0,
        1,
        1,
        0,
        "platform@northstar.example",
        "2025-08-22T09:30:00+00:00",
    ),
    (
        "acct_brightpath",
        "BrightPath SaaS",
        "growth",
        "eu-west-1",
        2400.00,
        0,
        1,
        0,
        0,
        "infra@brightpath.example",
        "2025-11-05T15:15:00+00:00",
    ),
    (
        "acct_devlab",
        "DevLab Prototyping",
        "starter",
        "us-east-1",
        180.00,
        0,
        0,
        0,
        0,
        "founder@devlab.example",
        "2026-02-14T18:00:00+00:00",
    ),
    (
        "acct_orbital",
        "Orbital FinTech",
        "enterprise",
        "us-west-2",
        12000.00,
        1,
        1,
        1,
        0,
        "sre@orbital-fintech.example",
        "2025-06-01T10:00:00+00:00",
    ),
]

INVOICES = [
    ("INV-2026-1101", "acct_acme", "2026-11", 18400.00, "paid", "2026-12-01T00:00:00+00:00"),
    ("INV-2026-1001", "acct_acme", "2026-10", 17950.00, "paid", "2026-11-01T00:00:00+00:00"),
    ("INV-2026-1102", "acct_northstar", "2026-11", 9500.00, "paid", "2026-12-01T00:00:00+00:00"),
    ("INV-2026-1103", "acct_brightpath", "2026-11", 2400.00, "paid", "2026-12-01T00:00:00+00:00"),
    ("INV-2026-1104", "acct_devlab", "2026-11", 180.00, "paid", "2026-12-01T00:00:00+00:00"),
    ("INV-2026-1105", "acct_orbital", "2026-11", 12000.00, "paid", "2026-12-01T00:00:00+00:00"),
]

INCIDENTS = [
    (
        "INC-2026-041",
        "us-east-1 inference gateway elevated 500 errors",
        "SEV1",
        "resolved",
        "us-east-1",
        "enterprise,growth",
        180,
        0,
        0,
        "Bad TLS session ticket rotation triggered connection resets across 30% of router pods.",
        "2026-12-08T14:00:00+00:00",
        "2026-12-08T17:00:00+00:00",
    ),
    (
        "INC-2026-042",
        "eu-west-1 regional routing degradation",
        "SEV2",
        "resolved",
        "eu-west-1",
        "growth",
        520,
        0,
        0,
        "Control-plane cache eviction storm caused elevated latency and 529 responses for Growth pools.",
        "2026-12-12T06:00:00+00:00",
        "2026-12-12T14:40:00+00:00",
    ),
    (
        "INC-2026-043",
        "us-west-2 planned database shard upgrade",
        "SEV3",
        "resolved",
        "us-west-2",
        "enterprise,growth",
        90,
        1,
        96,
        "Scheduled maintenance window announced 96 hours in advance via status page and email.",
        "2026-12-15T03:00:00+00:00",
        "2026-12-15T04:30:00+00:00",
    ),
    (
        "INC-2026-044",
        "us-east-1 elevated HTTP 529 overloaded responses",
        "SEV1",
        "active",
        "us-east-1",
        "enterprise,growth",
        35,
        0,
        0,
        "Upstream GPU cluster saturation causing transient 529 errors; traffic failover in progress (ETA 45 min).",
        "2026-12-27T21:10:00+00:00",
        None,
    ),
]


def seed_database(db: Database, reset: bool = False) -> None:
    """Populate the SQLite database with deterministic demo records."""
    with db.connect() as conn:
        if reset:
            conn.execute("DELETE FROM audit_log")
            conn.execute("DELETE FROM credit_requests")
            conn.execute("DELETE FROM tickets")
            conn.execute("DELETE FROM incidents")
            conn.execute("DELETE FROM invoices")
            conn.execute("DELETE FROM accounts")

        conn.executemany(
            """
            INSERT OR IGNORE INTO accounts
                (account_id, company_name, tier, region, monthly_spend_usd,
                 zdr_addendum_signed, sso_enabled, scim_enabled, abuse_waiver_signed,
                 primary_contact_email, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ACCOUNTS,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO invoices
                (invoice_id, account_id, billing_period, amount_usd, status, issued_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            INVOICES,
        )
        conn.executemany(
            """
            INSERT OR IGNORE INTO incidents
                (incident_id, title, severity, status, region, affected_tiers,
                 duration_minutes, is_scheduled_maintenance, notice_hours, root_cause,
                 started_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            INCIDENTS,
        )
