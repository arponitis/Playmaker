"""UI-tree compaction: raw accessibility tree -> flat element list.

Output elements: {id, label, class, bounds, clickable, editable, enabled,
password}. IDs are stable within one observation (e1..eN, reading order).
Target <= ~1200 tokens rendered for the model; prefill is the latency
bottleneck, so compaction quality *is* speed.

The phone sends an already-compact list (TreeCompactor.kt mirrors these
rules); the brain re-compacts raw nested trees (simulated phone, future
clients) and normalizes either input through `normalize_observation`.
Password contents are never carried: password nodes get a placeholder
label and are marked non-actionable.
"""
from __future__ import annotations

import hashlib
import json

MAX_LABEL = 60
TOKEN_BUDGET = 1200


def _label(node: dict) -> str:
    if node.get("password"):
        return "[password field]"
    text = (node.get("text") or node.get("label") or "").strip()
    desc = (node.get("contentDescription") or "").strip()
    label = text or desc
    return label[:MAX_LABEL]


def _flatten(node: dict, out: list[dict]) -> None:
    if node.get("visible") is False:
        # Invisible subtrees are noise; skip entirely.
        return
    label = _label(node)
    clickable = bool(node.get("clickable"))
    editable = bool(node.get("editable"))
    # Keep a node if it says something or does something. Pure layout
    # containers (no label, not clickable/editable) are dropped, but we
    # still walk their children.
    if label or clickable or editable:
        out.append({
            "label": label,
            "class": (node.get("className") or node.get("class") or "")
                     .rsplit(".", 1)[-1],
            "bounds": node.get("bounds") or [0, 0, 0, 0],
            "clickable": clickable,
            "editable": editable,
            "enabled": node.get("enabled") is not False,
            "password": bool(node.get("password")),
        })
    for child in node.get("children") or []:
        _flatten(child, out)


def _dedupe(elements: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    out = []
    for e in elements:
        key = (e["label"], tuple(e["bounds"]), e["clickable"], e["editable"])
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out


def render(elements: list[dict]) -> str:
    """One line per element — the exact text the model sees."""
    lines = []
    for e in elements:
        flags = ""
        if e.get("clickable"):
            flags += " [tap]"
        if e.get("editable"):
            flags += " [type]"
        if not e.get("enabled", True):
            flags += " [disabled]"
        lines.append(f"{e['id']} {e['label']!r}{flags}")
    return "\n".join(lines)


def render_prompt(elements: list[dict]) -> str:
    """Prompt-safe rendering (M4): flagged injection labels are
    neutralized and sensitive patterns redacted before any model sees
    the screen. Canonical elements are untouched."""
    from .injection import prompt_label
    from .redaction import redact_sensitive
    lines = []
    for e in elements:
        flags = ""
        if e.get("clickable"):
            flags += " [tap]"
        if e.get("editable"):
            flags += " [type]"
        if not e.get("enabled", True):
            flags += " [disabled]"
        label = redact_sensitive(prompt_label(e))
        lines.append(f"{e['id']} {label!r}{flags}")
    return "\n".join(lines)


def estimate_tokens(text: str) -> int:
    # Rough English/code heuristic; good enough for budget enforcement.
    return max(1, len(text) // 4)


def compact_tree(root: dict, token_budget: int = TOKEN_BUDGET) -> list[dict]:
    """Raw nested tree -> compact element list with e1..eN ids."""
    flat: list[dict] = []
    _flatten(root, flat)
    return finalize(flat, token_budget)


def finalize(elements: list[dict], token_budget: int = TOKEN_BUDGET) -> list[dict]:
    """Dedupe, reading-order sort, budget-prune, assign ids."""
    elements = _dedupe([dict(e) for e in elements])
    # Reading order: top-to-bottom, then left-to-right.
    elements.sort(key=lambda e: (e["bounds"][1], e["bounds"][0]))
    # Budget: drop non-actionable labels first (they're context, not
    # targets), from the bottom of the screen up; then hard-truncate.
    while elements and estimate_tokens(render(_with_ids(elements))) > token_budget:
        idx = next((i for i in range(len(elements) - 1, -1, -1)
                    if not elements[i]["clickable"]
                    and not elements[i]["editable"]), None)
        if idx is None:
            elements.pop()
        else:
            elements.pop(idx)
    return _with_ids(elements)


def _with_ids(elements: list[dict]) -> list[dict]:
    return [{**e, "id": f"e{i + 1}"} for i, e in enumerate(elements)]


def normalize_observation(obs: dict) -> tuple[str, list[dict]]:
    """Accept phone-compact or raw-nested observations.

    Returns (package, elements). Phone input: {"package":..., "elements":[...]}
    Raw input: {"package":..., "tree": {nested node}}.
    """
    package = obs.get("package") or ""
    if obs.get("elements") is not None:
        els = []
        for e in obs["elements"]:
            els.append({
                "label": "[password field]" if e.get("password")
                         else (e.get("label") or "")[:MAX_LABEL],
                "class": e.get("class") or "",
                "bounds": e.get("bounds") or [0, 0, 0, 0],
                "clickable": bool(e.get("clickable")),
                "editable": bool(e.get("editable")),
                "enabled": e.get("enabled") is not False,
                "password": bool(e.get("password")),
            })
        # Phone already assigned ids in reading order; keep its order and
        # ids so execution-by-id matches what the phone snapshot holds.
        # Only re-id if ids are missing/duplicated.
        ids = [e.get("id") for e in obs["elements"]]
        if all(ids) and len(set(ids)) == len(ids):
            return package, [{**el, "id": i} for el, i in zip(els, ids)]
        return package, finalize(els)
    if obs.get("tree") is not None:
        return package, compact_tree(obs["tree"])
    return package, []


def screen_hash(package: str, elements: list[dict]) -> str:
    """Stable fingerprint for verifier diffs / loop detection.

    Bounds excluded (scroll jitter, clocks); labels+flags+package only.
    """
    payload = package + "|" + "|".join(
        f"{e['label']}:{int(bool(e.get('clickable')))}{int(bool(e.get('editable')))}"
        for e in elements)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
