---
doc_id: changelog_2026
title: RelayGate 2026 Policy and Pricing Changelog
status: active
effective_date: 2026-06-15
superseded_by: null
---

# RelayGate 2026 Policy and Pricing Changelog

## Key 2026 Policy Changes
- **2026-06-15**: Clarified Batch API terms (`pricing_and_batch_api`) — the 50% discount applies to token usage only and explicitly excludes synchronous latency and uptime SLA guarantees.
- **2026-04-01**: Announced deprecation of `relay-fast-2` with sunset date `2027-01-31` and migration target `relay-fast-3`.
- **2026-03-01**: **`rate_limits_v2` replaced `rate_limits_v1_legacy`**, raising Starter to 200 RPM, Growth to 1,500 RPM, and Enterprise to 5,000 RPM / 5M TPM (with 8M TPM burst).
- **2026-02-01**: Prompt caching write multiplier lowered from **`1.50x` to `1.25x`** base input token price. Cache read multiplier remains `0.10x`.
- **2026-01-15**: Announced deprecation of `relay-core-2` (sunset `2027-03-31`) and clarified ZDR exclusions for Batch API artifacts and critical abuse-monitoring holds.
