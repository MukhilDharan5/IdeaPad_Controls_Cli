"""Exercise actual UI lifecycle with a fake display writer; never changes displays."""
import argparse
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

os.environ["GSETTINGS_BACKEND"] = "memory"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ideapad_control_center.app import Application
from gi.repository import GLib

parser = argparse.ArgumentParser()
parser.add_argument("--case", choices=["keep", "timeout", "close", "quit"], required=True)
args = parser.parse_args()
app = Application()
app.set_application_id(app.get_application_id() + ".Lifecycle." + args.case)
app.settings.set_boolean("automation-enabled", False)
app.settings.set_boolean("remember-page", False)
calls = []
completed = False
failure = None
start = time.monotonic()
tested = False


class FakeWriter:
    def __init__(self, snapshot, connector, original):
        self.state = snapshot.display
        self.connector = connector
        self.original = original

    def set_mode(self, connector, mode):
        # Expose the close/quit race before the apply result reaches GTK.
        time.sleep(0.25)
        calls.append((connector, mode))
        return self.original

    def read(self):
        return self.state


def done():
    global completed
    completed = True
    if args.case in ("keep", "timeout"):
        app.quit_app()


def check():
    global tested, failure
    if not app.window or not app.snapshot.timestamp:
        if time.monotonic() - start > 8:
            failure = "Application did not become ready"
            app.quit()
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE
    if not tested:
        output = next((o for o in app.snapshot.display.get("outputs", []) if o["builtin"]), None)
        if not output:
            failure = "No panel available for the read-only fixture"
            app.quit()
            return GLib.SOURCE_REMOVE
        original = output["current"]["id"]
        alternate = next((m["id"] for m in output["modes"] if m["id"] != original), None)
        if not alternate:
            failure = "No alternate rate available for the read-only fixture"
            app.quit()
            return GLib.SOURCE_REMOVE
        app.display_service = FakeWriter(app.snapshot, output["name"], original)
        app.change_display(output["name"], alternate, done)
        tested = True
        if args.case == "close":
            app.window.close()
            return GLib.SOURCE_REMOVE
        if args.case == "quit":
            app.quit_app()
            return GLib.SOURCE_REMOVE
    if args.case == "keep" and app.display_dialog:
        app.display_dialog.emit("response", "keep")
        return GLib.SOURCE_REMOVE
    if time.monotonic() - start > 25:
        failure = "Display lifecycle timed out"
        app.quit()
        return GLib.SOURCE_REMOVE
    return GLib.SOURCE_CONTINUE


def activated(*_):
    app.window.navigate("display")
    GLib.timeout_add(100, check)


app.connect_after("activate", activated)
with patch("ideapad_control_center.app.unlock_controls", return_value=True):
    status = app.run([sys.argv[0]])
expected = 1 if args.case == "keep" else 2
if failure or not completed or len(calls) != expected:
    print("FAIL", args.case, failure, "completed", completed, "fake writes", calls)
    raise SystemExit(1)
if expected == 2 and calls[1][1] != app.display_service.original:
    print("FAIL: previous mode was not restored")
    raise SystemExit(1)
print("PASS", args.case, "fake display writes", len(calls), "no hardware writes")
raise SystemExit(status)
