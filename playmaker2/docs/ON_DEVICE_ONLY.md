# PlayMaker 2.0 — On-Device-Only Mode (M4)

Honest version: there is no on-phone model in v1, by measurement, not
oversight. Nemotron Nano 4B on a Galaxy S26 CPU prefills ~53 tok/s;
a 1,200-token tree is ~22s/step (PLAN.md model plan). That is laggy
by construction, so the phone stays thin and the brain runs on the
M3 over LAN.

What "on-device-only" means today is **Tier-0: deterministic
commands, no brain, no model, works offline.**

## Tier-0 commands (implemented M4)

From the bubble 🎤 Talk button or the app's Tier-0 field:

| Say / type | Does |
|---|---|
| `open Clock` / `launch Settings` | Open app by launcher label or package |
| `tap Settings` / `click Alarm` / `press OK` | Tap best node matching text/contentDescription |
| `go back` / `back` | Global Back |
| `go home` / `home` | Global Home |

Voice results matching Tier-0 execute locally and never contact the
brain; anything else is treated as a brain goal. Typed Tier-0 works
with no mic and no network.

Policy is identical to agent actions — Tier-0 is not a bypass:
kill switch, session grant expiry, app allowlist, and the confirm
gate (e.g. `tap Send` asks Approve/Deny) all apply.

## What Tier-0 cannot do

- Multi-step goals ("set a 7am alarm") — needs planner + verifier.
- Anything requiring reading comprehension of the screen.
- Vision grounding on canvas/WebView screens.
- Typing text, scrolling to find things, recovery when a tap misses.
  One command, one action, result line on the bubble/log.

## What would change the calculus

Revisit on-phone inference when any of these prove out in the
bake-off harness: GPU/NPU delegates for 1–2B GUI models at usable
prefill, tree compaction reliably under ~300 tokens, or a distilled
step model trained on PlayMaker traces. Until then, "on-device-only"
= Tier-0 + policy layer, and the README says so without dressing it
up as an agent.
