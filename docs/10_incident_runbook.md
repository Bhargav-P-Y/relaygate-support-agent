---
doc_id: incident_runbook
title: Incident Triage and Escalation Runbook
status: active
effective_date: 2026-01-01
superseded_by: null
---

# Incident Triage and Escalation Runbook

## Severity Definitions
- **SEV1 (Critical)**: Total outage or **>= 15% error rate** (`500`/`529`) in any production region affecting synchronous inference. Acknowledgement SLA: **15 minutes**. Status page update cadence: every **30 minutes**. Page on-call SRE immediately.
- **SEV2 (High)**: Degraded latency (>3x p95 baseline) or partial regional errors between 2% and 14.9%. Acknowledgement SLA: **30 minutes**. Update cadence: every **60 minutes**.
- **SEV3 (Normal)**: Isolated configuration issues, documentation questions, or non-blocking feature bugs.

## Required Escalation Ticket Fields
When escalating an active incident to Engineering / On-Call SRE, always capture:
- `account_id`
- `severity` (`SEV1`, `SEV2`, or `SEV3`)
- Affected `region` and `incident_id` (if matched against active incidents)
- Sample `request_ids` and HTTP `error_codes`
- Brief `business_impact` statement
- Evidence citations from docs and incident records
