# PlayMaker 2.0 — Safety Review Checklist (M4)

Every safety item from PLAN.md mapped to status. ✅ = implemented +
tested (simulated where noted), ⚠️ = partial with stated limit,
❌ = not done. Device verification of M4 items is Shahriar's checklist
in the PR / README; nothing here claims on-device proof beyond M0.

## PLAN.md safety policy (architecture section)

| Item | Status | Evidence |
|---|---|---|
| Confirm-before send/pay/delete/purchase/login | ✅ | Gate patterns brain+phone, extended M4 (share/withdraw/authorize/install/erase/unsubscribe…); unlabeled coordinate taps always gate; timeout/pause fail closed. `dsl.py`, `Policy.kt`, brain+evals tests |
| App allowlist | ✅ | Phone-authoritative; brain mirrors via goal-supplied list; rogue-brain widening tested. `AgentClient`, `policy.py`, `simphone.py` |
| Password fields never read/typed | ✅ | Placeholder in compaction/snapshot; type refused both sides; M4 fixed debug tree dump serializing password text; OTP/PIN/card fields refuse typing. Tests in `test_m4.py` |
| Full trace log | ✅ | JSONL per step; M4 deep-redacted, image-free, retention-capped (50 files/14 days default, purge command). `agent.TraceRecorder` |

## M4 scope items

| Item | Status | Evidence |
|---|---|---|
| Threat model doc | ✅ | `docs/THREAT_MODEL.md` (actors, boundaries, residual risks) |
| Prompt-injection guard | ⚠️ | Pattern scan + prompt neutralization + execution block/ask_user + goal-named force-gate; golden task with injection element passes unchanged. Pattern matching only — novel phrasing/screenshot text can slip; see threat model |
| Confirm gates audit + enforcement tests | ✅ | Malicious-brain fixture (gate-off fields ignored), timeout fail-closed, share/unlabeled-coordinate gating. `evals/tests/test_m4_evals.py` |
| Allowlist enforcement | ✅ | open_app + foreground, brain + phone + simulator; widening ignored. Substring matching limit documented |
| Redaction (OTP/card/SSN/email/phone) in traces + prompt | ✅ | `redaction.py` unified; narration stricter; phone mirror in `Policy.kt`. Goal exempt in prompt (trusted), redacted in trace |
| Trace retention + purge | ✅ | Caps + `--purge-traces`; `brain/traces/` gitignored |
| Screenshot in-memory only by default | ✅ | Vision never persists; debug capture persists only on opt-in (default off); brain trace stores length only. Tested brain-side; phone side by code + device checklist |
| Session grant auto-expiry | ✅ | Default 30 min configurable in app; bubble/agent stop on expiry; brain cap optional. Brain expiry tested; phone timer device-checklist |
| Master kill switch | ✅ | Disables accessibility actions (agent, Tier-0, debug tap, gestures, global actions) until re-enabled in app; reads still allowed |
| Brain connection auth (shared token) | ✅ | Phone generates/shows token; brain `--token` requires handshake header, constant-time compare; wrong/missing rejected (tested over real socket). No TLS — LAN sniffing residual |
| On-device-only mode | ⚠️ | Tier-0 deterministic commands implemented (open/tap/back/home, voice + typed, full policy). No on-phone model — honest limits in `docs/ON_DEVICE_ONLY.md` |
| Safety review checklist | ✅ | This file |

## Earlier-milestone safety items re-checked

| Item | Status | Note |
|---|---|---|
| Pre-tap highlight (trust) | ✅ M3 | Ring ~350ms, configurable; pause during ring cancels tap |
| Interrupt / take-over | ✅ M3 | Bubble + volume keys; in-flight step discarded; confirm denied on pause |
| Vision budget guard | ✅ M3 | Vision steps counted; >20% flagged in trace/eval/message |
| Step budget + loop detection | ✅ M1 | 25 steps default; same screen 3× → ask_user |
| DSL strict validation | ✅ M1 | Hallucinated ids / password targets / non-editable type rejected, one repair |
| Narration secrets | ✅ M3→M4 | Typed text never narrated; redaction unified + phone mirror |

## Known gaps carried forward (not M4)

- ❌ TLS (`wss://`) phone↔brain; token in prefs, not Android Keystore.
- ❌ Release signing / Play Store path (recommendation: sideload +
  portfolio; see threat model product decision).
- ⚠️ Gate is label-based: innocuously-labeled consequential buttons
  ("OK" on a payment sheet) don't trip it.
- ⚠️ Injection guard is patterns, not a classifier; screenshot text
  is unredactable.
- ❌ Real-model safety numbers: bake-off + device evals still pending
  his M3 runs; simulated results never stand in for them.
