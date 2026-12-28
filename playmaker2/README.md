# PlayMaker 2.0 — M0 skeleton

Android full-control phone agent, successor to the 2022 Playmaker gesture
project. M0 proves the hands: accessibility tree dump, tap-by-text, overlay
bubble with STOP, foreground session service, MediaProjection consent +
one-shot screenshot. **No model, no network in M0.** See `PLAN.md` for the
full roadmap (M1 agent loop, M2 evals, M3 voice/overlay feel).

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

## What's stubbed / known limitations

- Tap-by-text only (exact-then-contains match, own package excluded,
  password nodes never matched or dumped with contents). No typing UI yet
  (`setText` exists in the service for M1), no swipe/scroll actions yet.
- Screenshot is one-shot per consent (Android 14+ token rule); no video
  stream, no downscale/JPEG pipeline yet — that's M1/M3 vision fallback.
- Bubble presets are hardcoded ("Tap: Settings", "Dump tree"); agent steps
  replace them in M1. Bubble is not focusable, so no text input in it.
- Session state is in-process statics; process death = session over
  (by design for M0 — STOP must always work).
- No app allowlist / confirm-before-send gates yet; nothing in M0 can send,
  pay, or delete — it can only tap what you tell it to tap.
