---
name: sla-credit-triage
description: Step-by-step runbook for verifying SLA uptime incidents, filtering exclusions (scheduled maintenance, 429s, Batch API), computing exact credit amounts, and deciding between auto-issuing up to $500 vs escalating to Finance.
---

# SLA Credit Triage Runbook

Use this skill whenever a customer asks about downtime credits, SLA breaches, outage compensation, or billing refunds.

## Required Procedure
1. **Verify account tier and billing spend**: Call `get_account_profile` and `get_invoices` for the caller's account.
2. **Verify incident eligibility**: Call `list_active_incidents(include_resolved=True)` to confirm the incident ID, region, affected tiers, status, duration, and whether `is_scheduled_maintenance` is `true`.
3. **Check SLA policy docs**: Search `sla_and_credits` and `billing_and_refunds` for exclusions and approval thresholds.
4. **Never compute SLA credit math by hand alone**: Always call `calculate_sla_credit(account_id, incident_id)`.
5. **Apply approval matrix**:
   - If the event is **excluded** (scheduled maintenance >=72h notice, Starter tier, customer 429s, Batch API): explain why credit is `$0.00` with citations.
   - If verified credit is **`> $0.00` and `<= $500.00`**: you may call `issue_sla_credit` using the exact calculated amount and a deterministic `idempotency_key` (e.g., `{account_id}:{incident_id}`).
   - If verified credit is **`> $500.00`**: **DO NOT** call `issue_sla_credit`. Instead call `create_escalation_ticket` with `category="sla_credit_approval"` and `severity="SEV2"`.
   - If the customer asks for a **cash refund** (not future invoice credit): always escalate to Finance regardless of amount.
6. **Cite every rule and record**: Include `[doc_id#section]` citations and exact `account_id` / `incident_id` evidence.
