---
doc_id: billing_and_refunds
title: Billing Disputes and Refund Approval Matrix
status: active
effective_date: 2026-01-01
superseded_by: null
---

# Billing Disputes and Refund Approval Matrix

## SLA Credits vs Cash Refunds
- **SLA Credits**: Applied to future invoices. Verified SLA credits **up to `$500.00` USD** per incident may be issued automatically by the support agent via `issue_sla_credit`.
- **Credits over `$500.00` USD**: Require **Finance Manager approval** via an escalation ticket (`category="sla_credit_approval"`).
- **Cash Refunds**: **All cash refunds**, regardless of dollar amount, require Finance Manager approval and cannot be issued automatically.

## Invoice Disputes
Customers must raise invoice disputes within **30 days** of the invoice issue date. Never issue credits or refunds against unverified invoice numbers or claims that do not match database records; instead, open a `billing_dispute` escalation ticket with the customer's stated evidence and database findings.
