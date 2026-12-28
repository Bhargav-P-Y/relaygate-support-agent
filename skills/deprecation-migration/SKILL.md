---
name: deprecation-migration
description: Runbook for handling deprecated model inquiries (relay-core-2, relay-fast-2), sunset dates, breaking API changes, and tier-aware migration checklists.
---

# Model Deprecation & Migration Runbook

Use this skill whenever a customer asks about deprecated models, sunset dates, HTTP `410 Gone`, or migrating from `relay-core-2` / `relay-fast-2`.

## Required Procedure
1. **Check deprecation schedule and changelog**: Search `model_deprecations` and `changelog_2026` to confirm exact sunset dates and latest policy updates.
2. **Confirm target model pricing & limits**: Search `pricing_and_batch_api` and `rate_limits_v2` (never quote `rate_limits_v1_legacy` as current!).
3. **Check breaking API changes**: Explicitly call out `max_tokens_to_sample` -> `max_tokens` and omitting `temperature` when `thinking` is enabled.
4. **Check customer tier**: Optionally call `get_account_profile` so guidance reflects their workspace rate limits and ZDR status.
5. **Output an actionable migration checklist**: Timeline before sunset, parameter diff, eval verification step, and staged rollout.
