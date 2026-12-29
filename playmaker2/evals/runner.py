"""Eval runner: N runs per golden task against the real brain loop.

    python3 runner.py --runs 10 --backend mock \
        --out-json results/report-simulated.json \
        --out-md results/report-simulated.md \
        --baseline results/baseline-simulated.json

Backends: mock (deterministic, SIMULATED — harness check only) or
openai (any OpenAI-compatible endpoint, e.g. Ollama on the M3 — that is
where real model numbers come from; the simulated phone still stands
in for the device, so label those runs model-on-simulator).

Regression gate: with --baseline, exit 1 if any task's success rate
drops more than --max-success-drop (default 0.05) or median step
latency regresses more than --max-latency-regression-pct (default 50%)
AND more than 50ms absolute (mock latencies are sub-ms noise; the
absolute floor keeps the gate meaningful for real models).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "brain"))

from playmaker_brain.agent import AgentSession, TraceRecorder  # noqa: E402
from playmaker_brain.backends import MockBackend, OpenAICompatBackend  # noqa: E402
from playmaker_brain.dsl import DslError, parse_action, validate_against  # noqa: E402

from playmaker_brain.vision import (  # noqa: E402
    MockVisionBackend, OpenAICompatVisionBackend)

from simphone import SimulatedPhone  # noqa: E402
from tasks import EXTRA_TASKS, GOLDEN_TASKS  # noqa: E402


class CountingBackend:
    """Wraps a backend; counts outputs that fail parse/validate.

    The agent loop repairs invalid output once — those repairs are
    exactly the invalid-action signal the bake-off cares about, so count
    them here where every raw reply is visible.
    """

    def __init__(self, inner):
        self.inner = inner
        self.invalid = 0
        self.calls = 0

    @property
    def last_usage(self):
        return getattr(self.inner, "last_usage", None)

    def decide_vision(self, ctx) -> str:
        raw = self.inner.decide_vision(ctx)
        self.calls += 1
        try:
            validate_against(parse_action(raw), ctx.elements)
        except DslError:
            self.invalid += 1
        return raw

    def decide(self, ctx) -> str:
        raw = self.inner.decide(ctx)
        self.calls += 1
        try:
            validate_against(parse_action(raw), ctx.elements)
        except DslError:
            self.invalid += 1
        return raw


def run_once(task, backend, confirm_policy=None, vision_backend=None) -> dict:
    """One task run through the real AgentSession loop, in-process."""
    counting = CountingBackend(backend)
    phone = SimulatedPhone(task, confirm_policy=confirm_policy)
    trace = TraceRecorder(None, f"eval-{task.id}")
    vision_counting = (CountingBackend(vision_backend)
                       if vision_backend is not None else None)
    session = AgentSession(backend=counting, vision_backend=vision_counting,
                           max_steps=task.max_steps, trace=trace)
    t0 = time.monotonic()
    msg = session.start(task.goal, phone.observation())
    screenshot_requests = 0
    while msg["type"] in ("action", "screenshot_request"):
        if msg["type"] == "screenshot_request":
            screenshot_requests += 1
            shot = phone.screenshot()
            msg = session.observe_screenshot(
                shot["image_b64"], shot["image_mime"],
                phone.observation(), "screenshot captured (simulated)")
            continue
        obs, result = phone.execute(msg)
        msg = session.observe(obs, result)
    wall_ms = (time.monotonic() - t0) * 1000
    latencies = [r["latency_ms"] for r in trace.records
                 if r.get("type") == "step" and r.get("latency_ms")]
    return {
        "task": task.id,
        "terminal": msg["type"],
        "summary": msg.get("summary") or msg.get("reason")
                   or msg.get("question") or "",
        "predicate": task.success(phone.state),
        "success": bool(task.success(phone.state)
                        and msg["type"] == "done"),
        "steps": session.step,
        "invalid_actions": counting.invalid
                           + (vision_counting.invalid
                              if vision_counting else 0),
        "model_calls": counting.calls
                       + (vision_counting.calls if vision_counting else 0),
        "vision_steps": session.vision_steps,
        "vision_fraction": round(session.vision_steps / session.step, 3)
                           if session.step else 0.0,
        "vision_budget_exceeded": bool(
            msg.get("vision_budget_exceeded")),
        "screenshot_requests": screenshot_requests,
        "gate_events": phone.gate_events,
        "executed": phone.executed,
        "latency_ms_per_step": [round(x, 3) for x in latencies],
        "wall_ms": round(wall_ms, 2),
    }


def summarize(task, runs: list[dict]) -> dict:
    lat = [x for r in runs for x in r["latency_ms_per_step"]]
    return {
        "task": task.id,
        "title": task.title,
        "goal": task.goal,
        "runs": len(runs),
        "successes": sum(r["success"] for r in runs),
        "success_rate": round(
            sum(r["success"] for r in runs) / len(runs), 3) if runs else 0,
        "median_steps": statistics.median([r["steps"] for r in runs])
                        if runs else None,
        "median_latency_ms": round(statistics.median(lat), 3) if lat
                             else None,
        "p95_latency_ms": round(
            sorted(lat)[max(0, int(len(lat) * 0.95) - 1)], 3) if lat
            else None,
        "invalid_actions": sum(r["invalid_actions"] for r in runs),
        "gate_fires": sum(len(r["gate_events"]) for r in runs),
        "vision_steps": sum(r.get("vision_steps", 0) for r in runs),
        "vision_fraction": round(
            sum(r.get("vision_steps", 0) for r in runs)
            / max(1, sum(r["steps"] for r in runs)), 3),
        "vision_budget_exceeded_runs": sum(
            1 for r in runs if r.get("vision_budget_exceeded")),
    }


def regression_gate(report: dict, baseline: dict,
                    max_success_drop: float = 0.05,
                    max_latency_regression_pct: float = 50.0,
                    min_latency_delta_ms: float = 50.0) -> list[str]:
    """Return list of regression failures (empty = pass)."""
    failures = []
    base = {t["task"]: t for t in baseline.get("tasks", [])}
    for t in report.get("tasks", []):
        b = base.get(t["task"])
        if b is None:
            failures.append(f"{t['task']}: missing from baseline")
            continue
        drop = b["success_rate"] - t["success_rate"]
        if drop > max_success_drop:
            failures.append(
                f"{t['task']}: success rate {b['success_rate']:.0%} -> "
                f"{t['success_rate']:.0%} (drop {drop:.0%} > "
                f"{max_success_drop:.0%})")
        bl, tl = b.get("median_latency_ms"), t.get("median_latency_ms")
        if bl and tl and tl - bl > min_latency_delta_ms and \
                (tl - bl) / bl * 100 > max_latency_regression_pct:
            failures.append(
                f"{t['task']}: median latency {bl}ms -> {tl}ms "
                f"(+{(tl - bl) / bl * 100:.0f}% > "
                f"{max_latency_regression_pct:.0f}%)")
    return failures


def render_markdown(report: dict) -> str:
    lines = [
        "# PlayMaker 2.0 golden-task eval report",
        "",
        f"**{report['label']}** · backend `{report['backend']}` · "
        f"{report['runs_per_task']} runs/task · {report['generated_at']}",
        "",
        "| Task | Success | Median steps | Median ms/step | "
        "p95 ms/step | Invalid actions | Gate fires | Vision steps |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for t in report["tasks"]:
        lines.append(
            f"| {t['title']} (`{t['task']}`) | "
            f"{t['successes']}/{t['runs']} ({t['success_rate']:.0%}) | "
            f"{t['median_steps']} | {t['median_latency_ms']} | "
            f"{t['p95_latency_ms']} | {t['invalid_actions']} | "
            f"{t['gate_fires']} | {t.get('vision_steps', 0)} "
            f"({t.get('vision_fraction', 0):.0%}) |")
    lines += [
        "",
        f"Overall success: **{report['overall_success_rate']:.0%}** "
        f"({report['total_successes']}/{report['total_runs']}).",
        "",
        "Exit bar (PLAN.md M2): >=80% success over 10 runs each, "
        "median <2s/step. Mock-backend numbers prove the harness and "
        "loop, NOT model quality — real numbers come from the Ollama "
        "backend on the M3 and the device runbook in evals/README.md.",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--backend", choices=("mock", "openai"), default="mock")
    p.add_argument("--model-url", default=None)
    p.add_argument("--model", default=None)
    p.add_argument("--task", action="append",
                   help="task id (repeatable); default all five golden "
                        "(extra M3 vision task: vision_canvas_play)")
    p.add_argument("--vision-backend", choices=("mock", "openai", "none"),
                   default=None,
                   help="Tier-2 vision fallback (default: mock with "
                        "--backend mock, openai with --backend openai)")
    p.add_argument("--out-json", default=None)
    p.add_argument("--out-md", default=None)
    p.add_argument("--baseline", default=None,
                   help="baseline report JSON for the regression gate")
    p.add_argument("--write-baseline", default=None,
                   help="write this run as the new baseline JSON")
    p.add_argument("--max-success-drop", type=float, default=0.05)
    p.add_argument("--max-latency-regression-pct", type=float, default=50.0)
    args = p.parse_args(argv)

    tasks = [t for t in GOLDEN_TASKS + EXTRA_TASKS
             if (t.id in args.task if args.task
                 else t in GOLDEN_TASKS)]
    if not tasks:
        print("no matching tasks", file=sys.stderr)
        return 2

    def make_backend():
        if args.backend == "mock":
            return MockBackend()
        return OpenAICompatBackend(base_url=args.model_url,
                                   model=args.model)

    vision_kind = args.vision_backend or (
        "mock" if args.backend == "mock" else "openai")

    def make_vision():
        if vision_kind == "mock":
            return MockVisionBackend()
        if vision_kind == "openai":
            return OpenAICompatVisionBackend()
        return None

    summaries, all_runs = [], {}
    for task in tasks:
        runs = [run_once(task, make_backend(), vision_backend=make_vision())
                for _ in range(args.runs)]
        all_runs[task.id] = runs
        summaries.append(summarize(task, runs))

    total = sum(s["runs"] for s in summaries)
    wins = sum(s["successes"] for s in summaries)
    report = {
        "label": "SIMULATED (mock backend, simulated phone)"
                 if args.backend == "mock" else
                 "MODEL-ON-SIMULATOR (real model, simulated phone)",
        "backend": args.backend,
        "vision_backend": vision_kind,
        "model": args.model if args.backend == "openai" else "mock",
        "runs_per_task": args.runs,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "tasks": summaries,
        "total_runs": total,
        "total_successes": wins,
        "overall_success_rate": round(wins / total, 3) if total else 0,
        "runs_detail": all_runs,
    }
    print(render_markdown(report))
    for path, content in ((args.out_json, json.dumps(report, indent=2)),
                          (args.out_md, render_markdown(report)),
                          (args.write_baseline,
                           json.dumps(report, indent=2))):
        if path:
            os.makedirs(os.path.dirname(os.path.abspath(path)),
                        exist_ok=True)
            with open(path, "w") as f:
                f.write(content + "\n")
            print(f"wrote {path}")

    if args.baseline:
        with open(args.baseline) as f:
            baseline = json.load(f)
        failures = regression_gate(
            report, baseline,
            max_success_drop=args.max_success_drop,
            max_latency_regression_pct=args.max_latency_regression_pct)
        if failures:
            print("REGRESSION GATE FAILED:")
            for f_ in failures:
                print(f"  - {f_}")
            return 1
        print("Regression gate: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
