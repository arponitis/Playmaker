"""Simulated phone: canned screens + action executor for integration tests.

Models just enough of Android + Google Clock to run the M1 exit task
("Open Clock and set a 7am alarm") end-to-end through the real brain
loop and WebSocket server. Screens are compact element lists in exactly
the phone's wire format.
"""
from __future__ import annotations


def el(eid, label, clickable=True, editable=False, bounds=None):
    return {"id": eid, "label": label, "class": "Button",
            "bounds": bounds or [0, 0, 100, 100],
            "clickable": clickable, "editable": editable,
            "enabled": True, "password": False}


SCREENS = {
    "launcher": ("com.google.android.apps.nexuslauncher", [
        el("e1", "Clock"), el("e2", "Settings"), el("e3", "Gmail"),
        el("e4", "Search", editable=True),
    ]),
    "clock_home": ("com.google.android.deskclock", [
        el("e1", "Alarm"), el("e2", "Clock", clickable=False),
        el("e3", "Timer"), el("e4", "Stopwatch"),
    ]),
    "alarm_list_empty": ("com.google.android.deskclock", [
        el("e1", "Alarm", clickable=False),
        el("e2", "No alarms set", clickable=False),
        el("e3", "Add alarm"),
    ]),
    "time_picker": ("com.google.android.deskclock", [
        el("e1", "Set alarm", clickable=False),
        el("e2", "6"), el("e3", "7"), el("e4", "8"),
        el("e5", "AM"), el("e6", "PM"),
        el("e7", "Cancel"), el("e8", "OK"),
    ]),
    "time_picker_minute": ("com.google.android.deskclock", [
        el("e1", "Set alarm", clickable=False),
        el("e2", "00"), el("e3", "15"), el("e4", "30"), el("e5", "45"),
        el("e6", "AM"), el("e7", "PM"),
        el("e8", "Cancel"), el("e9", "OK"),
    ]),
    "time_picker_ready": ("com.google.android.deskclock", [
        el("e1", "7:00", clickable=False),
        el("e2", "AM"), el("e3", "PM"),
        el("e4", "Cancel"), el("e5", "OK"),
    ]),
    # M3 thin-tree fixture: a canvas/WebView player. The tree is a shell
    # (unlabeled WebView + ImageView); the drawn Play button exists only
    # in pixels, so the brain must use vision grounding (tap_xy).
    "canvas_player": ("com.example.canvasplayer", [
        {"id": "e1", "label": "", "class": "WebView",
         "bounds": [0, 0, 1080, 2400], "clickable": True,
         "editable": False, "enabled": True, "password": False},
        {"id": "e2", "label": "", "class": "ImageView",
         "bounds": [0, 300, 1080, 1500], "clickable": False,
         "editable": False, "enabled": True, "password": False},
    ]),
    "canvas_playing": ("com.example.canvasplayer", [
        el("e1", "Now playing", clickable=False),
        el("e2", "Pause"), el("e3", "Next track"),
    ]),
    "alarm_list_set": ("com.google.android.deskclock", [
        el("e1", "Alarm", clickable=False),
        el("e2", "7:00 AM", clickable=False),
        el("e3", "Add alarm"),
    ]),
}


class SimulatedPhone:
    """State machine: execute(action_msg) -> (observation, result_line)."""

    def __init__(self, screen="launcher"):
        self.screen = screen
        self.executed: list[str] = []

    def observation(self) -> dict:
        package, elements = SCREENS[self.screen]
        return {"package": package,
                "elements": [dict(e) for e in elements]}

    def screenshot(self) -> dict:
        """Fake screenshot payload (wire shape, not real pixels)."""
        return {"image_b64": "ZmFrZS1zY3JlZW5zaG90",  # "fake-screenshot"
                "image_mime": "image/jpeg", "width": 1080, "height": 2400}

    def execute(self, msg: dict) -> tuple[dict, str]:
        action = msg["action"]
        self.executed.append(action["raw"])
        kind = action["kind"]
        if kind == "open_app":
            if "clock" in (action.get("app") or "").lower():
                self.screen = "clock_home"
                return self.observation(), "Opened Clock"
            return self.observation(), f"No app named {action.get('app')}"
        if kind == "tap":
            target = msg.get("target") or {}
            label = target.get("label", "")
            transitions = {
                ("launcher", "Clock"): "clock_home",
                ("clock_home", "Alarm"): "alarm_list_empty",
                ("alarm_list_empty", "Add alarm"): "time_picker",
                ("time_picker", "7"): "time_picker_minute",
                ("time_picker_minute", "00"): "time_picker_ready",
                ("time_picker_ready", "AM"): "time_picker_ready",
                ("time_picker_ready", "OK"): "alarm_list_set",
                ("time_picker_minute", "OK"): "alarm_list_set",
                ("time_picker", "OK"): "alarm_list_set",
            }
            nxt = transitions.get((self.screen, label))
            if nxt:
                self.screen = nxt
                return self.observation(), f'Clicked "{label}"'
            return self.observation(), f'Clicked "{label}" (no transition)'
        if kind in ("tap_xy", "long_press_xy"):
            x, y = action.get("x", -1), action.get("y", -1)
            # Drawn Play button occupies roughly x 400-600, y 520-720
            # in normalized 0-1000 coordinates.
            if self.screen == "canvas_player" and \
                    400 <= x <= 600 and 520 <= y <= 720:
                self.screen = "canvas_playing"
                return self.observation(), \
                    f'Tapped "{action.get("label")}" at ({x}, {y}) via vision'
            return self.observation(), f"Tapped ({x}, {y}) (no transition)"
        if kind == "home":
            self.screen = "launcher"
            return self.observation(), "Home"
        if kind == "back":
            self.screen = "launcher"
            return self.observation(), "Back"
        return self.observation(), f"Executed {kind}"
