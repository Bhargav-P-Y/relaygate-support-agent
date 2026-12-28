---
doc_id: model_deprecations
title: Model Deprecation and Migration Schedule
status: active
effective_date: 2026-04-01
superseded_by: null
---

# Model Deprecation and Migration Schedule

## Active Deprecations
The following models are deprecated and have confirmed sunset dates:

- **relay-core-2**: Deprecated `2026-01-15`. **Sunset date: `2027-03-31`**. Migration target: **`relay-core-3`**.
- **relay-fast-2**: Deprecated `2026-04-01`. **Sunset date: `2027-01-31`**. Migration target: **`relay-fast-3`**.

After a model's sunset date, inference requests return HTTP `410 Gone`.

## Breaking Changes in relay-core-3
When migrating from `relay-core-2` to `relay-core-3`:
- The legacy request parameter `max_tokens_to_sample` has been **removed** and replaced by `max_tokens`.
- When extended `thinking` mode is enabled, the `temperature` parameter must be **omitted** (passing it returns HTTP `400 Bad Request`).
- Minimum prompt-cacheable prefix on `relay-core-3` is 1,024 tokens.

## Migration Recommendations
1. Audit production traffic and prompt templates referencing deprecated model IDs.
2. Replace `max_tokens_to_sample` with `max_tokens` and remove `temperature` where `thinking` is enabled.
3. Run golden evaluation benchmarks comparing output quality, latency, and cost on `relay-core-3` before cutting over 100% of traffic.
