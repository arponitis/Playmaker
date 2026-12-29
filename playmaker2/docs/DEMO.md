# PlayMaker 2.0 — Demo Script & Recording Checklist (M5)

One 90-second demo that shows the whole thesis: voice goal →
highlight ring → narration → interrupt → confirm-gate deny. Record
only after the M1/M3/M4 device checklists pass on the phone being
filmed; if a beat fails on the day, re-record — never splice a fake
success.

## Preconditions

- Brain running on the laptop with the real model (or mock, labeled
  as such in the caption — do not pass mock off as a model):
  `python3 run_brain.py --backend openai --model qwen3:4b --token <token>`
- Phone: session started, bubble visible, narration ON, highlight
  350 ms (800 ms reads better on video — set it, note it in caption
  if asked), allowlist set to the demo apps.
- Targets prepped: no existing 7:00 AM alarm; a message thread with a
  throwaway contact openable; DND state known.

## 90-second script

| Time | Beat | Do / say |
|---|---|---|
| 0:00–0:10 | Hook | Home screen, bubble visible. Say to camera/mic: "2022, PlayMaker read my hand. Now it reads the phone's screen." |
| 0:10–0:20 | Voice goal | Tap 🎤 Talk, say: **"Open Clock and set a 7am alarm."** Bubble shows transcript; narration repeats the goal. |
| 0:20–0:45 | Watch it work | Hands off the phone. Orange ring marks each tap ~350 ms before it fires; narration speaks each step. Clock opens, alarm flow completes, narration: done. Show the 7:00 AM alarm. |
| 0:45–1:00 | Interrupt | New goal: **"Open Settings and turn on Do Not Disturb."** Mid-flow, press **Volume Down** (or tap ⏸ Pause). Agent stops instantly; use the phone yourself for two seconds; tap ▶ Resume — it re-plans from the current screen and finishes. |
| 1:00–1:20 | Confirm gate | Goal: **"Send 'demo' to <throwaway contact>."** When the Approve/Deny overlay appears on the Send action, tap **Deny**. Narration/log shows the action stopped; message NOT sent. Say: "Consequential actions always ask. Deny means deny." |
| 1:20–1:30 | Close | Tap STOP. "Tree-first, open models on my own machine, every step traced and eval'd. PlayMaker 2.0." |

Optional extra beat if time (vision fallback): open a canvas/WebView
screen, goal "Tap Play" — log shows `tree too thin -> screenshot
requested`, ring lands on the grounded point. Only include if real
vision grounding is running; mock vision must be labeled.

## Recording checklist

- [ ] Screen recording ON with overlay capture verified in a 5-second
      test clip first (bubble, highlight ring, and confirm overlay
      must all be visible in the recording — some recorders drop
      overlays; if dropped, film the phone with a second camera).
- [ ] Do Not Disturb ON for notifications **except** the demo's own
      DND beat — or record the DND beat last and re-enable after.
      No personal notifications may appear.
- [ ] **Do-not-show list:** pairing token (Security section), brain
      URL/IP if you consider it private, personal apps/messages/
      photos, notification shade contents, email/calendar widgets
      with real content, lock-screen notifications. Use a clean home
      screen page for the demo.
- [ ] Throwaway contact/thread for the message beat; no real
      conversations on screen.
- [ ] Battery >50%, brightness up, font size default, no night-light
      color shift.
- [ ] Narration audible: record system audio + mic, or caption every
      narration line in post.
- [ ] One full dry run off-camera before the take.

## Shot list for README GIF

Short loop, no audio needed, <10 s, captions burned in:

1. Bubble 🎤 tap → "Open Clock and set a 7am alarm" transcript.
2. Ring → tap → Clock opens. Ring → tap → Alarm tab.
3. Ring → tap → 7:00 AM alarm appears. Caption: "Tree-first. Highlight before every tap."
4. (Second GIF, safety) Confirm overlay on Send → Deny → message not
   sent. Caption: "Consequential actions ask first."

Keep GIFs under ~5 MB (downscale to 480px wide, 12–15 fps). Put
finished media in `docs/media/` and reference from the root README;
do not commit raw screen recordings.
