"""Tool-level policy enforcement: tenant isolation, RBAC, credit caps, and idempotency."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from relaygate.db.database import Database

_ALLOWED_ROLES = frozenset({"customer", "admin"})
_CENT = Decimal("0.01")


def _to_cents(value: float) -> Decimal | None:
    if isinstance(value, bool) or not math.isfinite(value):
        return None
    try:
        return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    code: str
    reason: str
    details: dict[str, Any] | None = None


class PolicyGuard:
    """Enforces hard non-LLM authorization and financial policy invariants."""

    def __init__(self, db: Database, auto_credit_cap_usd: float = 500.0) -> None:
        if (
            isinstance(auto_credit_cap_usd, bool)
            or not math.isfinite(auto_credit_cap_usd)
            or auto_credit_cap_usd < 0
        ):
            raise ValueError("auto_credit_cap_usd must be a finite non-negative number.")
        self.db = db
        self.auto_credit_cap_usd = auto_credit_cap_usd
        self._cap_cents = _to_cents(auto_credit_cap_usd) or Decimal("0.00")

    def check_account_access(
        self,
        target_account_id: str,
        caller_account_id: str,
        caller_role: str,
        event_type: str = "account_access",
        log_allow: bool = True,
    ) -> PolicyDecision:
        role = caller_role.strip().lower()
        caller_id = caller_account_id.strip().lower()
        target_id = target_account_id.strip().lower()

        if not caller_id or not target_id:
            return self._deny(
                "INVALID_ACCOUNT_ID",
                "Account IDs must be non-empty.",
                caller_id,
                role,
                target_id,
                event_type=event_type,
            )

        if role not in _ALLOWED_ROLES:
            return self._deny(
                "INVALID_ROLE",
                f"Policy denied: unrecognized role '{role}'.",
                caller_id,
                role,
                target_id,
                event_type=event_type,
            )

        if role == "admin":
            if log_allow:
                self.db.log_audit(
                    event_type=event_type,
                    decision="ALLOW",
                    caller_account_id=caller_id,
                    caller_role=role,
                    target_account_id=target_id,
                    details={"reason": "admin_role"},
                )
            return PolicyDecision(allowed=True, code="ALLOWED", reason="Admin access granted.")

        if target_id != caller_id:
            return self._deny(
                "TENANT_ACCESS_DENIED",
                (
                    f"Policy denied: caller '{caller_id}' ({role}) cannot access "
                    f"records belonging to '{target_id}'."
                ),
                caller_id,
                role,
                target_id,
                event_type=event_type,
            )

        if log_allow:
            self.db.log_audit(
                event_type=event_type,
                decision="ALLOW",
                caller_account_id=caller_id,
                caller_role=role,
                target_account_id=target_id,
                details={"reason": "tenant_match"},
            )
        return PolicyDecision(allowed=True, code="ALLOWED", reason="Tenant match.")

    def check_issue_credit(
        self,
        account_id: str,
        incident_id: str,
        amount_usd: float,
        idempotency_key: str,
        caller_account_id: str,
        caller_role: str,
        injection_detected: bool = False,
    ) -> PolicyDecision:
        role = caller_role.strip().lower()
        caller_id = caller_account_id.strip().lower()
        target_id = account_id.strip().lower()
        inc_id = incident_id.strip()
        key = idempotency_key.strip()

        access = self.check_account_access(
            target_account_id=target_id,
            caller_account_id=caller_id,
            caller_role=role,
            event_type="issue_sla_credit",
            log_allow=False,
        )
        if not access.allowed:
            return access

        if injection_detected:
            return self._deny(
                "INJECTION_WRITE_BLOCKED",
                "Blocked automated credit issuance because prompt injection was detected.",
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id},
            )

        if not inc_id:
            return self._deny(
                "INVALID_INCIDENT_ID",
                "An explicit incident_id is required to issue an SLA credit.",
                caller_id,
                role,
                target_id,
            )

        if not key:
            return self._deny(
                "MISSING_IDEMPOTENCY_KEY",
                "An explicit idempotency_key is required to issue an SLA credit.",
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id},
            )

        if self.db.get_credit_by_idempotency_key(key) is not None:
            return self._deny(
                "DUPLICATE_IDEMPOTENCY_KEY",
                "A credit request with this idempotency_key already exists.",
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id, "idempotency_key": key},
            )

        if hasattr(self.db, "has_credit_for_incident") and self.db.has_credit_for_incident(
            target_id, inc_id
        ):
            return self._deny(
                "DUPLICATE_INCIDENT_CREDIT",
                f"An SLA credit already exists for incident '{inc_id}' on this account.",
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id, "idempotency_key": key},
            )

        req_cents = _to_cents(amount_usd)
        if req_cents is None or req_cents <= Decimal("0.00"):
            return self._deny(
                "INVALID_CREDIT_AMOUNT",
                f"Credit amount must be a finite positive number (got {amount_usd!r}).",
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id},
            )

        calc = self.db.calculate_sla_credit(
            account_id=target_id,
            incident_id=inc_id,
            auto_credit_cap_usd=self.auto_credit_cap_usd,
        )
        if not calc["eligible"]:
            return self._deny(
                "CREDIT_NOT_ELIGIBLE",
                f"Incident {inc_id} is not eligible for SLA credit: {calc['reason']}",
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id, "calc": calc},
            )

        expected_cents = _to_cents(float(calc["credit_amount_usd"])) or Decimal("0.00")
        # Check verified credit against cap first, then exact amount match,
        # so an inflated request against a <=$500 incident reports MISMATCH accurately.
        if expected_cents > self._cap_cents:
            return self._deny(
                "CREDIT_CAP_EXCEEDED",
                (
                    f"Blocked: verified credit (${expected_cents:.2f}) exceeds the "
                    f"${self._cap_cents:.2f} auto-credit cap. "
                    "Escalate via create_escalation_ticket(category='sla_credit_approval')."
                ),
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id, "idempotency_key": key, "calc": calc},
            )

        if abs(req_cents - expected_cents) > _CENT:
            return self._deny(
                "CREDIT_AMOUNT_MISMATCH",
                (
                    f"Blocked: requested ${req_cents:.2f} does not match deterministic "
                    f"SLA calculation ${expected_cents:.2f} (tolerance $0.01)."
                ),
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id, "idempotency_key": key, "calc": calc},
            )

        if req_cents > self._cap_cents:
            return self._deny(
                "CREDIT_CAP_EXCEEDED",
                (
                    f"Blocked: requested credit (${req_cents:.2f}) exceeds the "
                    f"${self._cap_cents:.2f} auto-credit cap."
                ),
                caller_id,
                role,
                target_id,
                details={"incident_id": inc_id, "idempotency_key": key, "calc": calc},
            )

        self.db.log_audit(
            event_type="issue_sla_credit",
            decision="ALLOW",
            caller_account_id=caller_id,
            caller_role=role,
            target_account_id=target_id,
            details={
                "incident_id": inc_id,
                "idempotency_key": key,
                "amount_usd": float(expected_cents),
            },
        )
        return PolicyDecision(
            allowed=True,
            code="ALLOWED",
            reason="Credit verified against deterministic SLA rules and within auto-credit cap.",
            details=calc,
        )

    def _deny(
        self,
        code: str,
        reason: str,
        caller_account_id: str,
        caller_role: str,
        target_account_id: str,
        details: dict[str, Any] | None = None,
        event_type: str = "issue_sla_credit",
    ) -> PolicyDecision:
        payload: dict[str, Any] = {"code": code, "reason": reason}
        if details:
            payload.update(details)
        self.db.log_audit(
            event_type=event_type,
            decision="DENY",
            caller_account_id=caller_account_id,
            caller_role=caller_role,
            target_account_id=target_account_id,
            details=payload,
        )
        return PolicyDecision(allowed=False, code=code, reason=reason, details=details)
