"""M3 tests: thin-tree heuristic, vision fallback, narration redaction,
pause/resume. Simulated only — no device, no real model.

Run: cd brain && python3 -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from playmaker_brain.agent import AgentSession, TraceRecorder
from playmaker_brain.backends import MockBackend, ScriptedBackend
from playmaker_brain.dsl import (DslError, needs_confirm, parse_action,
                                 validate_against)
from playmaker_brain.narration import (redact, summarize_action,
                                       summarize_terminal)
from playmaker_brain.vision import (MockVisionBackend, VisionContext,
                                   assess_thin)
from simulated_phone import SimulatedPhone, el


def canvas_el(eid, cls, clickable=True):
    return {"id": eid, "label": "", "class": cls,
            "bounds": [0, 0, 1080, 2400], "clickable": clickable,
            "editable": False, "enabled": True, "password": False}


class TestThinTree(unittest.TestCase):
    def test_empty_and_no_actionable_are_thin(self):
        self.assertTrue(assess_thin([]).thin)
        self.assertTrue(assess_thin(
            [el("e1", "Title", clickable=False)]).thin)

    def test_unlabeled_actionable_is_thin(self):
        a = assess_thin([canvas_el("e1", "Button"),
                         canvas_el("e2", "Button")])
        self.assertTrue(a.thin)
        self.assertIn("no labels", " ".join(a.reasons))

    def test_canvas_dominance_is_thin(self):
        a = assess_thin([canvas_el("e1", "WebView"),
                         canvas_el("e2", "ImageView", clickable=False)])
        self.assertTrue(a.thin)
        self.assertTrue(any("canvas" in r for r in a.reasons))

    def test_sparse_labels_is_thin(self):
        els = [el("e1", "OK")] + [canvas_el(f"e{i}", "Button")
                                  for i in range(2, 8)]
        self.assertTrue(assess_thin(els).thin)

    def test_sparse_but_labeled_is_not_thin(self):
        # Alarm list: one labeled action is exactly enough to plan.
        els = [el("e1", "Alarm", clickable=False),
               el("e2", "No alarms set", clickable=False),
               el("e3", "Add alarm")]
        self.assertFalse(assess_thin(els).thin)

    def test_normal_screen_is_not_thin(self):
        els = [el("e1", "Clock"), el("e2", "Settings"),
               el("e3", "Search", editable=True)]
        self.assertFalse(assess_thin(els).thin)

    def test_password_only_screen_is_thin_and_safe(self):
        els = [{**el("e1", "[password field]", editable=True),
                "password": True}]
        self.assertTrue(assess_thin(els).thin)


class TestVisionActionDsl(unittest.TestCase):
    def test_parse_tap_xy_with_label(self):
        a = parse_action('tap_xy 500 620 "Play"')
        self.assertEqual((a.kind, a.x, a.y, a.label),
                         ("tap_xy", 500, 620, "Play"))
        self.assertEqual(a.to_dict()["x"], 500)
        validate_against(a, [])  # no element reference needed

    def test_parse_long_press_xy_unlabeled(self):
        a = parse_action("long_press_xy 0 1000")
        self.assertEqual((a.x, a.y, a.label), (0, 1000, None))

    def test_out_of_range_rejected(self):
        for bad in ["tap_xy 1001 5", "tap_xy 5 1001", "tap_xy -1 5",
                    "tap_xy x y", "tap_xy 500"]:
            with self.assertRaises(DslError, msg=bad):
                parse_action(bad)

    def test_confirm_gate_coordinate_taps(self):
        # Labeled benign vision tap: no gate. Consequential label: gate.
        # Unlabeled (blind) coordinate tap: always gate.
        self.assertFalse(needs_confirm(
            parse_action('tap_xy 500 620 "Play"'), None))
        self.assertTrue(needs_confirm(
            parse_action('tap_xy 500 620 "Send"'), None))
        self.assertTrue(needs_confirm(
            parse_action("tap_xy 500 620"), None))


class TestVisionFallbackLoop(unittest.TestCase):
    def _session(self, vision=None):
        return AgentSession(
            backend=MockBackend(),
            vision_backend=vision or MockVisionBackend(),
            trace=TraceRecorder(None, "m3-test"))

    def test_thin_tree_task_completes_via_mock_vision(self):
        phone = SimulatedPhone(screen="canvas_player")
        session = self._session()
        msg = session.start("Tap Play to start playback",
                            phone.observation())
        # Brain must ask for a screenshot, not guess from the shell tree.
        self.assertEqual(msg["type"], "screenshot_request", msg)
        self.assertTrue(msg["thin"]["thin"])
        shot = phone.screenshot()
        msg = session.observe_screenshot(
            shot["image_b64"], shot["image_mime"], phone.observation())
        self.assertEqual(msg["type"], "action", msg)
        self.assertEqual(msg["action"]["kind"], "tap_xy")
        self.assertTrue(msg["vision"])
        self.assertEqual(msg["narration"], 'Tapping "Play" on screen.')
        obs, result = phone.execute(msg)
        self.assertEqual(phone.screen, "canvas_playing")
        msg = session.observe(obs, result)
        self.assertEqual(msg["type"], "done", msg)
        self.assertEqual(session.vision_steps, 1)
        # Single-step vision task inherently exceeds the 20% budget;
        # the trace/terminal must flag it, not hide it.
        self.assertTrue(msg["vision_budget_exceeded"])
        kinds = [r["type"] for r in session.trace.records]
        self.assertIn("screenshot_request", kinds)
        step = next(r for r in session.trace.records
                    if r["type"] == "step")
        self.assertTrue(step["vision"])
        self.assertTrue(step["thin_reasons"])

    def test_no_vision_backend_falls_back_to_tree_note(self):
        session = AgentSession(
            backend=ScriptedBackend(['ask_user "cannot see controls"']))
        phone = SimulatedPhone(screen="canvas_player")
        msg = session.start("Tap Play", phone.observation())
        self.assertEqual(msg["type"], "ask_user", msg)

    def test_screenshot_unavailable_never_loops(self):
        session = self._session()
        # After fallback the tree backend is consulted once (scripted
        # via MockBackend generic path would ask_user on canvas).
        phone = SimulatedPhone(screen="canvas_player")
        msg = session.start("Tap Play to start playback",
                            phone.observation())
        self.assertEqual(msg["type"], "screenshot_request")
        msg = session.screenshot_unavailable(
            "no MediaProjection consent", phone.observation())
        self.assertNotEqual(msg["type"], "screenshot_request", msg)

    def test_invalid_vision_output_repaired_once(self):
        vision = MockVisionBackend(
            script=["tap_xy 9999 1", 'tap_xy 500 620 "Play"'])
        session = self._session(vision)
        phone = SimulatedPhone(screen="canvas_player")
        msg = session.start("Tap Play", phone.observation())
        self.assertEqual(msg["type"], "screenshot_request")
        msg = session.observe_screenshot(
            "ZmFrZQ==", "image/jpeg", phone.observation())
        self.assertEqual(msg["action"]["kind"], "tap_xy", msg)

    def test_vision_budget_flag_clears_on_long_tree_session(self):
        # 1 vision step + 5 tree steps = ~17% <= 20%: no flag at end.
        session = self._session()
        phone = SimulatedPhone(screen="canvas_player")
        msg = session.start("Tap Play to start playback",
                            phone.observation())
        msg = session.observe_screenshot(
            "ZmFrZQ==", "image/jpeg", phone.observation())
        obs, result = phone.execute(msg)
        # Swap in a scripted tree backend for the remaining steps.
        session.backend = ScriptedBackend(["tap e2"] * 5
                                          + ['done "ok"'])
        for i in range(5):
            screen = {"package": "com.example.canvasplayer",
                      "elements": [el("e1", f"Now playing {i}",
                                      clickable=False),
                                   el("e2", "Pause")]}
            msg = session.observe(screen, "ok")
            self.assertEqual(msg["type"], "action", msg)
        msg = session.observe(
            {"package": "com.example.canvasplayer",
             "elements": [el("e1", "Now playing final", clickable=False),
                          el("e2", "Pause")]}, "ok")
        self.assertEqual(msg["type"], "done", msg)
        self.assertFalse(msg["vision_budget_exceeded"], msg)
        self.assertLessEqual(msg["vision_fraction"], 0.20)


class TestNarrationRedaction(unittest.TestCase):
    def test_otp_and_password_redacted(self):
        self.assertNotIn("483920", redact("Your code is 483920"))
        self.assertNotIn("hunter2", redact("password: hunter2"))
        self.assertNotIn("1234", redact("OTP 1234 for login"))
        self.assertNotIn("4111", redact("card 4111 1111 1111 1111"))

    def test_normal_text_survives(self):
        self.assertEqual(redact("7:00 AM alarm is set"),
                         "7:00 AM alarm is set")

    def test_type_never_narrates_typed_text(self):
        action = parse_action('type e2 "my secret message 483920"')
        line = summarize_action(action, el("e2", "Message",
                                           editable=True))
        self.assertEqual(line, 'Typing into "Message".')
        self.assertNotIn("secret", line)

    def test_password_field_generic(self):
        action = parse_action("tap e1")
        line = summarize_action(
            action, {**el("e1", "[password field]"), "password": True})
        self.assertIn("password field", line)

    def test_terminal_redacted(self):
        line = summarize_terminal("done", "Code 483920 entered")
        self.assertNotIn("483920", line)
        self.assertTrue(line.startswith("Done."))

    def test_action_messages_carry_narration(self):
        obs = {"package": "p", "elements": [el("e1", "Settings")]}
        session = AgentSession(backend=ScriptedBackend(["tap e1"]))
        msg = session.start("open settings", obs)
        self.assertEqual(msg["narration"], 'Tapping "Settings".')


class TestPauseResume(unittest.TestCase):
    def test_resume_discards_inflight_and_replans(self):
        obs1 = {"package": "p", "elements": [el("e1", "Settings")]}
        obs2 = {"package": "p", "elements": [el("e1", "Clock"),
                                             el("e2", "Settings")]}
        backend = ScriptedBackend(["tap e1", "tap e2"])
        session = AgentSession(backend=backend,
                               trace=TraceRecorder(None, "pause-test"))
        msg = session.start("open settings", obs1)
        self.assertEqual(msg["action"]["raw"], "tap e1")
        self.assertEqual(session.pause()["type"], "paused")
        # User took over, screen changed; resume must re-decide from
        # the fresh screen (tap e2 = Settings there), not retry e1.
        msg = session.resume(obs2, "user took over")
        self.assertEqual(msg["action"]["raw"], "tap e2", msg)
        kinds = [r["type"] for r in session.trace.records]
        self.assertIn("paused", kinds)
        self.assertIn("resumed", kinds)


if __name__ == "__main__":
    unittest.main()
