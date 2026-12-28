---
doc_id: sla_and_credits
title: Service Level Agreement (SLA) and Credit Policy
status: active
effective_date: 2026-01-01
superseded_by: null
---

# Service Level Agreement (SLA) and Credit Policy

## Uptime Tiers and Credit Percentages
Monthly uptime is calculated over a standard 30-day billing window (`43,200` minutes) using eligible unplanned downtime minutes affecting the customer's tier and region:

- **Starter**: No uptime SLA (`0%` credit).
- **Growth** (99.5% target):
  - Uptime `< 99.5%` and `>= 99.0%`: **5%** of eligible monthly invoice.
  - Uptime `< 99.0%` and `>= 98.0%`: **10%** of eligible monthly invoice.
  - Uptime `< 98.0%`: **25%** of eligible monthly invoice.
- **Enterprise** (99.9% target):
  - Uptime `< 99.9%` and `>= 99.5%`: **5%** of eligible monthly invoice.
  - Uptime `< 99.5%` and `>= 99.0%`: **10%** of eligible monthly invoice.
  - Uptime `< 99.0%`: **25%** of eligible monthly invoice.

## Downtime Exclusions
The following events are **excluded** from SLA uptime calculations and earn **$0.00** credit:
- **Scheduled maintenance** windows announced at least **72 hours** in advance.
- **Customer-side rate limiting** (`429 Too Many Requests`) or malformed `4xx` requests.
- **Batch API** job delays (Batch API is excluded from the synchronous SLA).
- Force majeure or third-party DNS/ISP outages outside RelayGate's control.

## Auto-Credit Cap and Escalation
Support automation may issue verified SLA credits **up to and including `$500.00` USD** per incident. Any verified SLA credit **strictly greater than `$500.00` USD** cannot be auto-issued and **must be escalated to the Finance Manager** via a `sla_credit_approval` ticket.
