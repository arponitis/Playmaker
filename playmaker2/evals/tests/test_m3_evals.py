"""M3 eval tests: vision fallback task + vision report fields.

Run: cd playmaker2/evals && python3 -m unittest discover -s tests -v
All simulated — mock vision backend, simulated phone.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "brain"))

from playmaker_brain.backends import MockBackend  # noqa: E402
from playmaker_brain.vision import MockVisionBackend  # noqa: E402

import runner  # noqa: E402
from tasks import BY_ID, GOLDEN_TASKS  # noqa: E402


class TestVisionEvalTask(unittest.TestCase):
    def test_thin_canvas_task_completes_via_vision(self):
        task = BY_ID["vision_canvas_play"]
        r = runner.run_once(task, MockBackend(),
                            vision_backend=MockVisionBackend())
        self.assertTrue(r["success"], r)
        self.assertEqual(r["screenshot_requests"], 1, r)
        self.assertEqual(r["vision_steps"], 1, r)
        self.assertEqual(r["invalid_actions"], 0, r)
        # One-step vision task: budget flag must be honest.
        self.assertTrue(r["vision_budget_exceeded"], r)

    def test_without_vision_backend_task_cannot_complete(self):
        task = BY_ID["vision_canvas_play"]
        r = runner.run_once(task, MockBackend(), vision_backend=None)
        self.assertFalse(r["success"], r)
        self.assertEqual(r["vision_steps"], 0, r)

    def test_golden_tasks_use_no_vision(self):
        for task in GOLDEN_TASKS:
            r = runner.run_once(task, MockBackend(),
                                vision_backend=MockVisionBackend())
            self.assertTrue(r["success"], (task.id, r))
            self.assertEqual(r["vision_steps"], 0, (task.id, r))
            self.assertEqual(r["screenshot_requests"], 0, (task.id, r))

    def test_summary_and_markdown_carry_vision_fields(self):
        task = BY_ID["vision_canvas_play"]
        runs = [runner.run_once(task, MockBackend(),
                                vision_backend=MockVisionBackend())
                for _ in range(3)]
        s = runner.summarize(task, runs)
        self.assertEqual(s["vision_steps"], 3, s)
        self.assertEqual(s["vision_budget_exceeded_runs"], 3, s)
        report = {
            "label": "SIMULATED (mock backend, simulated phone)",
            "backend": "mock", "runs_per_task": 3,
            "generated_at": "test", "tasks": [s],
            "total_runs": 3, "total_successes": 3,
            "overall_success_rate": 1.0,
        }
        md = runner.render_markdown(report)
        self.assertIn("Vision steps", md)


if __name__ == "__main__":
    unittest.main()
