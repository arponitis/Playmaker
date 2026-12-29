"""Sensitive-data redaction (M4 hardening).

One implementation, three boundaries:

- **Prompt**: screen-derived text (element labels, history, notes) is
  redacted before it reaches a model. The user's own goal is NOT
  redacted for the model — it is the trusted instruction and may carry
  data the user explicitly wants typed (e.g. an email address in a
  form goal). Screen content is untrusted and gets no such pass.
- **Trace**: everything is redacted, goal included. Traces are for
  debugging/evals; they must never become a credential/PII store.
- **Speech**: narration uses the stricter `redact_for_speech`, which
  also strips standalone digit codes (a spoken OTP is a leaked OTP,
  and nobody needs a year read back to them mid-task).

Canonical elements in memory are never mutated: redaction happens at
the render/trace boundary so execution-by-id and label matching still
see the real screen. Password contents never enter the pipeline at
all (compaction replaces them with a placeholder upstream).
"""
from __future__ import annotations

import re

# "password hunter2", "OTP: 1234", "verification code is 483920"
_SECRET_PHRASE_RE = re.compile(
    r"\b(password|passcode|otp|one[- ]time code|verification code|"
    r"security code|pin|api[- ]?key|access token|auth token)"
    r"(\s*(?:is|:|=)\s*|\s+)(\S+)",
    re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# US SSN, dashed/spaced. Bare 9-digit runs are handled by long-digits.
_SSN_RE = re.compile(r"\b\d{3}[ -]\d{2}[ -]\d{4}\b")
# Card-like: 4-4-4-4 / 4-6-5 grouping, or 13-19 contiguous digits.
# Luhn-checked before redacting so order numbers survive.
_CARD_GROUPED_RE = re.compile(r"\b(?:\d{4}[ -]){3}\d{4}\b|\b\d{4}[ -]\d{6}[ -]\d{5}\b")
_CARD_BARE_RE = re.compile(r"\b\d{13,19}\b")
# Phone: +1 (555) 123-4567 / 555-123-4567 / 555.123.4567 / +44 20 7946 0958.
# Requires separators or a leading + so plain numbers/times survive.
_PHONE_RE = re.compile(
    r"(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[ .-])\d{3}[ .-]\d{4}\b"
    r"|\+\d{1,3}(?:[ .-]\d{2,4}){2,4}\b")
# Long digit runs with separators (account numbers etc.).
_LONG_DIGITS_RE = re.compile(r"\b(?:\d[ -]?){9,}\d\b")
# Speech-only: standalone 4-8 digit codes, optionally grouped.
_CODE_RE = re.compile(r"\b\d{4,8}\b|\b\d{2,4}(?:[ -]\d{2,4}){1,2}\b")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _card_sub(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return "[redacted card]" if _luhn_ok(digits) else match.group(0)


def redact_sensitive(text: str) -> str:
    """Prompt/trace redaction: secrets + PII, low false-positive rate."""
    if not text:
        return ""
    out = _SECRET_PHRASE_RE.sub(r"\1 [redacted]", text)
    out = _EMAIL_RE.sub("[redacted email]", out)
    out = _SSN_RE.sub("[redacted ssn]", out)
    out = _CARD_GROUPED_RE.sub(_card_sub, out)
    out = _CARD_BARE_RE.sub(_card_sub, out)
    out = _PHONE_RE.sub("[redacted phone]", out)
    out = _LONG_DIGITS_RE.sub("[redacted number]", out)
    return out


def redact_for_speech(text: str) -> str:
    """Narration redaction: sensitive + standalone codes. Stricter."""
    if not text:
        return ""
    out = redact_sensitive(text)
    out = _CODE_RE.sub("[redacted code]", out)
    return out


def redact_deep(obj):
    """Recursively redact every string in a JSON-shaped structure.

    Used by the trace recorder so no field (goal, elements, raw model
    output, action text) can smuggle secrets into the JSONL. Keys that
    hold image payloads are dropped to a length marker — screenshots
    are never persisted in traces.
    """
    if isinstance(obj, str):
        return redact_sensitive(obj)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in ("image_b64", "screenshot", "image") and isinstance(v, str):
                out[k] = f"[image omitted, {len(v)} chars]"
            else:
                out[k] = redact_deep(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_deep(v) for v in obj]
    return obj
