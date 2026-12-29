# Phone Skydive — Android full-control agent
Chosen 2026-12-28 by Shahriar: Android full-control version (over iPhone copilot / WebDriverAgent).

## Thesis
Skydive-for-phone, but faster than screenshot-loop agents: accessibility-tree-first,
vision only as fallback. The differentiator is the eval/trace layer, not the demo.

## Architecture
- **Android app (Kotlin, Compose)**
  - AccessibilityService: UI tree (text, bounds, clickable, editable), gestures
    (tap/swipe/long-press via GestureDescription), ACTION_SET_TEXT, global actions
    (back/home/recents), window-change events.
  - MediaProjection: screenshot on demand (downscaled, JPEG), only when tree is
    thin (canvas/WebView/game) or for verification frames.
  - Overlay (SYSTEM_ALERT_WINDOW): floating bubble — status, current step,
    pause / take over / stop. Highlight ring drawn at target before tap (trust).
  - Foreground service: keeps session alive; session grant + master toggle.
  - Voice: on-device STT/TTS first; push-to-talk from bubble.
- **Agent brain (platform-agnostic, Python/FastAPI to start)**
  - Planner LLM: goal + compacted UI tree (+ screenshot if needed) + history
    -> one action JSON per step. Strict schema, validated.
  - Tree compaction: prune invisible/duplicate nodes, assign stable IDs [e1..eN],
    planner references IDs, executor resolves bounds. Never raw coordinates
    from the LLM unless vision fallback.
  - Verifier: after each action, diff tree; if no expected change, retry once,
    then re-plan. Step budget + loop detection (same screen 3x = stop & ask).
  - Safety policy: confirm-before for send/pay/delete/purchase/login;
    app allowlist; password fields never read/typed; full trace log.
- **Transport**: WebSocket phone <-> brain (local network first, then hosted).
  Brain can run on the M3 for dev; phone only needs the app + permissions.

## Action schema (v1)
open_app(package|name), tap(element_id), long_press(element_id),
type(element_id, text), swipe(direction), scroll(element_id?, direction),
back, home, wait(ms), ask_user(question), done(summary), fail(reason)

## Milestones (issues before code, per Shahriar's process)
### M0 — Skeleton that taps (prove the hands)
1. Android project, permission onboarding flow (Accessibility, overlay,
   MediaProjection consent), foreground service.
2. Dump UI tree to log/JSON; tap-by-text from a debug screen.
3. Overlay bubble with stop button.
   Exit: from bubble, "tap Settings icon" works on home screen.

### M1 — Agent loop v1 (prove the brain)
4. FastAPI brain: /session WebSocket, planner prompt + schema validation.
5. Tree compaction + element IDs; one-action-per-step loop with verifier.
6. Trace recorder: every step = tree, screenshot thumb, action, latency, tokens.
   Exit: "Open Clock and set a 7am alarm" completes unattended.

### M2 — Five golden tasks + evals (prove it's reliable)
7. Golden tasks: (a) open app + search, (b) send a message (confirm gate),
   (c) set reminder/alarm, (d) find + toggle a setting, (e) fill a simple form.
8. Eval runner: N runs/task, success rate, steps, latency/step, cost/task.
   Regression gate before prompt/model changes.
   Exit: >=80% success over 10 runs each, median <2s/step.

### M3 — Skydive feel (prove it's delightful)
9. Voice push-to-talk + spoken step narration (mutable).
10. Pre-tap highlight ring + cursor animation; interrupt anytime by touching
    bubble / shaking / volume key.
11. Vision fallback: screenshot grounding for tree-thin screens.
    Exit: talk to it hands-free, watch it work, grab control mid-task.

### M4 — Hardening / product decision
12. Safety review: confirm gates, allowlist, redaction (passwords, OTPs),
    on-device-only mode option.
13. Decide: portfolio piece, Play Store (Accessibility policy is strict —
    sideload may be the honest distribution), or wedge into Family Car OS /
    accessibility guidance.

## Open questions
- Test device: physical Android on hand (confirmed 2026-12-28); model/Android
  version TBD — determines minSdk and MediaProjection behavior.
- Brain model: hosted API (fast to start) vs local on M3 (16GB cap).
  Recommendation: hosted for planner, measure cost/task in M2, revisit.
- Name. Working title only.

## Risks
- Play Store Accessibility policy: general-purpose agents often rejected;
  plan sideload-first, Play as bonus.
- App UIs that hide the tree (Flutter/React Native partially, games, WebViews)
  -> vision fallback cost/latency.
- Prompt injection via on-screen text: treat screen content as data, never
  instructions; confirm gates on consequential actions.

## Name
**PlayMaker 2.0** (chosen 2026-12-28) — successor to arponitis/Playmaker
(2022 hand-gesture recognition / gesture media remote, public on GitHub).
Same thesis, new hands: 1.0 read your hand to control media; 2.0 reads the
screen and acts. Keep 1.0 history in repo; 2.0 lives alongside, not overwrite.

## Model plan (researched 2026-12-28) — no single model, tiered routing
Latency is won by routing + output discipline, not by picking one big model.
Most steps are text-only (accessibility tree); vision is the fallback.

- **Tier 0 — no model:** launch app, back/home, exact-match element cache,
  learned macros for repeated flows. Instant, free, deterministic.
- **Tier 1 — fast step model (tree -> one action), runs on the M3 over LAN:**
  bake-off between Nemotron 3 Nano 4B (tool-use tuned, Q4 ~2.8GB, reasoning
  OFF for steps) and Qwen3-4B-Instruct (Apache-2.0, MLX-fast on Apple Silicon).
  Output is a terse DSL (`tap e12`, `type e4 "hello"`), ~8 tokens — decode
  time becomes negligible; prefill is the bottleneck, so: compact tree
  <=1,200 tokens, prefix-cache system+goal, only the tree changes per step.
- **Tier 2 — GUI vision fallback (tree-thin screens only):**
  GUI-Owl-1.5-4B-Instruct (MIT, AndroidWorld 69.8; 2B=67.9, 8B-Think=71.6
  but slower) vs MiMo-VL-7B-RL-2508 (Apache-2.0, OSWorld-G 56.1 grounding,
  thinking controllable). Screenshot downscaled; invoked rarely.
- **Tier 3 — recovery planner (only when stuck/looping):** bigger open model
  via cheap hosted API (e.g. MiMo-V2-Flash: 309B/15B-active, cannot self-host
  on M3 16GB; Nemotron Bolt 24GB also exceeds M3). Optional in v1; the
  honest v1 answer to "stuck" is ask the user.

### Why not on-phone inference in v1
Measured Nemotron Nano 4B on Galaxy S26 CPU (LiteRT): ~53 tok/s prefill,
12.9 tok/s decode. A 1,200-token tree = ~22s prefill per step. Laggy by
construction. Phone stays thin (capture/act/overlay); brain on M3 LAN
(~5-20ms RTT). Revisit on-phone when GPU delegates / 1-2B GUI models prove
out in the bake-off, or tree compaction gets under ~300 tokens.

### Latency budget per step (target p50 < 1s, p95 < 2s)
tree capture+compaction ~50ms | LAN ~20ms | prefill (cached prefix,
~1k new tokens) ~300-600ms | decode ~8 tokens ~100ms | gesture+settle
~200-400ms. Vision steps budget 2-4s and must stay <20% of steps.

### Bake-off before committing (M1 gate)
Record 200 real step-decisions from golden tasks (tree + screenshot + gold
action). Score each candidate: action accuracy, invalid-action rate,
p50/p95 latency on the M3, memory. Pick Tier 1 and Tier 2 by numbers,
not benchmarks from papers. Re-run on every model/prompt change (M2 evals).

## Status
- **M0 ✅ done, verified on device 2026-12-28** (PR #1).
- **M1 built 2026-12-28**: stdlib Python brain (`playmaker2/brain/` —
  WS server, compaction ≤~1200 tokens, DSL parse/validate, verifier
  retry/re-plan/loop-stop, JSONL traces, OpenAI-compatible backend
  defaulting to Ollama + deterministic mock), phone goal UI + WS
  client + execute-by-element-ID + confirm gate + allowlist.
  Brain tests incl. simulated-phone Clock-alarm over real socket pass;
  on-device M1 exit run pending. Bake-off harness ready
  (`brain/bakeoff.py`); no model numbers yet — run on the M3.
- **M2 built 2026-12-28**: five golden tasks as data
  (`playmaker2/evals/tasks.py` — search, message+confirm gate, alarm,
  setting toggle, form), simulated phone with phone-side confirm-gate
  enforcement (deny stops the action, tested), eval runner CLI
  (N runs/task, success/steps/latency/invalid-actions, JSON+markdown,
  regression gate vs baseline). Simulated mock run: 50/50 (10/task),
  baseline committed — harness proof only, NOT model quality.
  Real-device exit (≥80% ×10 each, median <2s/step, Ollama on M3)
  pending his run; runbook in `playmaker2/evals/README.md`.
- **M3 built 2026-12-28**: Skydive feel — voice push-to-talk from the
  bubble (SpeechRecognizer; typed-goal fallback), spoken step narration
  (TTS, mutable/persisted, brain-generated + phone-mirror redaction so
  passwords/OTPs/typed text are never spoken), pre-tap highlight ring
  (~350ms, configurable, coordinate taps included), interrupt (bubble
  Pause/Resume + volume-down pause / volume-up resume; in-flight step
  cancelled, resume re-plans from a fresh observation), Tier-2 vision
  fallback (brain thin-tree heuristic -> screenshot_request ->
  MediaProjection one-shot -> OpenAI-compatible vision backend,
  GUI-Owl-1.5-4B default / MiMo-VL-7B configurable; `tap_xy` 0-1000;
  vision steps counted in trace + eval report, >20% budget flag).
  Brain tests 40, eval tests 18 (incl. simulated thin-canvas task
  completing via mock vision) pass; APK 0.4.0-m3. On-device M3 exit
  (hands-free goal, watch highlight, grab control, thin-tree app)
  pending his run; checklist in `playmaker2/README.md`.
- **M4 built 2026-12-28**: hardening — threat model
  (`playmaker2/docs/THREAT_MODEL.md`), prompt-injection guard
  (pattern scan, flagged labels neutralized in prompt, execution
  blocked with ask_user unless goal names target, then force-gated),
  confirm-gate audit (share/withdraw/authorize/install/erase added;
  malicious-brain fixture proves gate/allowlist/kill/expiry cannot be
  weakened by wire fields; confirm timeout fails closed), unified
  redaction (email/phone/SSN/card/OTP in prompt+trace, stricter for
  speech, phone mirror; fixed debug tree dump serializing password
  text), trace retention (50 files/14 days, purge command, gitignored),
  screenshots in-memory only by default, session grant auto-expiry
  (30 min default) + master kill switch, pairing-token brain auth
  (phone-generated, handshake header, tested over real socket),
  Tier-0 deterministic on-device commands (open/tap/back/home via
  voice/typed, full policy, no brain). Brain tests 62, eval tests 26
  pass; APK 0.5.0-m4. Product decision: portfolio + sideload, not
  Play Store (Accessibility policy). On-device M4 exit (pairing,
  expiry, kill switch, injection screen, Tier-0 offline) pending his
  run; checklist in `playmaker2/README.md`.
- **M5 built 2026-12-28**: showcase/release — top-level repo README
  rewritten (2.0 hero: thesis, mermaid architecture, Tier 0-3 model
  routing, latency budget as target, simulated evals labeled
  SIMULATED with device exit bars pending, safety summary,
  quickstart, milestone table, honest maturity label; 1.0 2022
  writeup preserved below), `playmaker2/docs/DEMO.md` (90-second
  script, recording checklist, GIF shot list),
  `playmaker2/docs/RELEASE.md` (signed APK process, versioning,
  GitHub release checklist, sideload instructions, Play Store
  policy risk, topics/description), `playmaker2/CHANGELOG.md`
  M0-M5. Tests brain 62 + evals 26 pass; APK 0.6.0-m5 (version bump
  only). Next is his: merge PRs #1-#6 in order, device checklists
  M1-M4, bake-off on M3, record demo, cut first release.
