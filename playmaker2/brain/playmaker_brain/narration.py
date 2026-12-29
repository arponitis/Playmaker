"""Spoken step narration (M3, redaction unified in M4): short summaries,
secrets never spoken.

The brain generates the narration line and ships it in the action /
terminal message; the phone's TTS speaks it verbatim (after its own
mirror redaction). Rules:
- Typed text is NEVER narrated (it may be a message, an email, a code).
- Password fields are described generically, never by content.
- OTP / verification codes and long digit runs are redacted from any
  free text (done/fail/ask_user summaries, labels).
"""
from __future__ import annotations

from .redaction import redact_for_speech as redact  # noqa: F401  (re-exported)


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
