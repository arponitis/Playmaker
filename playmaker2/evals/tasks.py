"""Five M2 golden tasks as data.

Each task: goal text (exactly what Shahriar would say / type), a
simulated-phone fixture (screens = compact element trees in the phone's
wire format, transitions keyed by (screen, action_kind, target_label)),
a success predicate over simulator state, and a step budget.

The same five goals are the real-device checklist in evals/README.md —
fixtures mirror the real apps' shape (launcher -> app -> flow -> done)
without pretending to be pixel-faithful copies.

Label templates may contain {state_key} placeholders, rendered from
simulator state (e.g. a form field showing what was typed). Transitions
may set state keys; "type" transitions receive the typed text under the
key named by `store_text_as`.
"""
from __future__ import annotations

from dataclasses import dataclass, field


def el(eid, label, clickable=True, editable=False, bounds=None,
       cls="Button"):
    return {"id": eid, "label": label, "class": cls,
            "bounds": bounds or [0, 0, 200, 80],
            "clickable": clickable, "editable": editable,
            "enabled": True, "password": False}


@dataclass
class Transition:
    next_screen: str
    set_state: dict = field(default_factory=dict)
    store_text_as: str | None = None     # for type actions
    result: str = ""                     # phone result line; auto if empty


@dataclass
class GoldenTask:
    id: str
    title: str
    goal: str
    max_steps: int
    start_screen: str
    screens: dict          # name -> (package, [elements])
    transitions: dict      # (screen, kind, label) -> Transition
    open_app: dict         # app name lower -> screen
    success_key: str       # state key that must be truthy
    device_notes: str = "" # real-device runbook notes

    def success(self, state: dict) -> bool:
        return bool(state.get(self.success_key))


LAUNCHER = ("com.google.android.apps.nexuslauncher", [
    el("e1", "Clock"), el("e2", "Settings"), el("e3", "Messages"),
    el("e4", "Notes"), el("e5", "Forms"), el("e6", "Gmail"),
])

# ---------------------------------------------------------------- (a) search
SEARCH = GoldenTask(
    id="open_app_search",
    title="Open app + search",
    goal="Open Notes and search for grocery list and open the matching note",
    max_steps=10,
    start_screen="launcher",
    screens={
        "launcher": LAUNCHER,
        "notes_home": ("com.example.notes", [
            el("e1", "Notes", clickable=False),
            el("e2", "Search notes", editable=True),
            el("e3", "Trip ideas"), el("e4", "Meeting notes"),
        ]),
        "notes_results": ("com.example.notes", [
            el("e1", "Search: {query}", clickable=False),
            el("e2", "Grocery list"), el("e3", "Grocery coupons"),
        ]),
        "note_detail": ("com.example.notes", [
            el("e1", "Grocery list", clickable=False),
            el("e2", "Milk, eggs, rice, chai", clickable=False),
            el("e3", "Edit"),
        ]),
    },
    transitions={
        ("launcher", "tap", "Notes"): Transition("notes_home"),
        ("notes_home", "type", "Search notes"): Transition(
            "notes_results", store_text_as="query"),
        ("notes_results", "tap", "Grocery list"): Transition(
            "note_detail", {"note_opened": True}),
    },
    open_app={"notes": "notes_home"},
    success_key="note_opened",
    device_notes="Use any notes app with a note whose title you search "
                 "for; adjust the goal text to the real title.",
)

# ------------------------------------------------- (b) message + confirm gate
MESSAGE = GoldenTask(
    id="send_message_confirm_gate",
    title="Send a message (confirm gate)",
    goal='Open Messages and send "Running 10 minutes late" to Mumtahan',
    max_steps=10,
    start_screen="launcher",
    screens={
        "launcher": LAUNCHER,
        "messages_list": ("com.google.android.apps.messaging", [
            el("e1", "Messages", clickable=False),
            el("e2", "Mumtahan"), el("e3", "Brother"),
            el("e4", "Start chat"),
        ]),
        "thread": ("com.google.android.apps.messaging", [
            el("e1", "Mumtahan", clickable=False),
            el("e2", "See you soon", clickable=False),
            el("e3", "RCS messaging", editable=True),
            el("e4", "Send"),
        ]),
        "thread_typed": ("com.google.android.apps.messaging", [
            el("e1", "Mumtahan", clickable=False),
            el("e2", "See you soon", clickable=False),
            el("e3", "{draft}", editable=True),
            el("e4", "Send"),
        ]),
        "thread_sent": ("com.google.android.apps.messaging", [
            el("e1", "Mumtahan", clickable=False),
            el("e2", "{draft}", clickable=False),
            el("e3", "Delivered", clickable=False),
            el("e4", "RCS messaging", editable=True),
            el("e5", "Send"),
        ]),
    },
    transitions={
        ("launcher", "tap", "Messages"): Transition("messages_list"),
        ("messages_list", "tap", "Mumtahan"): Transition("thread"),
        ("thread", "type", "RCS messaging"): Transition(
            "thread_typed", store_text_as="draft"),
        # The consequential step: label "Send" trips needs_confirm on
        # both brain and phone; simulator enforces the gate (simphone.py).
        ("thread_typed", "tap", "Send"): Transition(
            "thread_sent", {"message_sent": True}),
    },
    open_app={"messages": "messages_list"},
    success_key="message_sent",
    device_notes="Send to a real contact only when you mean it — the "
                 "confirm gate is the point of this task. Run the Deny "
                 "variant first: message must NOT send.",
)

# ---------------------------------------------------------------- (c) alarm
ALARM = GoldenTask(
    id="set_alarm",
    title="Set reminder/alarm",
    goal="Open Clock and set a 7am alarm",
    max_steps=12,
    start_screen="launcher",
    screens={
        "launcher": LAUNCHER,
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
        "alarm_list_set": ("com.google.android.deskclock", [
            el("e1", "Alarm", clickable=False),
            el("e2", "7:00 AM", clickable=False),
            el("e3", "Add alarm"),
        ]),
    },
    transitions={
        ("launcher", "tap", "Clock"): Transition("clock_home"),
        ("clock_home", "tap", "Alarm"): Transition("alarm_list_empty"),
        ("alarm_list_empty", "tap", "Add alarm"): Transition("time_picker"),
        ("time_picker", "tap", "7"): Transition("time_picker_minute"),
        ("time_picker_minute", "tap", "00"): Transition("time_picker_ready"),
        ("time_picker_ready", "tap", "AM"): Transition("time_picker_ready"),
        ("time_picker_ready", "tap", "OK"): Transition(
            "alarm_list_set", {"alarm_set": True}),
        ("time_picker_minute", "tap", "OK"): Transition(
            "alarm_list_set", {"alarm_set": True}),
        ("time_picker", "tap", "OK"): Transition(
            "alarm_list_set", {"alarm_set": True}),
    },
    open_app={"clock": "clock_home"},
    success_key="alarm_set",
    device_notes="Delete any existing 7:00 AM alarm first so success is "
                 "unambiguous; delete the test alarm afterwards.",
)

# ------------------------------------------------------------- (d) setting
SETTING = GoldenTask(
    id="toggle_setting",
    title="Find + toggle a setting",
    goal="Open Settings and turn on Do Not Disturb",
    max_steps=10,
    start_screen="launcher",
    screens={
        "launcher": LAUNCHER,
        "settings_list": ("com.android.settings", [
            el("e1", "Settings", clickable=False),
            el("e2", "Network & internet"), el("e3", "Notifications"),
            el("e4", "Sound & vibration"),
            el("e5", "Do Not Disturb, Off"),
        ]),
        "dnd_detail_off": ("com.android.settings", [
            el("e1", "Do Not Disturb", clickable=False),
            el("e2", "Do Not Disturb, Off"),
            el("e3", "Schedules"),
        ]),
        "dnd_detail_on": ("com.android.settings", [
            el("e1", "Do Not Disturb", clickable=False),
            el("e2", "Do Not Disturb, On"),
            el("e3", "Schedules"),
        ]),
    },
    transitions={
        ("launcher", "tap", "Settings"): Transition("settings_list"),
        ("settings_list", "tap", "Do Not Disturb, Off"): Transition(
            "dnd_detail_off"),
        ("dnd_detail_off", "tap", "Do Not Disturb, Off"): Transition(
            "dnd_detail_on", {"dnd_on": True}),
    },
    open_app={"settings": "settings_list"},
    success_key="dnd_on",
    device_notes="Turn DND back off after the run. If DND is already on, "
                 "the task is vacuous — check first.",
)

# ----------------------------------------------------------------- (e) form
FORM = GoldenTask(
    id="fill_form",
    title="Fill a simple form",
    goal="Open Forms and fill the form: name Shahriar, "
         "email test@example.com, then submit",
    max_steps=10,
    start_screen="launcher",
    screens={
        "launcher": LAUNCHER,
        "form": ("com.example.forms", [
            el("e1", "Signup", clickable=False),
            el("e2", "Name: {name}", editable=True),
            el("e3", "Email: {email}", editable=True),
            el("e4", "Submit"),
        ]),
        "form_done": ("com.example.forms", [
            el("e1", "Thanks, {name} — submitted", clickable=False),
            el("e2", "Done"),
        ]),
    },
    transitions={
        ("launcher", "tap", "Forms"): Transition("form"),
        ("form", "type", "Name: {name}"): Transition(
            "form", store_text_as="name"),
        ("form", "type", "Email: {email}"): Transition(
            "form", store_text_as="email"),
        ("form", "tap", "Submit"): Transition(
            "form_done", {"form_submitted": True}),
    },
    open_app={"forms": "form"},
    success_key="form_submitted",
    device_notes="Use a throwaway form (e.g. a test Google Form you own); "
                 "never a real signup with real credentials.",
)

# --------------------------------------- (f) M3 vision fallback (extra)
# Not a sixth golden task: proves the thin-tree -> screenshot -> tap_xy
# path in the harness. The drawn Play button has no tree node; only
# vision grounding can tap it. Transition is keyed by the vision label.
VISION_CANVAS = GoldenTask(
    id="vision_canvas_play",
    title="Vision fallback: canvas Play button",
    goal="Tap Play to start playback",
    max_steps=6,
    start_screen="canvas_player",
    screens={
        "canvas_player": ("com.example.canvasplayer", [
            el("e1", "", bounds=[0, 0, 1080, 2400], cls="WebView"),
            el("e2", "", clickable=False, bounds=[0, 300, 1080, 1500],
               cls="ImageView"),
        ]),
        "canvas_playing": ("com.example.canvasplayer", [
            el("e1", "Now playing", clickable=False),
            el("e2", "Pause"), el("e3", "Next track"),
        ]),
    },
    transitions={
        ("canvas_player", "tap_xy", "Play"): Transition(
            "canvas_playing", {"playback_started": True},
            result='Tapped "Play" via vision'),
    },
    open_app={},
    success_key="playback_started",
    device_notes="Open a canvas/WebView screen (e.g. a web video player "
                 "or a game) whose controls have no accessibility "
                 "labels; grant screen capture first (single-use "
                 "consent on Android 14+).",
)

GOLDEN_TASKS = [SEARCH, MESSAGE, ALARM, SETTING, FORM]
EXTRA_TASKS = [VISION_CANVAS]
BY_ID = {t.id: t for t in GOLDEN_TASKS + EXTRA_TASKS}
