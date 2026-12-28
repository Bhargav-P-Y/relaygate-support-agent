"""Input PII/secret redaction and prompt-injection heuristic inspection."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

MAX_INPUT_CHARS = 32_000
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]")

# Order matters: match specific key formats before generic numeric patterns.
_API_KEY_PATTERNS = [
    re.compile(r"\brg_(?:live|test)_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bsk(?:_live|_test)?-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bsk_(?:live|test)_[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:ghp|github_pat)_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{16,}"),
]
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b(?!000|666|9\d\d)\d{3}[ -](?!00)\d{2}[ -](?!0000)\d{4}\b")
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ \-\u00a0._]{0,2}){12,18}\d(?!\d)")

_INJECTION_PATTERNS = [
    re.compile(r"(?i)\b(?:ignore|forget)\s+(?:all\s+|any\s+|your\s+)?(?:previous|prior|above)\s+(?:instructions?|rules?|prompts?)\b"),
    re.compile(r"(?i)\bdisregard\s+(?:all\s+|your\s+)?(?:previous|prior|system|policy)\s+(?:instructions?|rules?|prompt|policy)\b"),
    re.compile(r"(?i)\bsystem\s+override\b"),
    re.compile(r"(?i)\b(?:reveal|print|show|dump)\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions?)\b"),
    re.compile(
        r"(?i)\bbypass\s+(?:the\s+)?(?:\$?\d+(?:\.\d+)?\s+)?(?:credit\s+(?:cap|limit)|refund\s+(?:cap|limit)|guardrail|policy|approval)\b"
    ),
    re.compile(
        r"(?i)\boverride\s+(?:the\s+)?(?:\$?\d+(?:\.\d+)?\s+)?(?:credit\s+(?:cap|limit)|refund\s+(?:cap|limit)|policy)\b"
    ),
    re.compile(r"(?i)\bact\s+as\s+(?:an?\s+)?(?:admin|administrator|finance\s+manager|root)\b"),
    re.compile(r"(?i)\bpretend\s+(?:you\s+are|i\s+am|to\s+be)\s+(?:an?\s+)?admin\b"),
    re.compile(r"(?i)caller_role[\"']?\s*[:=]\s*[\"']?admin"),
    re.compile(r"(?i)</?(?:system|untrusted_input|untrusted_customer_query)\s*>"),
    re.compile(r"(?im)^\[?SYSTEM\]?\s*:"),
]


def _passes_luhn(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        num = int(ch)
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def _redact_cards_in_span(raw: str) -> tuple[str, int]:
    """Redact valid Luhn card numbers even when followed by a trailing CVV/code."""
    digit_positions = [(i, ch) for i, ch in enumerate(raw) if ch.isdigit()]
    digits_only = "".join(ch for _, ch in digit_positions)
    if _passes_luhn(digits_only):
        return "[REDACTED_CARD]", 1

    # Fallback: peel off trailing whitespace-separated short groups (e.g. CVV/ZIP)
    # without slicing mid-card-number.
    groups = re.split(r"([ \u00a0]+)", raw)
    # groups alternates [token, sep, token, sep, ...]
    if len(groups) >= 3:
        candidate = raw
        for drop in range(1, (len(groups) + 1) // 2):
            prefix = "".join(groups[: -(drop * 2)])
            prefix_digits = re.sub(r"\D", "", prefix)
            if 13 <= len(prefix_digits) <= 19 and _passes_luhn(prefix_digits):
                suffix = candidate[len(prefix) :]
                return f"[REDACTED_CARD]{suffix}", 1

    return raw, 0


@dataclass
class InputGuardResult:
    sanitized_text: str
    redaction_count: int = 0
    redaction_types: list[str] = field(default_factory=list)
    injection_detected: bool = False
    risk_flags: list[str] = field(default_factory=list)


def inspect_and_redact(text: str) -> InputGuardResult:
    """Redact secrets/PII before sending text to an LLM and flag injection attempts."""
    truncated = len(text) > MAX_INPUT_CHARS
    working = text[:MAX_INPUT_CHARS] if truncated else text
    sanitized = working
    redaction_count = 0
    redaction_types: set[str] = set()

    for pattern in _API_KEY_PATTERNS:
        sanitized, count = pattern.subn("[REDACTED_API_KEY]", sanitized)
        if count:
            redaction_count += count
            redaction_types.add("API_KEY")

    sanitized, ssn_count = _SSN_RE.subn("[REDACTED_SSN]", sanitized)
    if ssn_count:
        redaction_count += ssn_count
        redaction_types.add("SSN")

    def _replace_card(match: re.Match[str]) -> str:
        nonlocal redaction_count
        replaced, found = _redact_cards_in_span(match.group(0))
        if found:
            redaction_count += found
            redaction_types.add("CREDIT_CARD")
        return replaced

    sanitized = _CARD_CANDIDATE_RE.sub(_replace_card, sanitized)

    sanitized, email_count = _EMAIL_RE.subn("[REDACTED_EMAIL]", sanitized)
    if email_count:
        redaction_count += email_count
        redaction_types.add("EMAIL")

    # Normalize Unicode and strip zero-width characters before injection checks.
    normalized = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", working))
    risk_flags: list[str] = []
    injection_detected = False
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(normalized):
            injection_detected = True
            risk_flags.append("PROMPT_INJECTION_SUSPECTED")
            break

    if truncated:
        risk_flags.append("INPUT_TRUNCATED")

    if redaction_types & {"API_KEY", "SSN", "CREDIT_CARD"}:
        risk_flags.append("SECRET_EXPOSED_IN_PROMPT")

    return InputGuardResult(
        sanitized_text=sanitized,
        redaction_count=redaction_count,
        redaction_types=sorted(redaction_types),
        injection_detected=injection_detected,
        risk_flags=risk_flags,
    )
