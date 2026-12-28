---
doc_id: error_codes_and_retries
title: HTTP Error Codes and Retry Guidance
status: active
effective_date: 2026-01-01
superseded_by: null
---

# HTTP Error Codes and Retry Guidance

## Retryable Errors
- **HTTP `429 Too Many Requests`**: Workspace hit RPM or TPM rate limits. Always honor the `Retry-After` response header, then apply exponential backoff with full jitter (initial delay 1s, cap 32s). Check `rate_limits_v2` for current limits.
- **HTTP `529 Overloaded`**: Transient upstream capacity saturation. Retry with exponential backoff and jitter up to **5 attempts**. Check active incidents if `529` persists across regions.
- **HTTP `500 Internal Server Error`**: Transient gateway error. Safe to retry when passing an **`Idempotency-Key` header** (keys remain deduplicated for **24 hours**).

## Non-Retryable Errors
Do not retry `400 Bad Request`, `401 Unauthorized`, `403 Forbidden`, or `410 Gone` blindly. Inspect the error payload (for example, `temperature` conflicts, missing permissions, or sunset model IDs) before resubmitting.
