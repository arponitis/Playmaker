"""Spoken step narration (M3): short summaries, secrets never spoken.

The brain generates the narration line and ships it in the action /
terminal message; the phone's TTS speaks it verbatim (after its own
mirror redaction). Rules:
- Typed text is NEVER narrated (it may be a message, an email, a code).
- Password fields are described generically, never by content.
- OTP / verification codes and long digit runs are redacted from any
  free text (done/fail/ask_user summaries, labels).
"""
from __future__ import annotations

import re

# "code is 483920", "OTP: 1234", "password hunter2", "passcode 9988"
_SECRET_PHRASE_RE = re.compile(
    r"\b(password|passcode|otp|one[- ]time code|verification code|pin)"
    r"(\s*(?:is|:|=)\s*|\s+)(\S+)",
    re.IGNORECASE)
# Standalone 4-8 digit codes, optionally grouped ("483 920", "12-34-56").
_CODE_RE = re.compile(r"\b\d{4,8}\b|\b\d{2,4}(?:[ -]\d{2,4}){1,2}\b")
# Long digit runs (card / account numbers), with separators.
_LONG_DIGITS_RE = re.compile(r"\b(?:\d[ -]?){9,}\d\b")


def redact(text: str) -> str:
    """Strip secrets from free text before it is spoken or logged aloud."""
    if not text:
        return ""
    out = _SECRET_PHRASE_RE.sub(r"\1 [redacted]", text)
    out = _LONG_DIGITS_RE.sub("[redacted number]", out)
    out = _CODE_RE.sub("[redacted code]", out)
    return out


def _label(target: dict | None) -> str:
    if not target:
        return ""
    if target.get("password"):
        return "the password field"
    label = redact((target.get("label") or "").strip())
    return f'"{label}"' if label else ""


def summarize_action(action, target: dict | None = None) -> str:
    """One short spoken line for an action about to execute."""
    kind = action.kind
    label = _label(target)
    if kind == "tap":
        return f"Tapping {label}." if label else "Tapping."
    if kind == "long_press":
        return f"Long-pressing {label}." if label else "Long-pressing."
    if kind in ("tap_xy", "long_press_xy"):
        what = redact(action.label or "")
        verb = "Tapping" if kind == "tap_xy" else "Long-pressing"
        return f'{verb} "{what}" on screen.' if what else f"{verb} on screen."
    if kind == "type":
        # Never speak the typed text itself.
        return f"Typing into {label}." if label else "Typing."
    if kind == "open_app":
        return f"Opening {redact(action.app or 'app')}."
    if kind == "swipe":
        return f"Swiping {action.direction}."
    if kind == "scroll":
        return f"Scrolling {action.direction}."
    if kind == "back":
        return "Going back."
    if kind == "home":
        return "Going home."
    if kind == "wait":
        return "Waiting."
    return ""


def summarize_terminal(kind: str, text: str) -> str:
    clean = redact(text or "")
    if kind == "done":
        return f"Done. {clean}".strip()
    if kind == "fail":
        return f"Failed. {clean}".strip()
    if kind == "ask_user":
        return f"I need you. {clean}".strip()
    return clean
