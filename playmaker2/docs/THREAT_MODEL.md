# PlayMaker 2.0 — Threat Model (M4)

Scope: Android app (AccessibilityService + overlay + MediaProjection),
Python brain on a LAN machine, open model behind an OpenAI-compatible
endpoint. Written for the sideload/personal-use reality of M0–M4, not
a Play Store launch. Residual risks are stated plainly; a mitigation
listed here exists in code unless marked **gap**.

## Assets

| Asset | Why it matters |
|---|---|
| Ability to tap/type in any app | The whole product; also the whole risk. Banking, messages, email are reachable. |
| Screen content (trees + screenshots) | Messages, balances, OTPs, health/financial data pass through the brain. |
| Typed text & goals | May contain addresses, message bodies, form data. |
| Pairing token | Whoever holds it can drive the phone via the brain. |
| Traces (JSONL) | Step history; would be a PII store if not redacted/retained. |
| Model endpoint | Sees goals + redacted screen text (+ screenshots for vision). |

## Actors

1. **Malicious screen content** — a web page, ad, message, or app UI
   carrying instruction-like text aimed at the agent (prompt
   injection), or a consequential button with an innocuous label.
2. **Rogue/compromised brain server** — anything on the LAN that can
   speak the WS protocol, or a brain process taken over. It can
   propose arbitrary actions; it must not be able to change policy.
3. **Other LAN devices** — try to connect to the brain and drive the
   phone, or sniff the plaintext `ws://` traffic.
4. **Other apps on the phone** — draw overlays, spoof labels, or read
   what PlayMaker leaves in storage/logcat.
5. **Physical access** — unlocked phone with a live session/bubble.
6. **The model itself** — hallucinates element ids, follows injected
   text, or proposes consequential actions unprompted. Treated as
   untrusted input, validated like any other.

## Trust boundaries

```
[User goal/voice] --trusted--> [Phone app: POLICY AUTHORITY]
                                     |  ^ observations (untrusted data)
                                     v  | actions (untrusted proposals)
                               [Brain: planner + vetting]
                                     |
                               [Model endpoint: untrusted output]
[Screen content] --untrusted data--> both phone snapshot and brain prompt
```

- **Phone is policy authority.** Confirm gate, allowlist, kill
  switch, session grant, password/secret refusal are enforced in
  `Policy.kt` / `AgentClient.kt` / accessibility service. Brain
  messages contain no field that can widen or disable any of them;
  such fields are never read (tested with a malicious-brain fixture
  in `evals/tests/test_m4_evals.py`).
- **Brain is a proposer.** DSL output is parsed strictly, validated
  against the live element list, vetted for allowlist + injection,
  and only then sent to the phone, which re-checks everything.
- **Screen content is data.** It is redacted and injection-scanned
  before reaching a model; flagged labels are neutralized in the
  prompt and blocked at execution unless the goal names them.

## Mitigations mapped to code

| Threat | Mitigation | Where |
|---|---|---|
| Injection steers planner | Pattern scan; flagged labels replaced in prompt; execution block + ask_user when goal doesn't name target; goal-named flagged target forced through confirm gate | `brain/playmaker_brain/injection.py`, `agent.py:_vet`, `compaction.py:render_prompt` |
| Consequential action without consent | Confirm gate on send/pay/delete/purchase/login/transfer/share/withdraw/authorize/install/erase/… labels, brain-flagged OR phone-detected; unlabeled coordinate taps always gate; timeout/pause/no-bubble = deny | `dsl.py:needs_confirm`, `Policy.kt:CONFIRM_RE`, `AgentClient.requestConfirm` |
| Rogue brain disables gate / widens allowlist | Phone never reads policy fields from wire; allowlist/kill/expiry checked phone-side per action | `AgentClient.executeGated`, `Policy.kt`, simphone tests |
| LAN stranger drives phone | Pairing token generated on phone, required in WS handshake (`X-PlayMaker-Token`, constant-time compare) when brain started with `--token` | `Policy.pairingToken`, `server.py:_handshake`, `WsClient.kt` |
| Password/OTP entry by agent | Password nodes placeholder-only, never read/typed either side; OTP/PIN/card-labeled fields refuse typing even if not marked password | `compaction.py`, `dsl.py:validate_against`, accessibility service |
| Secrets in prompt | Screen-derived text redacted (email/phone/SSN/card/secret phrases) before model; goal exempt as trusted instruction | `redaction.py`, `backends.build_messages` |
| Secrets in traces/logs/narration | Deep redaction of every trace record; image payloads reduced to length; narration stricter (standalone codes stripped) + phone mirror; tree dump redacted, password text never serialized | `agent.TraceRecorder`, `narration.py`, `Policy.redact*`, `dumpTree` |
| Trace accumulation | Retention caps (default 50 files / 14 days), purge on session create + `run_brain.py --purge-traces`; `brain/traces/` gitignored | `agent.purge_traces`, `.gitignore` |
| Screenshot persistence | Vision capture in-memory only, never written; debug capture persists only if user enables it (default off); brain never writes image to trace | `Screenshotter.kt`, `Policy.persistScreenshots` |
| Session left running | Session grant auto-expires (default 30 min, configurable); brain-side cap optional; STOP always works | `Policy.sessionExpired`, `SessionService` expiry check |
| Agent runs away | Step budget, loop detection (same screen 3×), pause/take-over cancels in-flight step, master kill switch disables all accessibility actions until re-enabled in app | `agent.py`, `AgentClient.pause`, `Policy.killSwitchOn` |
| Model hallucinates targets | Strict DSL parse, element-id validation, one repair round-trip, then fail | `dsl.py`, `agent._ask_backend` |
| Vision blind taps | Coordinate taps gate on claimed label; unlabeled always confirm; vision steps counted, >20% flagged | `dsl.needs_confirm`, `vision.py` |

## Residual risks (honest)

- **No TLS.** `ws://` on the LAN is plaintext: a LAN observer can read
  observations/actions and, with the token, impersonate the phone to
  the brain or the brain to the phone. Token stops casual connection,
  not sniffing. Mitigation today: trusted LAN only. **Gap:** wss with
  a pinned/self-signed cert is future work.
- **Token is a bearer secret on disk** in app prefs (not Keystore)
  and in the brain's command line/env. Anyone with either can pair.
  Regenerate in app Security section if leaked; restart brain.
- **Injection detection is pattern matching.** Novel phrasings, text
  split across elements, or instructions inside screenshots (vision
  path cannot redact pixels) can reach the model. Backstops are the
  confirm gate, allowlist, and step budget — not proof.
- **Label-based gate.** A consequential button labeled "OK" /
  "Continue" / an icon with no label in a tree tap does not trip the
  gate. Coordinate taps without labels do; tree taps on unlabeled
  elements rely on highlight + pause. Known limitation since M1.
- **Allowlist is substring matching** on package/app name; a hostile
  app with a lookalike package containing an allowlisted substring
  could pass. Use distinctive entries.
- **Redaction is regex.** Names, addresses, account context, and
  message bodies are not PII-patterned and do reach the model/trace
  (trace labels included). Treat traces as sensitive anyway; the
  model endpoint should be local (Ollama on the M3) for real use.
- **Physical access = full control** while a session is live and the
  phone is unlocked. Expiry + kill switch bound the window; they do
  not authenticate the human at the confirm gate (anyone holding the
  phone can tap Approve).
- **Accessibility service is powerful by design.** If the app itself
  is compromised, policy code is the attacker's. Sideload only from
  builds you produced; debug signing key is not a release identity.
- **Speech recognition may leave the device** depending on the
  phone's speech service; goals spoken aloud are audible nearby.

## Product decision (M4 item 13, recommendation)

Portfolio + personal sideload. Play Store Accessibility policy
requires a declared accessibility purpose and routinely rejects
general-purpose automation agents; do not plan distribution around
it. If this ever productizes, the honest wedges are (a) accessibility
guidance for users who need hands-free control, with the policy
layer as the feature, or (b) a Family Car OS companion for
document/maintenance flows — both need wss, Keystore token storage,
and a real release signing story first.
