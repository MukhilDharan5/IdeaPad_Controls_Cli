"""Real app/GLib/HTTP/client integration. All hardware and display writes are fake."""
import copy
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

os.environ["GSETTINGS_BACKEND"] = "memory"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gi.repository import GLib
from ideapad_control_center.app import Application
from ideapad_control_center.api.client import Client, ClientError
from ideapad_control_center.hardware.model import Capability, Hardware, Metric, Snapshot

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
state = {"fn-lock": "1", "cpu-boost": "0", "platform-profile": "balanced"}
originals = {}
modifiers = False
samples = []
display_writes = []
unlock_calls = []
results = []
errors = []

hardware = Hardware(model="API validation fixture", product="82K2", supported_model=True,
    capabilities={k: Capability(k, k, True, choices=("balanced", "performance") if k == "platform-profile" else ("0", "1")) for k in state})


class Reader:
    def __init__(self, hw): pass
    def read(self, categories, **kwargs):
        samples.append(set(categories))
        return Snapshot(metrics={"battery-power": Metric(9.5, "W", "fixture", False, "")}, controls=state.copy(), timestamp=time.time())


class Power:
    active = "balanced"
    def read(self):
        return dict(available=True, active=self.active, profiles=["balanced", "performance", "power-saver"], holds=[], conflicts=[], battery_aware=False)
    def set_profile(self, profile, automatic=False):
        self.active = profile
        return profile


class Display:
    current = "60"
    def read(self):
        modes = [dict(id=r, width=1920, height=1080, rate=float(r)) for r in ("60", "120")]
        return dict(available=True, writable=True, backend="fixture", outputs=[dict(name="eDP-1", id="1", builtin=True, scale=1, modes=modes, current=next(m for m in modes if m["id"] == self.current))])
    def set_mode(self, connector, mode):
        if connector != "eDP-1" or mode not in ("60", "120"):
            raise RuntimeError("Invalid fixture mode")
        previous = self.current
        self.current = mode
        display_writes.append(mode)
        return previous


def set_control(key, value, interactive=True):
    originals.setdefault(key, state[key])
    state[key] = value
    return originals[key]


def restore(key, interactive=True):
    state[key] = originals[key]
    return state[key]


def set_mod(enabled, interactive=True):
    global modifiers
    modifiers = enabled
    return enabled


def unlock(interactive=True):
    unlock_calls.append(interactive)
    return True


app = Application()
app.set_application_id(app.get_application_id() + ".ApiValidation" + str(os.getpid()))
app.settings.set_boolean("api-enabled", True)
app.settings.set_uint("api-port", port)
app.power_service, app.display_service = Power(), Display()

with tempfile.TemporaryDirectory(prefix="ideapad-api-validation-") as runtime:
    runtime = Path(runtime)
    def exercise():
        try:
            deadline = time.monotonic() + 8
            while not (runtime / "ideapad-control-center/api.json").exists():
                if time.monotonic() >= deadline:
                    raise RuntimeError("API did not start")
                time.sleep(0.02)
            api = Client.discover(runtime / "ideapad-control-center/api.json")
            def job(method, path, data=None):
                return api.wait(api.request(method, path, data), timeout=10)
            assert api.request("GET", "/v1")["api_version"] == "1"
            fresh = job("POST", "/v1/telemetry/refresh", {"categories": ["cpu", "battery"]})
            assert fresh["metrics"]["battery-power"]["value"] == 9.5
            assert not unlock_calls, "API-only startup unexpectedly requested authorization"
            job("POST", "/v1/admin/unlock")
            job("POST", "/v1/admin/unlock")
            assert unlock_calls == [True], "Administrator grant was not reused"
            assert job("PUT", "/v1/controls/fn-lock", {"value": False})["value"] == "0"
            assert job("POST", "/v1/controls/fn-lock/restore")["value"] == "1"
            job("PUT", "/v1/utility/modifier-override", {"enabled": True})
            assert api.request("GET", "/v1/utility")["modifier_override"]["enabled"]
            job("PUT", "/v1/utility/modifier-override", {"enabled": False})
            job("PUT", "/v1/power/profile", {"profile": "performance"})
            assert api.request("GET", "/v1/power")["active"] == "performance"
            job("PATCH", "/v1/preferences", {"appearance": "dark", "advanced-mode": True})
            job("PUT", "/v1/automation", {"battery-profile": "balanced"})
            assert api.request("GET", "/v1/automation")["preferences"]["battery-profile"]["value"] == "balanced"
            # Apply with no window; use the actual 15-second GLib rollback timer.
            change = job("POST", "/v1/displays/changes", {"connector": "eDP-1", "mode_id": "120"})
            assert change["requires_confirmation"] and app.window is None
            deadline = time.monotonic() + 19
            while time.monotonic() < deadline:
                displays = api.request("GET", "/v1/displays")
                if not displays["pending_change"] and not displays["changing"]:
                    break
                time.sleep(0.2)
            assert app.display_service.current == "60", "15-second API rollback failed"
            assert display_writes == ["120", "60"]
            try:
                job("POST", "/v1/displays/changes/" + change["change_id"] + "/confirm")
                raise AssertionError("Expired display change was confirmed")
            except ClientError as error:
                assert error.code == "display_change_expired"
            change = job("POST", "/v1/displays/changes", {"connector": "eDP-1", "mode_id": "120"})
            assert job("POST", "/v1/displays/changes/" + change["change_id"] + "/confirm")["confirmed"]
            assert app.display_service.current == "120" and not app.display_holding
            change = job("POST", "/v1/displays/changes", {"connector": "eDP-1", "mode_id": "60"})
            assert job("POST", "/v1/displays/changes/" + change["change_id"] + "/revert")["reverted"]
            assert app.display_service.current == "120"
            assert job("POST", "/v1/ui/window", {"action": "navigate", "page": "utility"})["current_page"] == "utility"
            assert job("POST", "/v1/ui/window", {"action": "hide"})["visible"] is False
            assert api.request("GET", "/v1")["ready"], "API stopped with the window closed"
            assert "privacy" in api.request("GET", "/v1/diagnostics")
            # Installed client entrypoint uses identical module code.
            env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime))
            cli = subprocess.run([sys.executable, "-m", "ideapad_control_center.api.client", "request", "GET", "/v1/utility"], env=env, text=True, capture_output=True, timeout=5)
            assert cli.returncode == 0, cli.stderr
            assert '"fn_lock"' in cli.stdout
            job("POST", "/v1/preferences/reset")
            assert app.settings.get_boolean("api-enabled") and not modifiers
            api.request("POST", "/v1/application/quit")
            results.append("PASS: real HTTP, GLib jobs, Python/CLI clients, all control families, authorization reuse, UI close, 15-second rollback/confirm/revert; all writes fake")
        except BaseException as error:
            errors.append(repr(error))
            GLib.idle_add(lambda: (app.quit_app(), GLib.SOURCE_REMOVE)[1])
    thread = threading.Thread(target=exercise, daemon=True)
    with patch("ideapad_control_center.api.server.runtime_directory", return_value=runtime), \
         patch("ideapad_control_center.app.discover", return_value=hardware), \
         patch("ideapad_control_center.app.Reader", Reader), \
         patch("ideapad_control_center.app.helper_available", return_value=True), \
         patch("ideapad_control_center.app.unlock_controls", side_effect=unlock), \
         patch("ideapad_control_center.app.disconnect_controls"), \
         patch("ideapad_control_center.app.set_modifier_override", side_effect=set_mod), \
         patch("ideapad_control_center.app.modifier_override_status", side_effect=lambda: dict(enabled=modifiers, paused=False, logical_value=state["fn-lock"], error="")), \
         patch("ideapad_control_center.api.backend.set_control", side_effect=set_control), \
         patch("ideapad_control_center.api.backend.restore_control", side_effect=restore):
        thread.start()
        GLib.timeout_add_seconds(45, lambda: (errors.append("Validation timed out"), app.quit_app(), GLib.SOURCE_REMOVE)[2])
        status = app.run([sys.argv[0], "--api"])
    thread.join(2)
    assert not (runtime / "ideapad-control-center/api.json").exists(), "Discovery file survived shutdown"
if errors or not results:
    print("FAIL:", errors)
    raise SystemExit(1)
print(results[0])
raise SystemExit(status)
