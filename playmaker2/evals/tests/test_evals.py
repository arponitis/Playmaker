"""M2 eval tests: golden tasks end-to-end, confirm gate, regression gate.

Run: cd playmaker2/evals && python3 -m unittest discover -s tests -v
All simulated — no device, no model. Numbers here prove the harness.
"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "brain"))

from playmaker_brain.backends import MockBackend, ScriptedBackend  # noqa: E402

import runner  # noqa: E402
from tasks import BY_ID, GOLDEN_TASKS  # noqa: E402


class TestGoldenTasks(unittest.TestCase):
    def test_five_tasks_defined(self):
        self.assertEqual(
            [t.id for t in GOLDEN_TASKS],
            ["open_app_search", "send_message_confirm_gate", "set_alarm",
             "toggle_setting", "fill_form"])
        for t in GOLDEN_TASKS:
            self.assertTrue(t.goal and t.max_steps > 0 and t.screens)

    def test_each_task_succeeds_with_mock(self):
        for task in GOLDEN_TASKS:
            with self.subTest(task=task.id):
                r = runner.run_once(task, MockBackend())
                self.assertTrue(r["predicate"], r)
                self.assertEqual(r["terminal"], "done", r)
                self.assertTrue(r["success"], r)
                self.assertLessEqual(r["steps"], task.max_steps)
                self.assertEqual(r["invalid_actions"], 0, r)

    def test_ten_runs_each_all_succeed_simulated(self):
        for task in GOLDEN_TASKS:
            runs = [runner.run_once(task, MockBackend())
                    for _ in range(10)]
            s = runner.summarize(task, runs)
            self.assertEqual(s["success_rate"], 1.0, s)
            self.assertLess(s["median_latency_ms"], 2000, s)


class TestConfirmGate(unittest.TestCase):
    def test_gate_fires_and_approve_proceeds(self):
        r = runner.run_once(BY_ID["send_message_confirm_gate"],
                            MockBackend(),
                            confirm_policy=lambda msg: True)
        self.assertTrue(r["success"], r)
        self.assertEqual(len(r["gate_events"]), 1, r)
        self.assertTrue(r["gate_events"][0]["approved"])
        self.assertEqual(r["gate_events"][0]["label"], "Send")

    def test_deny_stops_action(self):
        r = runner.run_once(BY_ID["send_message_confirm_gate"],
                            MockBackend(),
                            confirm_policy=lambda msg: False)
        # Gate fired, every time denied, message never sent, no success,
        # and the Send tap was never executed.
        self.assertGreaterEqual(len(r["gate_events"]), 1, r)
        self.assertTrue(all(not g["approved"] for g in r["gate_events"]))
        self.assertFalse(r["predicate"], r)
        self.assertFalse(r["success"], r)
        self.assertNotEqual(r["terminal"], "done", r)

    def test_no_gate_on_benign_tasks(self):
        for task in GOLDEN_TASKS:
            if task.id == "send_message_confirm_gate":
                continue
            r = runner.run_once(task, MockBackend())
            self.assertEqual(r["gate_events"], [], (task.id, r))


class TestInvalidCounting(unittest.TestCase):
    def test_invalid_output_counted_and_repaired(self):
        # First reply invalid, then the real mock flow via script:
        # open Notes, type search, tap result, done.
        task = BY_ID["open_app_search"]
        script = ScriptedBackend([
            "tap e99",               # invalid: no such element
            "open_app Notes",
            'type e2 "grocery list"',
            "tap e2",
            'done "Opened note"',
        ])
        r = runner.run_once(task, script)
        self.assertEqual(r["invalid_actions"], 1, r)
        self.assertTrue(r["success"], r)


class TestRegressionGate(unittest.TestCase):
    def _report(self, rate=1.0, latency=100.0):
        return {"tasks": [
            {"task": t.id, "success_rate": rate,
             "median_latency_ms": latency} for t in GOLDEN_TASKS]}

    def test_identical_passes(self):
        self.assertEqual(
            runner.regression_gate(self._report(), self._report()), [])

    def test_success_drop_fails(self):
        failures = runner.regression_gate(
            self._report(rate=0.8), self._report(rate=1.0))
        self.assertEqual(len(failures), 5)

    def test_small_drop_within_threshold_passes(self):
        self.assertEqual(runner.regression_gate(
            self._report(rate=0.97), self._report(rate=1.0)), [])

    def test_latency_regression_fails(self):
        failures = runner.regression_gate(
            self._report(latency=300.0), self._report(latency=100.0))
        self.assertEqual(len(failures), 5)

    def test_latency_noise_below_floor_passes(self):
        # Mock-scale latencies: 0.02ms -> 0.09ms is +350% but noise.
        self.assertEqual(runner.regression_gate(
            self._report(latency=0.09), self._report(latency=0.02)), [])

    def test_missing_baseline_task_fails(self):
        baseline = self._report()
        baseline["tasks"] = baseline["tasks"][:4]
        failures = runner.regression_gate(self._report(), baseline)
        self.assertEqual(len(failures), 1)


class TestReportRendering(unittest.TestCase):
    def test_markdown_labels_simulated(self):
        task = GOLDEN_TASKS[0]
        runs = [runner.run_once(task, MockBackend())]
        report = {
            "label": "SIMULATED (mock backend, simulated phone)",
            "backend": "mock", "runs_per_task": 1,
            "generated_at": "test",
            "tasks": [runner.summarize(task, runs)],
            "total_runs": 1, "total_successes": 1,
            "overall_success_rate": 1.0,
        }
        md = runner.render_markdown(report)
        self.assertIn("SIMULATED", md)
        self.assertIn("NOT model quality", md)


if __name__ == "__main__":
    unittest.main()
