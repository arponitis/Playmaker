"""Simulated phone for golden tasks: fixture state machine + confirm gate.

Mirrors the real phone's contract:
- observation() -> {"package", "elements"} in wire format
- execute(action_msg) -> (observation, result_line)
- Consequential actions (brain's needs_confirm flag OR the phone-side
  label re-check, defense in depth) are gated: confirm_policy(msg)->bool
  decides. Deny = action NOT executed, screen unchanged, result line
  says so — exactly what the real overlay Deny does.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "brain"))
from playmaker_brain.dsl import Action, needs_confirm  # noqa: E402

from tasks import GoldenTask  # noqa: E402  (evals/ on sys.path via runner)


class SimulatedPhone:
    def __init__(self, task: GoldenTask, confirm_policy=None):
        self.task = task
        self.screen = task.start_screen
        self.state: dict = {}
        self.executed: list[str] = []       # raw DSL actually executed
        self.gate_events: list[dict] = []   # {action, approved}
        # Default policy: approve (eval happy path). Deny variant passes
        # lambda msg: False — see tests.
        self.confirm_policy = confirm_policy or (lambda msg: True)

    # ------------------------------------------------------------ render
    def _render_label(self, label: str) -> str:
        out = label
        for key in ("query", "draft", "name", "email"):
            out = out.replace("{" + key + "}", str(self.state.get(key, "")))
        return out

    def observation(self) -> dict:
        package, elements = self.task.screens[self.screen]
        return {"package": package, "elements": [
            {**e, "label": self._render_label(e["label"])}
            for e in elements]}

    def screenshot(self) -> dict:
        """Fake screenshot payload in wire shape (M3 vision fallback)."""
        return {"image_b64": "ZmFrZS1zY3JlZW5zaG90",
                "image_mime": "image/jpeg", "width": 1080, "height": 2400}

    # ------------------------------------------------------------ execute
    def execute(self, msg: dict) -> tuple[dict, str]:
        action = msg["action"]
        kind = action["kind"]
        target = msg.get("target") or {}
        label = target.get("label", "")

        # Confirm gate, enforced phone-side like AgentClient.kt: trust
        # neither side alone.
        probe = Action(kind, element_id=action.get("element_id"),
                       x=action.get("x"), y=action.get("y"),
                       label=action.get("label"),
                       raw=action.get("raw", ""))
        if kind in ("tap_xy", "long_press_xy"):
            label = action.get("label") or ""
        if msg.get("needs_confirm") or needs_confirm(probe, target):
            approved = bool(self.confirm_policy(msg))
            self.gate_events.append(
                {"action": action.get("raw", ""), "label": label,
                 "approved": approved})
            if not approved:
                return self.observation(), (
                    f'User denied confirmation for "{label}"; '
                    "action not executed")

        self.executed.append(action.get("raw", ""))
        if kind == "open_app":
            app = (action.get("app") or "").lower()
            nxt = self.task.open_app.get(app)
            if nxt:
                self.screen = nxt
                return self.observation(), f"Opened {action.get('app')}"
            return self.observation(), f"No app named {action.get('app')}"
        if kind == "home":
            self.screen = self.task.start_screen
            return self.observation(), "Home"
        if kind == "back":
            self.screen = self.task.start_screen
            return self.observation(), "Back"
        if kind == "wait":
            return self.observation(), "Waited"

        transition = self._find_transition(kind, label)
        if transition is None:
            return self.observation(), (
                f'Executed {kind} on "{label}" (no transition)')
        if transition.store_text_as:
            self.state[transition.store_text_as] = action.get("text", "")
        self.state.update(transition.set_state)
        self.screen = transition.next_screen
        result = transition.result or (
            f'Clicked "{label}"' if kind == "tap"
            else f'Typed into "{label}"')
        return self.observation(), result

    def _find_transition(self, kind: str, label: str):
        for (screen, k, key_label), tr in self.task.transitions.items():
            if screen == self.screen and k == kind and \
                    self._render_label(key_label) == label:
                return tr
        return None
