# PlayMaker 2.0 — M2 golden tasks + evals

Android full-control phone agent, successor to the 2022 Playmaker gesture
project. M0 proved the hands (tree dump, tap-by-text, overlay bubble,
screenshot) — **verified on device 2026-12-28**. M1 adds the brain:
a stdlib-only Python agent loop in `brain/` (compaction, action DSL,
verifier, traces, pluggable open-model backend) talking WebSocket to
the phone, which executes actions by element ID behind a confirm gate
and app allowlist. M2 adds the reliability layer: five golden tasks
as data in `evals/` (search, message + confirm gate, alarm, setting
toggle, form fill), a simulated phone that enforces the confirm gate
phone-side (Deny stops the action — tested), and an eval runner with
a regression gate. Simulated mock run: 50/50 over 10 runs/task,
baseline committed in `evals/results/` — harness proof, not model
quality; real numbers need the Ollama model on the M3 + device runs
(runbook: `evals/README.md`). See `PLAN.md` for the roadmap (M3 next)
and `brain/README.md` for brain setup.

Package: `com.arponitis.playmaker2` · compileSdk/targetSdk 35 ·
minSdk 29 (Android 10; everything M0 needs is mature there, Android 14+
quirks are runtime-guarded) · Kotlin, framework Views (no Compose/AndroidX
yet — deliberate, to keep the skeleton dependency-free; revisit in M1/M3).

## Build

Normal path (Android Studio or any machine with JDK 17 + Android SDK 35):

```bash
./gradlew assembleDebug
# APK: app/build/outputs/apk/debug/app-debug.apk
```

Set `sdk.dir` in `local.properties` if the SDK isn't found automatically.

> Note: the first APK was produced in a VM where Gradle's daemon socket was
> blocked, using `manual-build.sh` (aapt2 + kotlinc + d8 + zipalign +
> apksigner — the same tools Gradle drives). That script is kept for
> reference; prefer `./gradlew` on a normal machine. If the two ever
> disagree, Gradle wins.

## Install

```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Or copy the APK to the phone and tap it (allow install from that source).
It's a debug-signed APK; that's expected for sideloading M0.

## Grant permissions (in this order)

Open **PlayMaker 2.0**; the status block at the top tracks each grant.

1. **Accessibility** — tap "Grant Accessibility", find *PlayMaker 2.0* in
   Settings > Accessibility > Installed apps, turn it on. (Android may warn
   about restricted settings for sideloaded apps: if the toggle is greyed
   out, go to Settings > Apps > PlayMaker 2.0 > ⋮ > "Allow restricted
   settings", then retry.)
2. **Overlay** — tap "Grant overlay", allow "Display over other apps".
3. **Notifications** — accept the prompt (for the session notification).
4. **Screen capture** — tap "Grant screen capture" and approve. On
   Android 14+ consent is single-use: one grant = one screenshot.

## M0 exit test

1. Grant Accessibility + Overlay (above), all status lines ✓ except maybe
   capture consent.
2. Tap **Start session** — the bubble appears over other apps. Drag it by
   its title line.
3. Press Home so the launcher is showing (make sure a **Settings** icon is
   on the home screen; if not, use the debug field in the app with any
   visible icon label instead).
4. On the bubble, tap **Tap: Settings**.
   ✅ Pass: Settings opens, bubble status says `Clicked "Settings"` or
   `Tapped "Settings" via gesture at (...)`.
5. Tap **Dump tree** on the bubble (or in the app): logcat tag
   `PlayMaker2.A11y` shows the JSON tree, and
   `files/tree-latest.json` is written in app storage
   (`adb shell run-as com.arponitis.playmaker2 cat files/tree-latest.json`
   on a debuggable build).
6. Tap **STOP** on the bubble — bubble and notification disappear.

Screenshot check (optional): grant screen capture, start the session, then
"Take one screenshot" in the app → `files/screenshot-latest.png`.

## M1 exit test — "Open Clock and set a 7am alarm"

1. On the brain machine (M3 or any LAN machine):
   `cd playmaker2/brain && python3 run_brain.py --backend mock`
   (mock = deterministic, no model; swap in `--backend openai` +
   Ollama model for the real-model run — see `brain/README.md`).
2. Install the M1 APK over M0 (`adb install -r ...`, same signing key
   family; if Android refuses, uninstall first and re-grant).
3. Grant Accessibility + Overlay (if reinstalling), tap **Start session**.
4. Brain URL: `ws://<brain-machine-LAN-IP>:8765/session`.
   Goal is prefilled. Optionally set an allowlist (e.g. `clock`).
5. **Run goal**. Watch steps in the app log + bubble; the brain prints
   each action and writes `brain/traces/trace-*.jsonl`.
   ✅ Pass: Clock opens, alarm flow completes, log ends
   `✅ Done: 7:00 AM alarm is set`, and a 7:00 AM alarm exists.
6. Confirm-gate check (optional): goal that taps a "Send"/"Delete"
   label → overlay Approve/Deny appears; Deny must stop that action.

Known M1 limits: ws:// only (no TLS), brain must be LAN-reachable,
mock backend only scripts the alarm flow (+ label-match fallback),
real-model quality is unmeasured until the bake-off runs on the M3.

## What's stubbed / known limitations

- M0 debug tap-by-text remains; M1 executes tap/long-press/type/
  open_app/swipe/scroll/back/home/wait by element ID. Password nodes
  are never read, matched, or typed on either side.
- Screenshot is one-shot per consent (Android 14+ token rule); no video
  stream, no downscale/JPEG pipeline yet — that's M1/M3 vision fallback.
- Bubble keeps M0 presets plus live agent step status and the
  confirm-gate overlay. Bubble is not focusable, so no text input in it.
- Session state is in-process statics; process death = session over
  (by design for M0 — STOP must always work).
- Confirm gate + allowlist are enforced phone-side in M1, but the
  gate is label-based: a consequential button with an innocuous label
  ("OK" on a payment sheet) will not trip it. M4 hardening item.
