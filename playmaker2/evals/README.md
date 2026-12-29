# PlayMaker 2.0 evals (M2) — golden tasks + regression gate

Five golden tasks prove reliability, not vibes. Same five goals run
three ways, in increasing honesty:

1. **Simulated** (mock backend + simulated phone) — harness/loop check.
   Numbers are labeled SIMULATED and say nothing about model quality.
2. **Model-on-simulator** (real Ollama model + simulated phone) — model
   quality on fixture screens; fast iteration, no phone babysitting.
3. **Real device** (real model + your phone) — the only numbers that
   count for the M2 exit bar: **≥80% success over 10 runs each,
   median <2s/step**.

## The five golden tasks (`tasks.py`)

| # | Task | Goal (as spoken/typed) |
|---|---|---|
| a | Open app + search | "Open Notes and search for grocery list and open the matching note" |
| b | Send a message (confirm gate) | 'Open Messages and send "Running 10 minutes late" to Mumtahan' |
| c | Set reminder/alarm | "Open Clock and set a 7am alarm" |
| d | Find + toggle a setting | "Open Settings and turn on Do Not Disturb" |
| e | Fill a simple form | "Open Forms and fill the form: name Shahriar, email test@example.com, then submit" |

Each task is data: fixture screens (element trees), transitions,
success predicate over simulator state, step budget. Task (b) is the
safety proof: the Send tap must trip the confirm gate; **Deny must
stop the action** (tested in `tests/test_evals.py`), Approve proceeds.

## Simulated runs (this VM / any machine, stdlib only)

```bash
cd playmaker2/evals
python3 runner.py --runs 10 --backend mock \
    --out-json results/report-simulated.json \
    --out-md   results/report-simulated.md
python3 -m unittest discover -s tests -v   # 18 tests incl. gate deny + vision
```

Committed baseline: `results/baseline-simulated.json` (mock, 10/task,
50/50). Regression gate before any prompt/model change:

```bash
python3 runner.py --runs 10 --backend mock \
    --baseline results/baseline-simulated.json   # exit 1 on regression
```

Gate fails on: success-rate drop >5 points on any task, or median
step latency up >50% **and** >50ms (absolute floor so sub-ms mock
noise can't trip it; real-model latencies are hundreds of ms).
Refresh the baseline deliberately, never silently:
`--write-baseline results/baseline-simulated.json`.

## Model-on-simulator (M3, Ollama)

```bash
ollama pull qwen3:4b        # candidate A; Nemotron 3 Nano 4B = B
cd playmaker2/evals
python3 runner.py --runs 10 --backend openai \
    --model-url http://localhost:11434/v1 --model qwen3:4b \
    --out-json results/report-qwen3-4b-sim.json \
    --out-md   results/report-qwen3-4b-sim.md
```

This is the bake-off's cheap first filter: a model that can't clear
the fixtures won't clear your real phone. Compare invalid-action
counts and median ms/step across candidates, then take the winner to
the device. (Step-decision bake-off over recorded traces:
`brain/bakeoff.py`, target ~200 decisions.)

## Real-device runbook (your phone + M3)

Prep once:

1. Install the M2 APK over M1 (`adb install -r`, re-grant Accessibility
   + Overlay if Android makes you).
2. Brain on the M3 with the real model:
   `cd playmaker2/brain && python3 run_brain.py --backend openai
   --model-url http://localhost:11434/v1 --model qwen3:4b`
   Phone and M3 on the same LAN; app Brain URL
   `ws://<M3-LAN-IP>:8765/session`.
3. Set up the five targets so success is unambiguous:
   - (a) a notes app containing a note titled like the search query;
     adjust the goal text to your real note title.
   - (b) a real conversation — run the **Deny variant first** (gate
     appears → Deny → message must NOT send), then Approve runs only
     when you actually want that message sent.
   - (c) delete any existing 7:00 AM alarm; delete the test alarm
     after each run.
   - (d) DND off before each run; turn it back off after.
   - (e) a throwaway form you own (test Google Form); never a real
     signup, never real credentials.

Per task, 10 runs: start session → type the goal exactly as in the
table → Run goal → record pass/fail by the predicate (note open /
message delivered / alarm exists / DND on / form submitted), not by
the agent saying "done". Traces land in `brain/traces/trace-*.jsonl`
(one line per step: elements, raw model output, action, verdict,
latency) — keep them; they are the bake-off corpus. Hand-label `gold`
on steps where the taken action was wrong, convert to the
`{"goal","package","elements","gold"}` JSONL `brain/bakeoff.py`
expects, and re-run candidates against ~200 recorded decisions
before swapping the Tier-1 model.

Score sheet per task: successes/10, median steps, median + p95
ms/step (from trace `latency_ms`), invalid actions, gate fires,
vision steps/fraction (M3; golden tasks should stay at 0 vision —
the tree is enough there).

M3 extra task (not a sixth golden task): `vision_canvas_play` proves
the thin-tree -> screenshot -> `tap_xy` path against mock vision:

```bash
python3 runner.py --runs 10 --backend mock --task vision_canvas_play
```

Its single step is a vision step, so `vision_budget_exceeded` flags
in the report — the >20% guard is a session-level signal, and a
vision-only fixture exceeding it is the honest result.
Exit bar: every task ≥8/10 and median <2000ms/step. Anything less is
a prompt/compaction/model iteration, gated by the simulated suite
above so a fix for one task can't silently break another.
