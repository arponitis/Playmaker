# PlayMaker 2.0 brain (M4)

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

Pairing (M4): the app generates a pairing token (Security section).
Start the brain with `--token <token-from-app>` (or env
`PLAYMAKER_BRAIN_TOKEN`) and only that phone can connect; wrong or
missing tokens get HTTP 401 at the handshake. Without a token the
brain warns loudly and accepts any LAN client (dev only). Still
`ws://` plaintext — trusted LAN only, see `../docs/THREAT_MODEL.md`.

Hardening (M4): screen text is injection-scanned and redacted before
any model sees it (flagged labels neutralized; execution of a flagged
target blocked unless the goal names it); traces are deep-redacted,
never contain screenshots, and are retention-capped
(`--trace-max-files 50 --trace-max-days 14` defaults;
`--purge-traces` applies caps and exits). `--max-session-minutes`
adds a brain-side session cap mirroring the phone grant.

Env equivalents: `PLAYMAKER_MODEL_URL`, `PLAYMAKER_MODEL`,
`PLAYMAKER_MODEL_KEY` (only for hosted OpenAI-compatible endpoints).

## Vision fallback (M3, Tier 2)

When the accessibility tree is too thin to plan from (empty, no
actionable elements, unlabeled actionable elements, <25% labels, or
canvas/WebView dominance — see `playmaker_brain/vision.py`), the brain
sends `screenshot_request`; the phone replies with a downscaled JPEG
(MediaProjection one-shot) or `screenshot_unavailable`. The vision
backend replies with one coordinate action, `tap_xy x y "label"`
(x/y normalized 0-1000). Unlabeled coordinate taps always hit the
phone confirm gate. Vision steps are counted in the trace and eval
report; exceeding 20% of a session's steps sets
`vision_budget_exceeded` (a one-step vision task flags honestly).

```bash
# Mock vision (default with --backend mock): deterministic Play-button
# grounding double; proves the path, not grounding quality.
python3 run_brain.py --backend mock

# Real GUI grounding model via any OpenAI-compatible vision endpoint:
python3 run_brain.py --backend openai \
    --model-url http://localhost:11434/v1 --model qwen3:4b \
    --vision-backend openai \
    --vision-url http://localhost:11434/v1 \
    --vision-model gui-owl-1.5-4b-instruct   # or mimo-vl-7b-rl-2508

python3 run_brain.py --backend mock --vision-backend none  # tree-only
```

Env: `PLAYMAKER_VISION_URL`, `PLAYMAKER_VISION_MODEL`,
`PLAYMAKER_VISION_KEY` (fall back to the model URL/key when unset).

Narration: every action/terminal message carries a redacted
`narration` line for phone TTS (`playmaker_brain/narration.py`) —
typed text, passwords, and OTP-style codes are never included.
Pause/resume: phone `pause` is traced; `resume` + fresh observation
discards the in-flight action and re-plans.

## Protocol

JSON over WebSocket (handshake carries `X-PlayMaker-Token` when
paired). Phone → brain: `goal` (goal + allowlist + first observation),
then `observation` (compact elements + last result) after each action;
M3 adds `screenshot` / `screenshot_unavailable` and `pause` / `resume`.
Brain → phone: `action` (DSL action + resolved target + needs_confirm
+ narration + vision accounting), `screenshot_request`, or terminal
`done` / `fail` / `ask_user`. One action per step.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

62 tests: DSL/compaction/verifier, thin-tree heuristic, vision action
parse/validation, narration redaction, pause/resume, a simulated
thin-canvas task completing via mock vision, a simulated phone
running "Open Clock and set a 7am alarm" through the real WebSocket
server with the mock backend, and M4 hardening (redaction, injection
guard incl. golden flow with injection riding along, confirm/allowlist
policy, trace retention, pairing-token auth over a real socket,
session expiry).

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
