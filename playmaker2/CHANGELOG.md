# PlayMaker 2.0 Changelog

All dates 2026-12-28 unless noted. "Simulation-verified" = tests +
simulated phone/mock backends in the build VM; device checklists for
M1–M4 are in `README.md` and pending Shahriar's runs. No real-model
numbers exist yet — simulated numbers never stand in for them.

## 0.6.0-m5 — Showcase / release
- Top-level repo README rewritten: 2.0 hero (thesis, architecture
  diagram, model routing, latency budget, simulated evals labeled,
  safety summary, quickstart, milestone table, honest maturity
  label), 1.0 (2022) writeup preserved below.
- `docs/DEMO.md`: 90-second demo script + recording checklist +
  README GIF shot list.
- `docs/RELEASE.md`: signed-APK process, versioning, GitHub release
  checklist + notes template, sideload instructions, Play Store
  policy risk, repo topics/description.
- This changelog. Version bump only in code.

## 0.5.0-m4 — Hardening
- Threat model (`docs/THREAT_MODEL.md`), safety review checklist,
  on-device-only limits doc.
- Prompt-injection guard: pattern scan, flagged labels neutralized
  in prompt, execution blocked (ask_user) unless the goal names the
  target, then force-gated.
- Phone-authoritative policy: confirm gate extended
  (share/withdraw/authorize/install/erase/…), allowlist, master kill
  switch, session-grant auto-expiry (30 min default) — malicious-
  brain fixture proves wire fields cannot weaken any of it; confirm
  timeout fails closed.
- Pairing-token brain auth (phone-generated, handshake header,
  constant-time compare, tested over a real socket).
- Unified redaction (email/phone/SSN/card/OTP) across prompt, trace,
  narration, with phone mirror; fixed debug tree dump serializing
  password text. Screenshots in-memory only by default; trace
  retention caps (50 files / 14 days) + purge command.
- Tier-0 deterministic on-device commands (open/tap/back/home via
  voice/typed, full policy, no brain).
- Brain tests 62, eval tests 26. Product decision: portfolio +
  sideload, not Play Store.

## 0.4.0-m3 — Skydive feel
- Voice push-to-talk from the bubble (SpeechRecognizer, typed-goal
  fallback); spoken step narration (TTS, mutable/persisted, secrets
  never spoken).
- Pre-tap highlight ring (~350 ms, configurable, coordinate taps
  included); pause during the ring cancels the tap.
- Interrupt: bubble Pause/Resume + Volume Down pause / Volume Up
  resume; in-flight step discarded, resume re-plans fresh.
- Tier-2 vision fallback: brain thin-tree heuristic → screenshot
  request → MediaProjection one-shot → OpenAI-compatible vision
  backend (GUI-Owl-1.5-4B default, MiMo-VL-7B configurable),
  `tap_xy` 0–1000; vision steps counted, >20% budget flagged.
- Brain tests 40, eval tests 18 (incl. simulated thin-canvas task
  via mock vision).

## 0.3.0-m2 — Golden tasks + evals
- Five golden tasks as data (`evals/tasks.py`): open app + search,
  send message with confirm gate, set alarm, toggle setting, fill
  form — fixtures, transitions, success predicates, step budgets.
- Simulated phone with phone-side confirm-gate enforcement; Deny
  proven to stop the send.
- Eval runner CLI: N runs/task, success/steps/latency/invalid-action
  metrics, JSON + markdown reports, regression gate vs committed
  baseline.
- Simulated mock run: 50/50 (10/task), 0 invalid, gate fired 10/10 —
  harness proof only. Device runbook in `evals/README.md`.
- Brain tests 17, eval tests 14.

## 0.2.0-m1 — Agent loop v1
- Stdlib-only Python brain: WebSocket server, tree compaction
  (stable `e1..eN` IDs, ≤~1,200 tokens, password placeholder),
  action DSL with strict validation (hallucinated IDs, password
  targets, non-editable type rejected), verifier (tree diff,
  retry-once → re-plan → same-screen-3× loop stop), 25-step budget,
  JSONL traces.
- Backends: OpenAI-compatible HTTP (Ollama default; Nemotron 3
  Nano 4B vs Qwen3-4B bake-off config) + deterministic mock;
  bake-off harness (`brain/bakeoff.py`), no numbers yet.
- Android: goal UI, dependency-free WebSocket client, execute by
  element ID, confirm gate, app allowlist.
- Brain tests 17 incl. simulated Clock-alarm over a real socket.

## 0.1.0-m0 — Skeleton that taps
- Kotlin framework-Views app (no Compose/AndroidX, dependency-free),
  minSdk 29 / targetSdk 35.
- Permission onboarding (Accessibility, overlay, notifications,
  MediaProjection), foreground session service.
- AccessibilityService tree dump (logcat + JSON), tap-by-text with
  gesture fallback, password nodes protected.
- Draggable overlay bubble (status, Tap: Settings, Dump tree, STOP);
  one-shot screenshot.
- **Verified on physical device 2026-12-28** — bubble tap-by-text
  opened Settings from the home screen.
