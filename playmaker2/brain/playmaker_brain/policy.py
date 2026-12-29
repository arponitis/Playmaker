"""Shared safety policy helpers (M4).

The phone is authoritative for allowlist / confirm gate / kill switch
(AgentClient.kt + Policy.kt mirror these rules); the brain applies the
same checks so a well-behaved planner never even proposes a refused
action, and so the simulated phone in evals enforces the identical
contract. A brain message can never widen the allowlist or disable a
gate: those fields are simply not read from the wire.
"""
from __future__ import annotations

# Foreground packages that are always allowed to be *in front* (the
# agent still cannot act inside another app until it is allowlisted
# or the allowlist is empty).
_ALWAYS_FOREGROUND = ("launcher", "com.android.systemui")


def normalize_allowlist(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        raw = raw.replace("\n", ",").split(",")
    return sorted({str(x).strip().lower() for x in raw if str(x).strip()})


def package_allowed(package: str, allowlist) -> bool:
    allow = normalize_allowlist(allowlist)
    if not allow:
        return True
    p = (package or "").lower()
    if any(p == a or a in p for a in _ALWAYS_FOREGROUND):
        return True
    return any(p == a or a in p for a in allow)


def app_allowed(app: str, allowlist) -> bool:
    """open_app target check by name or package substring."""
    allow = normalize_allowlist(allowlist)
    if not allow:
        return True
    a = (app or "").lower()
    return any(a == x or x in a or (len(a) >= 3 and a in x) for x in allow)
