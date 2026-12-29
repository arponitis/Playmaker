# PlayMaker

**2022: taught a webcam to read my hand. 2026: teaching a phone to read its own screen.**

PlayMaker 2.0 is an Android full-control phone agent: you say a goal
("Open Clock and set a 7am alarm"), and it reads the screen through
Android's accessibility tree, plans one action at a time with an
open-source model running on your own machine, highlights each tap
target before it fires, narrates what it's doing, and stops the
instant you grab control. Vision is a fallback for screens with no
usable tree — not the main loop.

The bet: screenshot-loop agents are slow and brittle. The accessibility
tree is structured, labeled, and cheap. Most steps are text-only, so a
small open model on a laptop over LAN can drive the phone at
interactive latency — and every step is traced and eval'd, because the
differentiator is the eval layer, not the demo.

> **Maturity, honestly:** M0 is verified on a physical device
> (2026-12-28). M1–M4 are built and verified in simulation (88 tests,
> simulated phone, mock backends) with on-device checklists pending.
> Real-model quality and latency numbers do not exist yet — the
> bake-off harness is ready and waiting for device runs. Distribution
> is sideload-first: Play Store Accessibility policy is strict for
> general-purpose agents, so the honest path is a signed APK from
> GitHub Releases, not the store.

## What it does

- **Voice or typed goals** — push-to-talk from a floating bubble, or
  type in the app.
- **Tree-first planning** — the phone sends a compacted accessibility
  tree (stable element IDs `e1..eN`, ≤~1,200 tokens); the model replies
  with one terse action (`tap e12`, `type e4 "hello"`). No raw
  coordinates from the planner.
- **Watch it work** — an orange highlight ring marks each tap target
  ~350 ms before it fires; spoken narration (mutable) says each step.
  Typed text, passwords, and OTP codes are never spoken.
- **Grab control anytime** — Pause on the bubble or Volume Down stops
  the agent immediately (a highlighted tap does not fire); Resume
  re-plans from wherever you left the screen. STOP ends everything.
- **Vision fallback** — when the tree is too thin (canvas, WebView,
  game), the brain requests a one-shot screenshot and a GUI grounding
  model returns a coordinate tap. Vision steps are counted; exceeding
  20% of a session is flagged in the trace.
- **Safety gates** — send / pay / delete / purchase / login / share /
  withdraw and friends require your Approve on an overlay, enforced
  phone-side so a rogue brain cannot weaken it. App allowlist,
  session-grant auto-expiry, master kill switch, pairing-token auth
  for the brain connection.
- **Tier-0 offline commands** — "open Clock", "tap Alarm", "go back",
  "go home" run deterministically on-device with no brain at all,
  under the same policy.
- **Traces + evals** — every step is a redacted JSONL trace line;
  five golden tasks run through an eval runner with a regression gate.

## Architecture

```mermaid
flowchart LR
    subgraph Phone["Android phone (Kotlin, dependency-free)"]
        A11Y["AccessibilityService<br/>UI tree + gestures"]
        BUBBLE["Overlay bubble<br/>voice · highlight ring · pause/STOP"]
        POLICY["Phone policy<br/>confirm gate · allowlist · kill switch<br/>session expiry · password refusal"]
        TIER0["Tier 0<br/>deterministic commands"]
        SHOT["MediaProjection<br/>one-shot screenshot"]
    end
    subgraph Brain["Brain (stdlib Python, your machine)"]
        COMPACT["Tree compaction<br/>e1..eN, ≤~1,200 tokens<br/>redaction + injection scan"]
        ROUTER{"Tiered routing"}
        DSL["Action DSL<br/>strict validation"]
        VERIFY["Verifier<br/>tree diff · retry · re-plan<br/>loop detection · step budget"]
        TRACE["JSONL traces<br/>redacted, retention-capped"]
    end
    A11Y -->|"compact elements"| COMPACT
    COMPACT --> ROUTER
    ROUTER -->|"Tier 1: tree → action"| DSL
    ROUTER -->|"tree too thin"| SHOT
    SHOT -->|"Tier 2: screenshot → tap_xy"| DSL
    DSL --> VERIFY
    VERIFY -->|"one action / step"| POLICY
    POLICY -->|"approved"| A11Y
    POLICY -->|"consequential"| BUBBLE
    BUBBLE -->|"approve / deny / pause"| POLICY
    VERIFY --> TRACE
    TIER0 --> POLICY
```

Transport is WebSocket over your LAN (`ws://`, pairing-token
authenticated; no TLS yet — trusted LAN only, see
[`playmaker2/docs/THREAT_MODEL.md`](playmaker2/docs/THREAT_MODEL.md)).

## Model routing — no single model

Latency is won by routing and output discipline, not by picking one
big model. All models are open-source/free; nothing leaves your LAN
unless you point a tier at a hosted endpoint yourself.

| Tier | Job | Candidates | Status |
|---|---|---|---|
| 0 | Deterministic commands (open/tap/back/home) | none — on-device rules | ✅ built (M4) |
| 1 | Fast step model: tree → one action, on a laptop over LAN | Nemotron 3 Nano 4B vs Qwen3-4B-Instruct (Ollama) | ⏳ bake-off pending device runs |
| 2 | GUI vision fallback, tree-thin screens only | GUI-Owl-1.5-4B-Instruct vs MiMo-VL-7B-RL-2508 | ⏳ wired, grounding unmeasured |
| 3 | Recovery planner when stuck/looping | bigger open model via hosted API | 💤 optional; v1 answer is ask the user |

Why not on-phone inference in v1: a 4B model on phone CPU prefills a
1,200-token tree in ~22 s/step. Laggy by construction. The phone stays
thin; the brain lives on the laptop.

**Latency budget per step (target, not yet measured on device):**
p50 < 1 s, p95 < 2 s — tree capture+compaction ~50 ms, LAN ~20 ms,
prefill (cached prefix, ~1k new tokens) ~300–600 ms, decode ~8 tokens
~100 ms, gesture+settle ~200–400 ms. Vision steps budget 2–4 s and
must stay under 20% of steps.

## Evals

Five golden tasks as data — open app + search, send a message
(confirm gate), set an alarm, toggle a setting, fill a form — run
through the real agent loop against a simulated phone, with a
regression gate against a committed baseline.

**SIMULATED results** (mock backend, simulated phone, 10 runs/task —
these prove the harness and loop, **not** model quality):

| Task | Success | Median steps | Invalid actions | Gate fires |
|---|---|---|---|---|
| Open app + search | 10/10 | 3 | 0 | 0 |
| Send a message (confirm gate) | 10/10 | 4 | 0 | 10 |
| Set reminder/alarm | 10/10 | 6 | 0 | 0 |
| Find + toggle a setting | 10/10 | 3 | 0 | 0 |
| Fill a simple form | 10/10 | 4 | 0 | 0 |

Deny is proven to block the send. Full report:
[`playmaker2/evals/results/report-simulated.md`](playmaker2/evals/results/report-simulated.md).

**Real-device exit bar (pending):** ≥80% success over 10 runs per
task with a real Ollama model, median <2 s/step. Runbook:
[`playmaker2/evals/README.md`](playmaker2/evals/README.md). The Tier-1
bake-off (200 recorded step-decisions → accuracy / invalid-rate /
p50/p95 latency per model) picks the model by numbers, not paper
benchmarks: [`playmaker2/brain/README.md`](playmaker2/brain/README.md).

## Safety

Screen content is data, never instructions. Highlights:

- Confirm gates enforced **phone-side**; brain messages cannot turn
  them off, widen the allowlist, or extend the session (tested with a
  malicious-brain fixture). Confirm timeout/pause fails closed.
- Prompt-injection guard: instruction-like screen text is neutralized
  in the prompt; executing a flagged target is blocked unless your
  goal names it, and then it's force-gated. Pattern matching, not
  proof — residual risks are documented, not hidden.
- Password/OTP/card fields are never read or typed. Redaction
  (email/phone/SSN/card/OTP) applies to prompt, trace, and narration.
  Screenshots are in-memory only by default; traces are
  retention-capped and purgeable.
- Pairing token for the brain connection, session auto-expiry
  (30 min default), master kill switch.

Threat model: [`playmaker2/docs/THREAT_MODEL.md`](playmaker2/docs/THREAT_MODEL.md) ·
Safety checklist: [`playmaker2/docs/SAFETY_REVIEW.md`](playmaker2/docs/SAFETY_REVIEW.md) ·
On-device limits: [`playmaker2/docs/ON_DEVICE_ONLY.md`](playmaker2/docs/ON_DEVICE_ONLY.md)

Known gaps, stated plainly: no TLS yet, gate is label-based (an "OK"
button on a payment sheet won't trip it), injection guard is patterns
not a classifier, speech recognition may use the device's network
speech service.

## Quickstart

**Mock brain in 5 minutes** (no model, proves the loop end-to-end):

```bash
cd playmaker2/brain
python3 run_brain.py --backend mock        # stdlib only, no pip installs
```

Install the APK (build: `cd playmaker2 && ./gradlew assembleDebug`,
or grab a release APK), grant Accessibility + Overlay, Start session,
set Brain URL to `ws://<brain-machine-LAN-IP>:8765/session`, Run goal
*"Open Clock and set a 7am alarm"*. Full permission walkthrough and
per-milestone exit tests: [`playmaker2/README.md`](playmaker2/README.md).

**Real open model** (Ollama on your machine):

```bash
ollama pull qwen3:4b
python3 run_brain.py --backend openai \
    --model-url http://localhost:11434/v1 --model qwen3:4b \
    --token <pairing-token-from-app>
```

Vision fallback, bake-off, and eval commands:
[`playmaker2/brain/README.md`](playmaker2/brain/README.md).

## Milestones

| # | Milestone | Status |
|---|---|---|
| M0 | Skeleton that taps — tree dump, tap-by-text, bubble, screenshot | ✅ device-verified 2026-12-28 |
| M1 | Agent loop — brain, compaction, DSL, verifier, traces, mock + Ollama backends | 🧪 simulation-verified; device exit pending |
| M2 | Five golden tasks + eval runner + regression gate | 🧪 simulated 50/50; device exit pending |
| M3 | Skydive feel — voice, narration, highlight ring, interrupt, vision fallback | 🧪 simulation-verified; device exit pending |
| M4 | Hardening — threat model, injection guard, pairing, kill switch, Tier-0 | 🧪 simulation-verified; device exit pending |
| M5 | Showcase/release — this README, demo + release docs, changelog | 📦 this release |

Roadmap and design notes: [`playmaker2/PLAN.md`](playmaker2/PLAN.md) ·
Changelog: [`playmaker2/CHANGELOG.md`](playmaker2/CHANGELOG.md) ·
Demo script: [`playmaker2/docs/DEMO.md`](playmaker2/docs/DEMO.md) ·
Release process: [`playmaker2/docs/RELEASE.md`](playmaker2/docs/RELEASE.md)

88 tests (62 brain + 26 evals), zero runtime dependencies on either
side: Kotlin framework Views on the phone, stdlib Python in the brain.

---

## PlayMaker 1.0 (2022)

The original: a gesture-based music control system, controlled by hand
gesture in front of a webcam. Same thesis, new hands — 1.0 read your
hand to control media; 2.0 reads the screen and acts. The 2022 code
stays in this repo untouched (`main.py`, `test.py`, `yolov5/`).

### Abstract

Gesture control, itself being a state-of-the-art technology, has
immense uses and provides a more intuitive, natural and flexible
experience when it comes to controlling and interacting with
technologies using hand gestures. High processing power to compute
multi-layered deep neural networks and high resolution cameras are
the main obstacles for these projects to be marketed. With a view to
solving this problem, this project has been introduced, which uses
YOLOv5 (a single regression based neural network) to detect hand
gestures from live feed. Prediction and confidence in the results
shows, without even no additional GPUs and built-in webcam, the model
proposed in this project shows remarkable outcomes. Further
development awaits great result and has a prosperous future in the
tech market.

### Background and objectives

There are a number of implementations of gesture control based
technology, including the most remarkable one that was deployed in
the market by Microsoft, named Project Gesture. But unfortunately,
the innovation was a flop, as it required high computing power and
processing unit, along with high resolution depth cameras. That's
where project Playmaker comes in, creating a difference, with an
immensely lightweight model, that even being initially trained with a
'tiny-yolo' weight level, provided near accurate outcomes. This
project has been designed with a very simple concept in mind, to
detect the hand gestures from a live web-feed and to use them to
control a built-in audio player.

### How it worked

1. **Collecting images and creating dataset** — OpenCV
   (`cv2.VideoCapture`) captured frames from the live feed to create
   the dataset; images were uniquely named and labeled with LabelImg.
2. **Training custom dataset using YOLOv5** — trained on the custom
   dataset at 320x320 resolution, 200 epochs.
3. **Implementing the custom dataset and testing** — the custom model
   loaded by PyTorch and applied to live-feed frames; detected states
   (play / pause / stop among 18 classes) drove a built-in Python
   audio player (`audioplayer`).

### Instructions to run the 1.0 code

1. Run `main.py` to get images for training.
2. Label images using LabelImg (tzutalin/labelImg).
3. Change `dataset.yml` in the `yolov5` directory to point at your
   dataset (128 train / 128 val images; 18 classes: dog, person, cat,
   tv, car, meatballs, marinara sauce, tomato soup, chicken noodle
   soup, french onion soup, chicken breast, ribs, pulled pork,
   hamburger, cavity, pause, play, stop).
4. In the LabelImg directory, run:
   `pyrcc5 -o libs/resources.py resources.qrc`
5. In the `yolov5` directory, train:
   `python train.py --img 320 --batch 16 --epochs 500 --data dataset.yml --weights yolov5s.pt --workers 2`
6. Run `test.py` to run the custom model on a live feed and test.
