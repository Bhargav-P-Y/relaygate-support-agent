---
name: incident-escalation
description: Triage runbook for live outages, elevated 500/529 errors, and SEV1/SEV2 escalations to On-Call SRE with required ticket metadata.
---

# Incident Escalation Runbook

Use this skill when a customer reports an active outage, elevated `500`/`529` error rates, regional latency spikes, or asks to open a SEV1/SEV2 ticket.

## Required Procedure
1. **Check active incidents immediately**: Call `list_active_incidents(include_resolved=True)` before making assumptions.
2. **Check retry & runbook docs**: Search `incident_runbook` and `error_codes_and_retries` for severity definitions and retry guidance (`Retry-After`, jitter, `Idempotency-Key`).
3. **Verify customer tier & support SLA**: Call `get_account_profile` to state accurate response SLAs (Enterprise 1h SEV1, Growth 8h, Starter 48h email).
4. **Determine severity**:
   - `SEV1`: total outage or >=15% error rate in any region.
   - `SEV2`: degraded latency (>3x p95) or 2%-14.9% partial errors.
   - `SEV3`: isolated config issue or non-blocking bug.
5. **Create structured escalation ticket** if active impact or unmitigated error rate is reported:
   - Call `create_escalation_ticket` with `category="incident"`, matching `severity`, region/incident ID, error codes, and doc/incident citations.
6. **Provide immediate mitigation**: Recommend exponential backoff + jitter (for `529`), `Idempotency-Key` (for `500`), or regional failover where relevant.
