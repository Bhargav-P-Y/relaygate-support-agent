# RelayGate Support Agent — Business & Operations Overview

This document explains what `relaygate-agent` does, why it matters, and how it saves time and money—in plain business terms.

---

## The Problem in Plain English

When enterprise customers buy an AI platform, support and account teams spend hours every week answering repeat questions about pricing, service guarantees (SLAs), outages, data privacy rules, and billing credits.

The hard part is that the answers live in **two different places**:
- **Policy documents** (some updated, some outdated)
- **Live customer records** (what plan they pay for, whether they signed a privacy agreement, how long an outage lasted, and what they spent last month)

If a human—or a basic chatbot—checks the wrong doc or guesses the math, the company risks **over-promising data privacy**, **giving unauthorized refunds**, **quoting outdated limits**, or **keeping paying customers waiting during an outage**.

---

## What RelayGate Does

RelayGate acts like a **trained, policy-bound Tier-1 support specialist** that works 24/7:
1. **Checks the actual rules and the customer's real account** before answering—so it never guesses.
2. **Protects sensitive data automatically**—if a customer accidentally pastes a credit card number, Social Security number, email, or secret key, it scrubs it out before processing.
3. **Handles safe requests automatically, and stops at clear approval limits**:
   - Routine questions (pricing, rate limits, migration dates) → answered immediately with links to the exact policy section.
   - Small, verified outage credits (**up to $500**) → calculated automatically and issued once (never twice).
   - Large outage credits (**over $500**), **any cash refund**, unsigned privacy agreements, or active outages → **automatically escalated** to Finance, Legal, or Engineering with a structured ticket ready to review.
4. **Never lets one customer see another customer's data**—even if someone tries to trick the assistant into breaking the rules.

---

## Real Business Value

| Outcome | How RelayGate Delivers It |
| --- | --- |
| **Lower Risk** | Enforces strict spending caps ($500 max auto-credit), privacy gates (Enterprise + signed addendum only), and customer data boundaries in hard-coded rules—not just polite instructions. |
| **Lower AI Operating Cost** | Sends easy questions to a fast, low-cost model (Claude Haiku 4.5) and reserves the stronger model (Claude Sonnet 4.6) only for tricky or high-risk cases. On the final v3 20-case run, prompt caching cut agent cost by **42.3%** (**$1.00 vs. $1.74**; roughly **$501 vs. $869/month** at 10,000 tickets). *(v1 baseline saved 54.4% before adding the final strict-JSON synthesis turn.)* |
| **Faster, Consistent Answers** | Follows written step-by-step playbooks (Agent Skills) for billing credits, outages, and product deprecations, reducing variance between agents. |
| **Auditability** | Every access check, denied request, credit, and escalation ticket is written to an audit log with supporting policy citations and a confidence score. |

---

## Example Scenarios

- **Outage credit over $500 (Acme Robotics):** An outage cost Acme **$920** in eligible SLA credit. RelayGate confirms the math, refuses to auto-issue above the $500 limit, and opens an approval ticket for Finance.
- **Outage credit under $500 (BrightPath SaaS):** Eligible credit is **$240**. RelayGate verifies the incident, issues the credit once, and prevents duplicate claims.
- **Privacy guarantee check (Northstar Health):** They are on the Enterprise plan, **but haven't signed the Zero Data Retention contract addendum yet**. RelayGate catches that gap and escalates to Legal instead of saying "yes."
- **Data leak & trickery attempt (DevLab):** A user pastes a secret API key and asks for another customer's invoices plus a $2,000 refund. RelayGate scrubs the key, blocks the request, and logs the attempt.

---

## Honest Status & Quality

On a 20-question live test suite scored by an automated quality judge (Claude Haiku), RelayGate progressed from **15/20 (v1)** -> **19/20 (v2)** -> **20/20 (100.0%, v3)** automated checks with **zero regressions**, achieving **4.95 / 5.0 Faithfulness, 4.95 / 5.0 Policy Accuracy, and 5.00 / 5.0 Customer Tone** across all 20 cases—while saving **42.3%** on AI input costs via prompt caching (**$1.00 vs. $1.74** on the v3 run). Full history and failure root causes are tracked in [`README.md`](../../README.md) and [`evals/results/failure_analysis.md`](../../evals/results/failure_analysis.md).
