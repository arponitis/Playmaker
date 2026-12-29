"""Agent session loop + verifier.

One action per step. After each executed action the phone sends a new
observation; the verifier diffs screen hashes:
- changed            -> progress, continue
- unchanged (1st)    -> retry the same action once (taps get eaten)
- unchanged (2nd)    -> re-plan with a note to the model
- same screen 3x     -> loop: stop and ask_user
Step budget caps total actions. Every step is traced as JSONL.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .backends import BackendError, StepContext
from .compaction import normalize_observation, screen_hash
from .dsl import Action, DslError, needs_confirm, parse_action, validate_against
from .narration import summarize_action, summarize_terminal
from .vision import VISION_BUDGET_FRACTION, VisionContext, assess_thin

# Actions where an unchanged screen is expected, not a failure.
_NO_CHANGE_OK = {"wait", "ask_user", "done", "fail"}


@dataclass
class StepRecord:
    step: int
    package: str
    screen_hash: str
    element_count: int
    raw_model_output: str = ""
    action: dict | None = None
    needs_confirm: bool = False
    verdict: str = ""          # progress|retry|replan|loop|terminal|invalid
    vision: bool = False       # M3: decided by Tier-2 vision fallback
    thin_reasons: list | None = None
    vision_fraction: float | None = None   # vision steps / total steps
    vision_budget_exceeded: bool = False   # >20% vision (PLAN.md guard)
    latency_ms: float | None = None
    usage: dict | None = None
    note: str = ""

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in ("", None)}


class TraceRecorder:
    """Append-only JSONL trace: one line per step, plus session header/end."""

    def __init__(self, trace_dir: str | Path | None, session_id: str):
        self.path: Path | None = None
        self.records: list[dict] = []
        if trace_dir:
            d = Path(trace_dir)
            d.mkdir(parents=True, exist_ok=True)
            self.path = d / f"trace-{session_id}.jsonl"

    def write(self, record: dict) -> None:
        self.records.append(record)
        if self.path:
            with self.path.open("a") as f:
                f.write(json.dumps(record) + "\n")


@dataclass
class AgentSession:
    """Stateful loop driven by observations from the phone.

    Usage: start(goal, first_observation) -> action message dict.
    Then repeatedly: observe(new_observation, last_result) -> next action
    message. Terminal messages have type done|fail|ask_user.
    """
    backend: object
    vision_backend: object = None   # M3 Tier-2; None = tree-only
    vision_budget: float = VISION_BUDGET_FRACTION
    goal: str = ""
    max_steps: int = 25
    trace: TraceRecorder | None = None
    step: int = 0
    history: list[str] = field(default_factory=list)
    _prev_hash: str = ""
    _same_screen_count: int = 0
    _pending: Action | None = None       # last action sent, awaiting result
    _pending_retried: bool = False
    _note: str = ""
    finished: bool = False
    vision_steps: int = 0
    _vision_attempted: set = field(default_factory=set)  # screen hashes
    _awaiting_screenshot: dict | None = None
    _last_latency: float | None = None

    # ------------------------------------------------------------ public
    def start(self, goal: str, observation: dict) -> dict:
        self.goal = goal
        if self.trace:
            self.trace.write({"type": "session_start", "goal": goal,
                              "ts": time.time()})
        return self._decide(observation)

    def observe(self, observation: dict, last_result: str = "") -> dict:
        if self.finished:
            return {"type": "fail", "reason": "session already finished"}
        package, elements = normalize_observation(observation)
        h = screen_hash(package, elements)

        verdict, note = self._verify(h, last_result)
        if verdict == "loop":
            return self._terminal("ask_user",
                                  "Same screen 3 times; stopping to avoid a loop. "
                                  f"Last action: {self.history[-1] if self.history else 'none'}",
                                  package, h, len(elements), verdict)
        if verdict == "retry" and self._pending is not None:
            self._pending_retried = True
            return self._emit(
                self._pending, package, elements, h, verdict="retry",
                raw=self._pending.raw,
                vision=self._pending.kind in ("tap_xy", "long_press_xy"))
        self._note = note
        return self._decide(observation, package, elements, h)

    def pause(self) -> dict:
        """User grabbed control (bubble Pause / volume key). Trace only;
        the phone stops executing and holds its next observation."""
        if self.trace:
            self.trace.write({"type": "paused", "step": self.step,
                              "ts": time.time()})
        return {"type": "paused", "step": self.step}

    def resume(self, observation: dict, last_result: str = "") -> dict:
        """Resume after take-over: discard the in-flight action and
        re-decide from a fresh observation of wherever the user left
        the phone. The discarded action is never retried blindly."""
        if self.finished:
            return {"type": "fail", "reason": "session already finished"}
        self._pending = None
        self._pending_retried = False
        self._same_screen_count = 0
        self._awaiting_screenshot = None
        if self.trace:
            self.trace.write({"type": "resumed", "step": self.step,
                              "last_result": last_result,
                              "ts": time.time()})
        self._note = ("User paused, took over, and resumed. Re-plan from "
                      "the current screen; do not assume the previous "
                      "action executed.")
        return self._decide(observation)

    def observe_screenshot(self, image_b64: str, image_mime: str = "image/jpeg",
                           observation: dict | None = None,
                           last_result: str = "") -> dict:
        """Phone answered a screenshot_request: run Tier-2 vision."""
        awaiting = self._awaiting_screenshot or {}
        self._awaiting_screenshot = None
        if observation:
            package, elements = normalize_observation(observation)
            h = screen_hash(package, elements)
        else:
            package = awaiting.get("package", "")
            elements = awaiting.get("elements", [])
            h = awaiting.get("hash", "")
        self._vision_attempted.add(h)
        assessment = awaiting.get("assessment")
        thin_reasons = assessment.reasons if assessment else []
        if not image_b64 or len(image_b64) > 12_000_000:
            self._note = ("Screenshot unavailable or too large; plan from "
                          "the (thin) tree as best you can, or ask_user.")
            return self._decide(observation or
                                {"package": package, "elements": elements},
                                package, elements, h)
        ctx = VisionContext(
            goal=self.goal, package=package, elements=elements,
            history=self.history, note=self._note,
            image_b64=image_b64, image_mime=image_mime or "image/jpeg",
            thin_reasons=thin_reasons)
        self._note = ""
        action, raw, error = self._ask_vision(ctx, elements)
        if action is None:
            return self._terminal("fail", error, package, h,
                                  len(elements), "invalid", raw=raw)
        if action.is_terminal:
            return self._terminal(action.kind, action.text or "", package,
                                  h, len(elements), "terminal", raw=raw)
        return self._emit(action, package, elements, h,
                          verdict="progress", raw=raw, vision=True,
                          thin_reasons=thin_reasons)

    def screenshot_unavailable(self, reason: str,
                               observation: dict) -> dict:
        """Phone could not capture (no MediaProjection consent etc.):
        fall back to tree planning for this screen, never loop asking."""
        awaiting = self._awaiting_screenshot or {}
        self._awaiting_screenshot = None
        package, elements = normalize_observation(observation)
        h = screen_hash(package, elements)
        self._vision_attempted.add(h)
        if awaiting.get("hash"):
            self._vision_attempted.add(awaiting["hash"])
        if self.trace:
            self.trace.write({"type": "screenshot_unavailable",
                              "reason": reason, "step": self.step,
                              "ts": time.time()})
        self._note = (f"Screenshot unavailable ({reason}); the tree is "
                      "thin. Plan from the tree as best you can, or "
                      "ask_user if you cannot proceed safely.")
        return self._decide(observation, package, elements, h)

    # ----------------------------------------------------------- verifier
    def _verify(self, h: str, last_result: str) -> tuple[str, str]:
        if h == self._prev_hash and self._pending is not None \
                and self._pending.kind not in _NO_CHANGE_OK:
            self._same_screen_count += 1
            if self._same_screen_count >= 3:
                return "loop", ""
            if not self._pending_retried:
                return "retry", ""
            return "replan", ("Screen did not change after "
                               f"'{self._pending.raw}' (retried once). "
                               f"Phone result: {last_result or 'ok'}. "
                               "Try a different element or approach.")
        self._same_screen_count = 0
        self._pending_retried = False
        return "progress", ""

    # -------------------------------------------------------------- decide
    def _decide(self, observation: dict, package: str | None = None,
                elements: list[dict] | None = None, h: str | None = None) -> dict:
        if package is None or elements is None:
            package, elements = normalize_observation(observation)
            h = screen_hash(package, elements)
        if self.step >= self.max_steps:
            return self._terminal("fail",
                                  f"step budget exhausted ({self.max_steps})",
                                  package, h, len(elements), "terminal")

        assessment = assess_thin(elements)
        if assessment.thin and self.vision_backend is not None \
                and h not in self._vision_attempted:
            self._awaiting_screenshot = {
                "package": package, "elements": elements, "hash": h,
                "assessment": assessment}
            if self.trace:
                self.trace.write({"type": "screenshot_request",
                                  "step": self.step + 1,
                                  "thin": assessment.to_dict(),
                                  "ts": time.time()})
            return {"type": "screenshot_request", "step": self.step + 1,
                    "reason": "; ".join(assessment.reasons),
                    "thin": assessment.to_dict(),
                    "narration": "This screen is mostly pictures. "
                                 "Taking a screenshot to look."}
        if assessment.thin and not self._note:
            self._note = ("Screen tree is thin ("
                          + "; ".join(assessment.reasons)
                          + ") and no vision fallback is available.")

        ctx = StepContext(goal=self.goal, package=package, elements=elements,
                          history=self.history, note=self._note)
        self._note = ""
        action, raw, error = self._ask_backend(ctx, elements)
        if action is None:
            return self._terminal("fail", error, package, h,
                                  len(elements), "invalid", raw=raw)
        if action.is_terminal:
            kind = action.kind
            return self._terminal(kind, action.text or "", package, h,
                                  len(elements), "terminal", raw=raw)
        return self._emit(action, package, elements, h,
                          verdict="progress", raw=raw)

    def _ask_backend(self, ctx: StepContext,
                     elements: list[dict]) -> tuple[Action | None, str, str]:
        """Decide + parse + validate, with one repair round-trip."""
        repair = ""
        for _attempt in range(2):
            ctx.repair = repair
            t0 = time.monotonic()
            try:
                raw = self.backend.decide(ctx)
            except BackendError as e:
                return None, "", str(e)
            self._last_latency = (time.monotonic() - t0) * 1000
            try:
                action = parse_action(raw)
                validate_against(action, elements)
                return action, raw, ""
            except DslError as e:
                repair = f"{raw!r} -> {e}"
        return None, raw, f"model output invalid twice: {repair}"

    def _ask_vision(self, ctx: VisionContext,
                    elements: list[dict]) -> tuple[Action | None, str, str]:
        """Vision decide + parse + validate, one repair round-trip."""
        repair = ""
        for _attempt in range(2):
            ctx.repair = repair
            t0 = time.monotonic()
            try:
                raw = self.vision_backend.decide_vision(ctx)
            except BackendError as e:
                return None, "", str(e)
            self._last_latency = (time.monotonic() - t0) * 1000
            try:
                action = parse_action(raw)
                validate_against(action, elements)
                return action, raw, ""
            except DslError as e:
                repair = f"{raw!r} -> {e}"
        return None, raw, f"vision output invalid twice: {repair}"

    def _vision_fraction(self) -> float:
        return round(self.vision_steps / self.step, 3) if self.step else 0.0

    def _emit(self, action: Action, package: str, elements: list[dict],
              h: str, verdict: str, raw: str, vision: bool = False,
              thin_reasons: list | None = None) -> dict:
        self.step += 1
        if vision and verdict != "retry":
            self.vision_steps += 1
        self._pending = action
        self._prev_hash = h
        if verdict != "retry":
            self.history.append(action.raw)
            self._pending_retried = False
        element = next((e for e in elements
                        if e["id"] == action.element_id), None)
        confirm = needs_confirm(action, element)
        fraction = self._vision_fraction()
        record = StepRecord(
            step=self.step, package=package, screen_hash=h,
            element_count=len(elements), raw_model_output=raw,
            action=action.to_dict(), needs_confirm=confirm, verdict=verdict,
            vision=vision or action.kind in ("tap_xy", "long_press_xy"),
            thin_reasons=thin_reasons,
            vision_fraction=fraction,
            vision_budget_exceeded=fraction > self.vision_budget,
            latency_ms=getattr(self, "_last_latency", None),
            usage=getattr(self.vision_backend if vision else self.backend,
                          "last_usage", None))
        if self.trace:
            self.trace.write({"type": "step", **record.to_dict(),
                              "elements": elements})
        msg = {"type": "action", "step": self.step,
               "action": action.to_dict(), "needs_confirm": confirm,
               "vision": record.vision,
               "vision_fraction": fraction,
               "vision_budget_exceeded": record.vision_budget_exceeded,
               "narration": summarize_action(action, element)}
        if element is not None:
            # Resolved target so the phone can execute by bounds/label
            # even if its tree shifted slightly since the snapshot.
            msg["target"] = {k: element.get(k) for k in
                             ("id", "label", "bounds", "clickable",
                              "editable", "password")}
        return msg

    def _terminal(self, kind: str, text: str, package: str, h: str,
                  element_count: int, verdict: str, raw: str = "") -> dict:
        self.finished = True
        fraction = self._vision_fraction()
        if self.trace:
            self.trace.write({"type": "session_end", "outcome": kind,
                              "text": text, "steps": self.step,
                              "vision_steps": self.vision_steps,
                              "vision_fraction": fraction,
                              "vision_budget_exceeded":
                                  fraction > self.vision_budget,
                              "ts": time.time()})
        key = {"done": "summary", "fail": "reason",
               "ask_user": "question"}[kind]
        return {"type": kind, key: text, "steps": self.step,
                "vision_steps": self.vision_steps,
                "vision_fraction": fraction,
                "vision_budget_exceeded": fraction > self.vision_budget,
                "narration": summarize_terminal(kind, text)}
