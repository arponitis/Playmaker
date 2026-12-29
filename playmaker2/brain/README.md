# PlayMaker 2.0 brain (M2)

Stdlib-only Python 3.10+ — no pip installs. The brain owns planning:
tree compaction, action DSL validation, verifier (retry / re-plan /
loop detection), step budget, JSONL traces. The phone owns hands/eyes
and re-enforces safety (confirm gate, allowlist, passwords).

## Run

```bash
cd playmaker2/brain

# Mock backend — deterministic, no model. Proves loop + phone executor.
python3 run_brain.py --backend mock

# Real open model via Ollama (on the M3):
ollama pull qwen3:4b    # candidate A; Nemotron 3 Nano 4B is candidate B
python3 run_brain.py --backend openai \
    --model-url http://localhost:11434/v1 --model qwen3:4b
```

Then in the app: Brain URL = `ws://<brain-machine-LAN-IP>:8765/session`,
start session, Run goal. Traces land in `brain/traces/trace-<id>.jsonl`
(one JSON line per step: elements, raw model output, action, verdict,
latency, token usage when the endpoint reports it).

Env equivalents: `PLAYMAKER_MODEL_URL`, `PLAYMAKER_MODEL`,
`PLAYMAKER_MODEL_KEY` (only for hosted OpenAI-compatible endpoints).

## Protocol

JSON over WebSocket. Phone → brain: `goal` (goal + first observation),
then `observation` (compact elements + last result) after each action.
Brain → phone: `action` (DSL action + resolved target + needs_confirm),
or terminal `done` / `fail` / `ask_user`. One action per step.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Includes a simulated phone running "Open Clock and set a 7am alarm"
through the real WebSocket server with the mock backend.

## Bake-off (M1 gate, run on the M3)

Record decisions as JSONL — `{"goal", "package", "elements", "gold"}` —
from trace files (hand-label `gold` where the taken action was wrong),
target ~200 from golden tasks, then:

```bash
python3 bakeoff.py decisions.jsonl \
    --model qwen3:4b --model <nemotron-3-nano-4b-tag> \
    --model-url http://localhost:11434/v1 --out bakeoff-results.json
```

Reports accuracy, invalid-action rate, p50/p95 latency per model.
Pick Tier 1 by these numbers, not paper benchmarks.

## Evals (M2)

Golden tasks, simulated phone, eval runner + regression gate live in
`../evals/` — see `../evals/README.md`. Mock backend now scripts all
five golden flows (search, message, alarm, setting, form) for the
simulated suite; simulated numbers never stand in for model quality.
