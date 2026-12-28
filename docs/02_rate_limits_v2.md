---
doc_id: rate_limits_v2
title: Rate Limits Policy v2 (Current)
status: active
effective_date: 2026-03-01
superseded_by: null
---

# Rate Limits Policy v2 (Current)

## Tier Limits
Effective **2026-03-01**, RelayGate applies the following per-workspace rate limits across synchronous inference endpoints. These limits replace the legacy 2024 schedule (`rate_limits_v1_legacy`).

- **Starter**: 200 requests per minute (RPM) and 100,000 tokens per minute (TPM).
- **Growth**: 1,500 RPM and 1,000,000 TPM.
- **Enterprise**: 5,000 RPM and 5,000,000 TPM, with automatic short-duration burst capacity up to 8,000,000 TPM during traffic spikes under 60 seconds.

## Burst and Throttling Behavior
When a workspace exceeds either RPM or TPM, RelayGate returns HTTP `429 Too Many Requests` with a `Retry-After` header. Requests throttled by customer-side rate limits do not qualify as service downtime under the SLA.

## Quota Increases
Growth and Enterprise workspaces may request temporary or permanent quota increases through support. Starter accounts must upgrade to Growth before higher limits can be granted.
