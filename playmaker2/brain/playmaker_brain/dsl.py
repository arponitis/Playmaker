"""Action DSL: one terse line per step, e.g. `tap e12`, `type e4 "hello"`.

Terse output is a latency decision (see PLAN.md): ~8 decode tokens per step.
The parser is strict — anything it cannot validate is rejected so the agent
loop can ask the model to repair instead of executing a guess.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

ELEMENT_RE = re.compile(r"^e\d+$")
DIRECTIONS = ("up", "down", "left", "right")

# Labels that must never be tapped/typed without explicit user confirmation.
# Matched case-insensitively as whole words / phrases against the target
# element's label. Phone re-checks this independently (defense in depth).
CONFIRM_PATTERNS = [
    r"\bsend\b", r"\bpay\b", r"\bpayment\b", r"\bdelete\b", r"\bremove\b",
    r"\bpurchase\b", r"\bbuy\b", r"\bplace order\b", r"\bcheckout\b",
    r"\blog ?in\b", r"\bsign in\b", r"\btransfer\b", r"\bconfirm\b",
    r"\bsubscribe\b", r"\bbook\b", r"\bcall\b",
    # M4 additions: share/withdraw/authorize/install-class actions are
    # consequential even when the verb sounds friendly.
    r"\bshare\b", r"\bwithdraw\b", r"\bdeposit\b", r"\bauthorize\b",
    r"\bapprove\b", r"\bgrant\b", r"\binstall\b", r"\buninstall\b",
    r"\berase\b", r"\bfactory reset\b", r"\bunsubscribe\b",
    r"\bcancel (subscription|order|booking)\b",
]
_CONFIRM_RE = re.compile("|".join(CONFIRM_PATTERNS), re.IGNORECASE)
_SECRET_FIELD_RE = re.compile(
    r"\b(password|passcode|otp|one[- ]time code|verification code|"
    r"security code|pin|cvv|cvc|card number)\b", re.IGNORECASE)


class DslError(ValueError):
    pass


@dataclass
class Action:
    kind: str                      # tap|long_press|tap_xy|long_press_xy|type|open_app|swipe|scroll|back|home|wait|ask_user|done|fail
    element_id: str | None = None
    x: int | None = None           # tap_xy: normalized 0-1000 (vision)
    y: int | None = None
    label: str | None = None       # tap_xy: visible label the vision model saw
    text: str | None = None        # type text / ask_user question / done summary / fail reason
    app: str | None = None         # open_app target (name or package)
    direction: str | None = None   # swipe/scroll
    wait_ms: int | None = None
    raw: str = ""

    def to_dict(self) -> dict:
        return {k: v for k, v in {
            "kind": self.kind, "element_id": self.element_id,
            "x": self.x, "y": self.y, "label": self.label,
            "text": self.text, "app": self.app,
            "direction": self.direction, "wait_ms": self.wait_ms,
            "raw": self.raw,
        }.items() if v is not None}

    @property
    def is_terminal(self) -> bool:
        return self.kind in ("done", "fail", "ask_user")


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s[1:-1]
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1]
    return s


def parse_action(line: str) -> Action:
    """Parse one DSL line. Raises DslError on anything invalid."""
    raw = line.strip().strip("`").strip()
    if not raw:
        raise DslError("empty action")
    # Models sometimes prefix with numbering/bullets; strip one such prefix.
    raw = re.sub(r"^(?:\d+[.)]\s*|[-*]\s*)", "", raw)
    verb, _, rest = raw.partition(" ")
    verb = verb.lower()
    rest = rest.strip()

    if verb in ("tap", "click", "long_press", "longpress"):
        kind = "long_press" if verb.startswith("long") else "tap"
        eid = rest.split()[0] if rest else ""
        if not ELEMENT_RE.match(eid):
            raise DslError(f"{verb} needs an element id like e12, got {rest!r}")
        return Action(kind, element_id=eid, raw=raw)

    if verb in ("tap_xy", "long_press_xy"):
        # Vision grounding: tap_xy 500 620 "Play" — label optional in
        # syntax, but coordinate taps without one always confirm-gate
        # (see needs_confirm): blind taps don't get a free pass.
        m = re.match(r"^(\d{1,4})\s+(\d{1,4})(?:\s+(.+))?$", rest, re.DOTALL)
        if not m:
            raise DslError(
                f'{verb} needs: {verb} x y "label" (x,y 0-1000), got {raw!r}')
        x, y = int(m.group(1)), int(m.group(2))
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise DslError(f"{verb} coordinates must be 0-1000, got {x},{y}")
        label = _unquote(m.group(3)) if m.group(3) else None
        return Action(verb, x=x, y=y, label=label, raw=raw)

    if verb == "type":
        m = re.match(r"^(e\d+)\s+(.+)$", rest, re.DOTALL)
        if not m:
            raise DslError(f'type needs: type e4 "text", got {raw!r}')
        return Action("type", element_id=m.group(1),
                      text=_unquote(m.group(2)), raw=raw)

    if verb in ("open_app", "open", "launch"):
        if not rest:
            raise DslError("open_app needs an app name or package")
        return Action("open_app", app=_unquote(rest), raw=raw)

    if verb == "swipe":
        d = rest.lower()
        if d not in DIRECTIONS:
            raise DslError(f"swipe needs a direction {DIRECTIONS}, got {rest!r}")
        return Action("swipe", direction=d, raw=raw)

    if verb == "scroll":
        parts = rest.split()
        eid = None
        if parts and ELEMENT_RE.match(parts[0]):
            eid, parts = parts[0], parts[1:]
        if len(parts) != 1 or parts[0].lower() not in DIRECTIONS:
            raise DslError(f"scroll needs [eN] direction, got {raw!r}")
        return Action("scroll", element_id=eid,
                      direction=parts[0].lower(), raw=raw)

    if verb in ("back", "home"):
        return Action(verb, raw=raw)

    if verb == "wait":
        try:
            ms = int(float(rest)) if rest else 500
        except ValueError:
            raise DslError(f"wait needs milliseconds, got {rest!r}")
        if not 0 <= ms <= 10000:
            raise DslError("wait must be 0..10000 ms")
        return Action("wait", wait_ms=ms, raw=raw)

    if verb in ("ask_user", "done", "fail"):
        return Action(verb, text=_unquote(rest), raw=raw)

    raise DslError(f"unknown verb {verb!r} in {raw!r}")


def validate_against(action: Action, elements: list[dict]) -> dict | None:
    """Check element references exist and are actionable.

    Returns the target element dict (or None for element-free actions).
    Raises DslError when the model hallucinated an id or targets a
    password / disabled element.
    """
    if action.kind in ("tap_xy", "long_press_xy"):
        if action.x is None or action.y is None or \
                not (0 <= action.x <= 1000 and 0 <= action.y <= 1000):
            raise DslError("coordinate action out of range 0-1000")
        return None
    if action.element_id is None:
        return None
    by_id = {e["id"]: e for e in elements}
    el = by_id.get(action.element_id)
    if el is None:
        raise DslError(
            f"element {action.element_id} not on screen "
            f"(have {elements[0]['id']}..{elements[-1]['id']})" if elements
            else f"element {action.element_id} not on screen (screen empty)")
    if el.get("password"):
        raise DslError(f"element {action.element_id} is a password field; "
                       "never read or type passwords")
    if action.kind == "type" and not el.get("editable"):
        raise DslError(f"element {action.element_id} ({el.get('label')!r}) "
                       "is not editable")
    if action.kind == "type" and _SECRET_FIELD_RE.search(
            el.get("label") or ""):
        # OTP/PIN/card entry is the user's job, full stop — even when
        # the field is not marked password by the app.
        raise DslError(
            f"element {action.element_id} looks like a secret-entry "
            "field (OTP/PIN/card); the user enters secrets, not the agent")
    return el


def needs_confirm(action: Action, element: dict | None) -> bool:
    """Consequential-action gate: send/pay/delete/purchase/login etc."""
    if action.kind in ("tap_xy", "long_press_xy"):
        # Vision tap: gate on the label the model claims to see; no
        # label = blind coordinate tap = always confirm.
        if not action.label:
            return True
        return bool(_CONFIRM_RE.search(action.label))
    if action.kind not in ("tap", "long_press", "type"):
        return False
    label = (element or {}).get("label") or ""
    return bool(_CONFIRM_RE.search(label))
