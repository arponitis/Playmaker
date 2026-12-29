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
            return self._emit(self._pending, package, elements, h,
                              verdict="retry", raw=self._pending.raw)
        self._note = note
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

    def _emit(self, action: Action, package: str, elements: list[dict],
              h: str, verdict: str, raw: str) -> dict:
        self.step += 1
        self._pending = action
        self._prev_hash = h
        if verdict != "retry":
            self.history.append(action.raw)
            self._pending_retried = False
        element = next((e for e in elements
                        if e["id"] == action.element_id), None)
        confirm = needs_confirm(action, element)
        record = StepRecord(
            step=self.step, package=package, screen_hash=h,
            element_count=len(elements), raw_model_output=raw,
            action=action.to_dict(), needs_confirm=confirm, verdict=verdict,
            latency_ms=getattr(self, "_last_latency", None),
            usage=getattr(self.backend, "last_usage", None))
        if self.trace:
            self.trace.write({"type": "step", **record.to_dict(),
                              "elements": elements})
        msg = {"type": "action", "step": self.step,
               "action": action.to_dict(), "needs_confirm": confirm}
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
        if self.trace:
            self.trace.write({"type": "session_end", "outcome": kind,
                              "text": text, "steps": self.step,
                              "ts": time.time()})
        key = {"done": "summary", "fail": "reason",
               "ask_user": "question"}[kind]
        return {"type": kind, key: text, "steps": self.step}
