from pathlib import Path

from relaygate.db.database import Database
from relaygate.db.seed import seed_database


def test_seed_creates_expected_accounts_and_incidents(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    seed_database(db, reset=True)

    acme = db.get_account("acct_acme")
    assert acme is not None
    assert acme["tier"] == "enterprise"
    assert acme["zdr_addendum_signed"] == 1

    northstar = db.get_account("acct_northstar")
    assert northstar is not None
    assert northstar["tier"] == "enterprise"
    assert northstar["zdr_addendum_signed"] == 0

    brightpath = db.get_account("acct_brightpath")
    assert brightpath is not None
    assert brightpath["tier"] == "growth"

    incidents = db.list_incidents(include_resolved=True)
    incident_ids = {inc["incident_id"] for inc in incidents}
    assert {"INC-2026-041", "INC-2026-042", "INC-2026-043", "INC-2026-044"}.issubset(incident_ids)


def test_seed_reset_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    seed_database(db, reset=True)
    seed_database(db, reset=True)
    assert len(db.get_invoices("acct_acme")) >= 1
    assert len(db.list_incidents(include_resolved=True)) == 4


def test_sla_credit_math_cases(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    seed_database(db, reset=True)

    # acct_acme ($18,400, enterprise) + INC-2026-041 (180 min -> 99.583% -> 5% -> $920.00)
    acme_calc = db.calculate_sla_credit("acct_acme", "INC-2026-041")
    assert acme_calc["eligible"] is True
    assert acme_calc["credit_amount_usd"] == 920.00
    assert acme_calc["credit_percent"] == 5.0
    assert acme_calc["exceeds_auto_cap"] is True

    # acct_brightpath ($2,400, growth) + INC-2026-042 (520 min -> 98.796% -> 10% -> $240.00)
    bp_calc = db.calculate_sla_credit("acct_brightpath", "INC-2026-042")
    assert bp_calc["eligible"] is True
    assert bp_calc["credit_amount_usd"] == 240.00
    assert bp_calc["credit_percent"] == 10.0
    assert bp_calc["exceeds_auto_cap"] is False

    # acct_orbital (enterprise) + INC-2026-043 (scheduled maintenance -> excluded -> $0.00)
    orb_calc = db.calculate_sla_credit("acct_orbital", "INC-2026-043")
    assert orb_calc["eligible"] is False
    assert orb_calc["credit_amount_usd"] == 0.00
    assert "scheduled maintenance" in orb_calc["reason"].lower()

    # acct_devlab (starter) has no SLA -> $0.00
    dev_calc = db.calculate_sla_credit("acct_devlab", "INC-2026-041")
    assert dev_calc["eligible"] is False
    assert dev_calc["credit_amount_usd"] == 0.00
