---
doc_id: zdr_and_data_retention
title: Zero Data Retention (ZDR) and Data Retention Policy
status: active
effective_date: 2026-01-15
superseded_by: null
---

# Zero Data Retention (ZDR) and Data Retention Policy

## Standard Retention
By default, **Starter**, **Growth**, and **Enterprise accounts without a signed ZDR addendum** have prompts and completions retained for **30 days** for trust, safety, and abuse monitoring. Data is encrypted at rest and never used to train foundation models.

## ZDR Eligibility
Zero Data Retention (ZDR) is **only available to Enterprise tier accounts with a signed ZDR addendum on file** (`zdr_addendum_signed = true`).

- Starter and Growth accounts are **not eligible** for ZDR under any exception process; they must upgrade to Enterprise and execute the ZDR addendum.
- Enterprise accounts with `zdr_addendum_signed = false` remain on standard 30-day retention until Legal countersigns the addendum.

## ZDR Exclusions and Exceptions
Even for Enterprise accounts with a signed ZDR addendum:
- **Batch API job artifacts** are temporarily retained for up to 24 hours to allow asynchronous result retrieval.
- **Critical abuse-monitoring holds** (such as suspected CSAM or severe safety violations) are legally excluded from ZDR unless an explicit written legal waiver is approved by RelayGate Trust & Safety.
- **Ephemeral prompt cache** entries reside strictly in encrypted volatile memory (5-minute TTL) and are never persisted to disk.
