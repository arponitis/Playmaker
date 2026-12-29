"""Brain unit + integration tests (stdlib unittest, no deps).

Run: cd brain && python3 -m unittest discover -s tests -v
"""
import json
import socket
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from playmaker_brain.agent import AgentSession, TraceRecorder
from playmaker_brain.backends import MockBackend, ScriptedBackend
from playmaker_brain.compaction import (compact_tree, estimate_tokens,
                                       normalize_observation, render,
                                       screen_hash)
from playmaker_brain.dsl import (DslError, needs_confirm, parse_action,
                                 validate_against)
from playmaker_brain.server import serve
from playmaker_brain.wsproto import client_handshake, encode_frame
from simulated_phone import SimulatedPhone, el


def node(text=None, desc=None, clickable=False, editable=False,
         password=False, visible=True, bounds=None, children=None,
         class_name="android.widget.TextView"):
    return {"text": text, "contentDescription": desc,
            "className": class_name, "bounds": bounds or [0, 0, 100, 50],
            "clickable": clickable, "editable": editable, "enabled": True,
            "visible": visible, "password": password,
            "children": children or []}


class TestDsl(unittest.TestCase):
    def test_parse_all_verbs(self):
        cases = {
            "tap e12": ("tap", "e12"), "long_press e3": ("long_press", "e3"),
            'type e4 "hello world"': ("type", "e4"),
            "open_app Clock": ("open_app", None),
            "swipe up": ("swipe", None), "scroll e5 down": ("scroll", "e5"),
            "scroll down": ("scroll", None), "back": ("back", None),
            "home": ("home", None), "wait 500": ("wait", None),
            'ask_user "which one?"': ("ask_user", None),
            'done "alarm set"': ("done", None),
            'fail "stuck"': ("fail", None),
        }
        for line, (kind, eid) in cases.items():
            a = parse_action(line)
            self.assertEqual((a.kind, a.element_id), (kind, eid), line)

    def test_type_text_unquoted_and_escaped(self):
        self.assertEqual(parse_action('type e4 "a \\"b\\" c"').text, 'a "b" c')
        self.assertEqual(parse_action("type e4 hello").text, "hello")

    def test_invalid_rejected(self):
        for bad in ["", "tap", "tap Settings", "tap x1", "swipe sideways",
                    "wait 99999", "explode e1", "type e4", "open_app"]:
            with self.assertRaises(DslError, msg=bad):
                parse_action(bad)

    def test_validate_element_refs(self):
        elements = [el("e1", "OK"), el("e2", "Search", editable=True),
                    {**el("e3", "[password field]"), "password": True}]
        validate_against(parse_action("tap e1"), elements)
        validate_against(parse_action('type e2 "x"'), elements)
        with self.assertRaises(DslError):  # hallucinated id
            validate_against(parse_action("tap e99"), elements)
        with self.assertRaises(DslError):  # password target
            validate_against(parse_action('type e3 "hunter2"'), elements)
        with self.assertRaises(DslError):  # type into non-editable
            validate_against(parse_action('type e1 "x"'), elements)

    def test_confirm_gate_labels(self):
        for label in ["Send", "Pay now", "Delete", "Place order",
                      "Sign in", "Buy", "Transfer"]:
            self.assertTrue(needs_confirm(parse_action("tap e1"),
                                          el("e1", label)), label)
        for label in ["Alarm", "Settings", "Sender info", "Payment methods"]:
            # 'Sender'/'Payment methods' — payment matches \bpayment\b;
            # that is intentional (conservative), sender does not match.
            expected = label == "Payment methods"
            self.assertEqual(needs_confirm(parse_action("tap e1"),
                                           el("e1", label)), expected, label)
        self.assertFalse(needs_confirm(parse_action("back"), None))


class TestCompaction(unittest.TestCase):
    def test_flatten_prune_and_ids(self):
        tree = node(children=[
            node(text="Title", bounds=[0, 0, 100, 50]),
            node(children=[  # layout container, dropped, child kept
                node(text="OK", clickable=True, bounds=[0, 100, 100, 150]),
            ]),
            node(text="Hidden", visible=False),
            node(text="secret123", password=True, editable=True,
                 bounds=[0, 200, 100, 250]),
            node(),  # empty container
        ])
        elements = compact_tree(tree)
        labels = [e["label"] for e in elements]
        self.assertEqual(labels, ["Title", "OK", "[password field]"])
        self.assertEqual([e["id"] for e in elements], ["e1", "e2", "e3"])
        self.assertNotIn("secret123", render(elements))

    def test_dedupe_and_reading_order(self):
        tree = node(children=[
            node(text="B", clickable=True, bounds=[0, 200, 100, 250]),
            node(text="A", clickable=True, bounds=[0, 0, 100, 50]),
            node(text="A", clickable=True, bounds=[0, 0, 100, 50]),
        ])
        self.assertEqual([e["label"] for e in compact_tree(tree)], ["A", "B"])

    def test_token_budget(self):
        children = [node(text=f"Item number {i} with some label text",
                         clickable=(i % 3 == 0),
                         bounds=[0, i * 60, 100, i * 60 + 50])
                    for i in range(300)]
        elements = compact_tree(node(children=children), token_budget=200)
        self.assertLessEqual(estimate_tokens(render(elements)), 200)
        # Actionable elements survive preferentially.
        self.assertTrue(any(e["clickable"] for e in elements))

    def test_normalize_phone_and_raw(self):
        phone_obs = {"package": "com.example",
                     "elements": [el("e1", "OK"), el("e2", "Cancel")]}
        pkg, els = normalize_observation(phone_obs)
        self.assertEqual((pkg, [e["id"] for e in els]),
                         ("com.example", ["e1", "e2"]))
        pkg, els = normalize_observation(
            {"package": "com.example",
             "tree": node(children=[node(text="OK", clickable=True)])})
        self.assertEqual(els[0]["label"], "OK")

    def test_screen_hash_stability(self):
        a = [el("e1", "OK"), el("e2", "Cancel")]
        b = [el("e1", "OK", bounds=[50, 50, 60, 60]), el("e2", "Cancel")]
        self.assertEqual(screen_hash("p", a), screen_hash("p", b))
        self.assertNotEqual(screen_hash("p", a),
                            screen_hash("p", [el("e1", "OK")]))


class TestAgentLoop(unittest.TestCase):
    def test_mock_clock_alarm_in_process(self):
        phone = SimulatedPhone()
        session = AgentSession(backend=MockBackend(),
                               trace=TraceRecorder(None, "test"))
        msg = session.start("Open Clock and set a 7am alarm",
                            phone.observation())
        for _ in range(15):
            if msg["type"] != "action":
                break
            obs, result = phone.execute(msg)
            msg = session.observe(obs, result)
        self.assertEqual(msg["type"], "done", msg)
        self.assertEqual(phone.screen, "alarm_list_set")
        self.assertLessEqual(session.step, 8)

    def test_retry_then_replan_then_loop(self):
        obs = {"package": "com.example", "elements": [el("e1", "OK")]}
        backend = ScriptedBackend(["tap e1", "tap e1", "tap e1"])
        session = AgentSession(backend=backend)
        msg = session.start("tap ok", obs)
        self.assertEqual(msg["action"]["raw"], "tap e1")
        msg = session.observe(obs, "Clicked")     # unchanged -> retry
        self.assertEqual(msg["type"], "action")
        msg = session.observe(obs, "Clicked")     # unchanged -> replan
        self.assertEqual(msg["type"], "action")
        msg = session.observe(obs, "Clicked")     # 3rd same -> loop stop
        self.assertEqual(msg["type"], "ask_user")

    def test_invalid_model_output_repaired_once(self):
        obs = {"package": "com.example", "elements": [el("e1", "OK")]}
        backend = ScriptedBackend(["tap e99", "tap e1"])
        session = AgentSession(backend=backend)
        msg = session.start("tap ok", obs)
        self.assertEqual(msg["action"]["raw"], "tap e1")

    def test_invalid_twice_fails(self):
        obs = {"package": "com.example", "elements": [el("e1", "OK")]}
        session = AgentSession(backend=ScriptedBackend(["nope", "nah"]))
        msg = session.start("tap ok", obs)
        self.assertEqual(msg["type"], "fail")

    def test_step_budget(self):
        # Screen changes every step (label counter) so no loop-stop;
        # budget must still cap it.
        backend = ScriptedBackend(["tap e1"] * 50)
        session = AgentSession(backend=backend, max_steps=3)
        obs = {"package": "p", "elements": [el("e1", "Screen 0")]}
        msg = session.start("loop forever", obs)
        for i in range(1, 10):
            if msg["type"] != "action":
                break
            msg = session.observe(
                {"package": "p", "elements": [el("e1", f"Screen {i}")]}, "ok")
        self.assertEqual(msg["type"], "fail")
        self.assertIn("budget", msg["reason"])

    def test_confirm_flag_in_action_message(self):
        obs = {"package": "com.example", "elements": [el("e1", "Send")]}
        session = AgentSession(backend=ScriptedBackend(["tap e1"]))
        msg = session.start("send it", obs)
        self.assertTrue(msg["needs_confirm"])
        self.assertEqual(msg["target"]["label"], "Send")


class TestWebSocketIntegration(unittest.TestCase):
    def test_clock_alarm_over_real_socket(self):
        server = serve("127.0.0.1", 0, MockBackend, trace_dir=None)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        phone = SimulatedPhone()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                reader = client_handshake(s, "127.0.0.1", port)

                def send(obj):
                    s.sendall(encode_frame(json.dumps(obj).encode(),
                                           mask=True))

                def recv():
                    opcode, payload = reader.read_message()
                    self.assertEqual(opcode, 0x1)
                    return json.loads(payload)

                send({"type": "goal",
                      "goal": "Open Clock and set a 7am alarm",
                      "observation": phone.observation()})
                msg = recv()
                for _ in range(15):
                    if msg["type"] != "action":
                        break
                    obs, result = phone.execute(msg)
                    send({"type": "observation", "observation": obs,
                          "last_result": result})
                    msg = recv()
                self.assertEqual(msg["type"], "done", msg)
                self.assertEqual(phone.screen, "alarm_list_set")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
