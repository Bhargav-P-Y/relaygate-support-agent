---
doc_id: sso_scim_security
title: SSO, SCIM, and API Key Security
status: active
effective_date: 2026-01-01
superseded_by: null
---

# SSO, SCIM, and API Key Security

## SSO and SCIM Availability
- **Enterprise**: SAML 2.0 / OIDC Single Sign-On (SSO) **and** SCIM 2.0 automated user provisioning are **included** at no extra charge.
- **Growth**: SAML 2.0 SSO is available as a **`$200/month` add-on**. SCIM 2.0 provisioning is **not available** on Growth.
- **Starter**: Neither SSO nor SCIM is supported.

## API Key Management
RelayGate live API keys use the prefix `rg_live_`. Keys must be scoped to individual workspaces with least-privilege permissions (`inference:read`, `batch:write`, or `admin`) and rotated every **90 days**.

Never paste raw API keys, customer credit card numbers, or SSNs into support tickets or prompts. If a key is leaked or shared in plain text, immediately revoke it in the Workspace Security console and issue a replacement key.
