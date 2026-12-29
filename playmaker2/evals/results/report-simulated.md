# PlayMaker 2.0 golden-task eval report

**SIMULATED (mock backend, simulated phone)** · backend `mock` · 10 runs/task · 2026-12-29T01:05:17+0000

| Task | Success | Median steps | Median ms/step | p95 ms/step | Invalid actions | Gate fires |
|---|---|---|---|---|---|---|
| Open app + search (`open_app_search`) | 10/10 (100%) | 3.0 | 0.014 | 0.027 | 0 | 0 |
| Send a message (confirm gate) (`send_message_confirm_gate`) | 10/10 (100%) | 4.0 | 0.014 | 0.022 | 0 | 10 |
| Set reminder/alarm (`set_alarm`) | 10/10 (100%) | 6.0 | 0.007 | 0.011 | 0 | 0 |
| Find + toggle a setting (`toggle_setting`) | 10/10 (100%) | 3.0 | 0.008 | 0.01 | 0 | 0 |
| Fill a simple form (`fill_form`) | 10/10 (100%) | 4.0 | 0.019 | 0.033 | 0 | 0 |

Overall success: **100%** (50/50).

Exit bar (PLAN.md M2): >=80% success over 10 runs each, median <2s/step. Mock-backend numbers prove the harness and loop, NOT model quality — real numbers come from the Ollama backend on the M3 and the device runbook in evals/README.md.

