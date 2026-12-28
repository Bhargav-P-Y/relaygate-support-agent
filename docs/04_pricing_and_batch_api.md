---
doc_id: pricing_and_batch_api
title: Pricing, Prompt Caching, and Batch API
status: active
effective_date: 2026-06-15
superseded_by: null
---

# Pricing, Prompt Caching, and Batch API

## Synchronous Model Pricing
All prices are per 1,000,000 tokens (USD) for synchronous inference:

- **relay-fast-3**: `$0.80` input / `$4.00` output
- **relay-core-3**: `$3.00` input / `$15.00` output
- **relay-ultra-3**: `$15.00` input / `$75.00` output

## Prompt Caching Multipliers
Effective **2026-02-01** (updated from the 2025 rate of `1.50x` write):

- **Cache write**: `1.25x` the base input token price.
- **Cache read**: `0.10x` the base input token price (90% savings on repeated cached prefixes).
- Minimum cacheable prefix length is 1,024 tokens for `relay-core-3` and `relay-ultra-3`, and 2,048 tokens for `relay-fast-3`. Ephemeral caches expire after 5 minutes of inactivity.

## Batch API Pricing and Limitations
The Batch API provides a **50% discount** on both input and output token prices for asynchronous workloads.

Important limitations:
- Jobs complete within a **24-hour completion window** (best effort, typically faster).
- Batch API workloads are **not covered by the synchronous latency or uptime SLA**, and do not qualify for SLA downtime credits.
- Batch API job artifacts are retained for up to 24 hours after completion until retrieved or deleted.
