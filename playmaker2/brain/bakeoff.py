#!/usr/bin/env python3
"""Model bake-off harness (M1 gate): recorded decisions -> scores.

Input: JSONL of recorded step-decisions, one per line:
  {"goal": "...", "package": "...", "elements": [compact...],
   "gold": "tap e3"}
(Produce these from trace files: every trace step already stores goal
context via session header + elements + the action taken; hand-label
`gold` where the taken action was wrong. See brain/README.md.)

For each candidate model it reports: action accuracy (exact DSL match
after normalization), invalid-action rate (unparseable / bad element id),
and p50/p95 decide latency. Run on the M3 against Ollama:

  python3 bakeoff.py decisions.jsonl \
      --model qwen3:4b --model nemotron-3-nano:4b \
      --model-url http://localhost:11434/v1

No numbers are baked in; this only measures what you point it at.
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from playmaker_brain.backends import BackendError, OpenAICompatBackend, \
    StepContext
from playmaker_brain.dsl import DslError, parse_action, validate_against


def _normalize(line: str) -> str:
    try:
        a = parse_action(line)
    except DslError:
        return line.strip().lower()
    parts = [a.kind]
    if a.element_id:
        parts.append(a.element_id)
    if a.text:
        parts.append(json.dumps(a.text))
    if a.app:
        parts.append(a.app.lower())
    if a.direction:
        parts.append(a.direction)
    return " ".join(parts)


def score_model(backend, decisions: list[dict]) -> dict:
    correct = invalid = errors = 0
    latencies = []
    for d in decisions:
        ctx = StepContext(goal=d["goal"], package=d.get("package", ""),
                          elements=d["elements"],
                          history=d.get("history", []))
        t0 = time.monotonic()
        try:
            raw = backend.decide(ctx)
        except BackendError as e:
            errors += 1
            print(f"  backend error: {e}")
            continue
        latencies.append((time.monotonic() - t0) * 1000)
        try:
            action = parse_action(raw)
            validate_against(action, d["elements"])
        except DslError:
            invalid += 1
            continue
        if _normalize(raw) == _normalize(d["gold"]):
            correct += 1
    n = len(decisions)
    lat = sorted(latencies)
    def pct(p):
        return round(lat[min(len(lat) - 1, int(p * len(lat)))], 1) if lat else None
    return {"n": n, "accuracy": round(correct / n, 3) if n else 0,
            "invalid_rate": round(invalid / n, 3) if n else 0,
            "errors": errors,
            "p50_ms": pct(0.50), "p95_ms": pct(0.95),
            "mean_ms": round(statistics.mean(lat), 1) if lat else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("decisions", help="JSONL of recorded step-decisions")
    ap.add_argument("--model", action="append", required=True,
                    help="candidate model name (repeatable)")
    ap.add_argument("--model-url", default="http://localhost:11434/v1")
    ap.add_argument("--out", default=None, help="write JSON results here")
    args = ap.parse_args()

    decisions = [json.loads(line) for line in
                 Path(args.decisions).read_text().splitlines() if line.strip()]
    print(f"{len(decisions)} recorded decisions")
    results = {}
    for model in args.model:
        print(f"\n== {model} @ {args.model_url}")
        backend = OpenAICompatBackend(args.model_url, model)
        results[model] = score_model(backend, decisions)
        print("  " + json.dumps(results[model]))
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2))
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
