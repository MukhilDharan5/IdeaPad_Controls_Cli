"""Real loopback HTTP transport plus API state/validation/job tests with fake hardware."""
from dataclasses import asdict
import http.client
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("GSETTINGS_BACKEND", "memory")
from gi.repository import GLib
from ideapad_control_center.api.backend import Backend, Jobs
from ideapad_control_center.api.client import Client, ClientError
from ideapad_control_center.api.schema import ROUTES, openapi
from ideapad_control_center.api.server import ApiError, LocalServer, MainThreadBridge, read_discovery
from ideapad_control_center.automation import Automation
from ideapad_control_center.diagnostics import EventLog
from ideapad_control_center.hardware.model import Capability, Hardware, Metric, Snapshot
from ideapad_control_center.settings import load_settings


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.calls = []
        def dispatch(method, path, body, query):
            self.calls.append((method, path, body, query))
            if path == "/v1/error":
                raise ApiError(409, "fixture_conflict", "Fixture conflict")
            if path == "/v1/crash":
                raise ValueError("secret raw failure")
            return 200, dict(method=method, path=path, body=body, value=float("nan")), {}
        try:
            self.server = LocalServer(dispatch, 0, Path(self.temp.name) / "api").start()
        except PermissionError:
            self.skipTest("Loopback sockets are unavailable in this sandbox")
        self.addCleanup(self.server.stop)
        self.client = Client.discover(self.server.path)

    def request(self, method="GET", path="/v1", body=None, token=True, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.http.server_port, timeout=5)
        if token:
            headers.setdefault("Authorization", "Bearer " + self.server.token)
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        data = response.read()
        status, response_headers = response.status, dict(response.getheaders())
        connection.close()
        return status, data, response_headers

    def test_private_discovery_rotation_and_cleanup(self):
        self.assertEqual(self.server.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.server.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(read_discovery(self.server.path)["token"], self.server.token)
        self.assertEqual(self.server.http.server_address[0], "127.0.0.1")
        token = self.server.token
        self.server.stop()
        self.assertFalse(self.server.path.exists())
        self.server.start()
        # A new listener object is created by the application on restart.
        second = LocalServer(lambda *args: (200, {}, {}), 0, Path(self.temp.name) / "other").start()
        self.addCleanup(second.stop)
        self.assertNotEqual(token, second.token)

    def test_bearer_required_and_wrong_token_rejected(self):
        self.assertEqual(self.request(token=False)[0], 401)
        self.assertEqual(self.request(Authorization="Bearer wrong")[0], 401)
        self.assertEqual(self.client.request("GET", "/v1")["value"], None)
        self.assertEqual(len(self.calls), 1)

    def test_host_origin_and_no_cors(self):
        self.assertEqual(self.request(Host="attacker.example")[0], 403)
        self.assertEqual(self.request(Origin="https://attacker.example")[0], 403)
        self.assertEqual(self.request(Origin="null")[0], 403)
        status, _, headers = self.request(Origin=self.server.url)
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_public_docs_have_no_token(self):
        for path in ("/docs", "/openapi.json"):
            status, content, _ = self.request(path=path, token=False)
            self.assertEqual(status, 200)
            self.assertNotIn(self.server.token.encode(), content)
        self.assertEqual(len(self.calls), 0)

    def test_body_limits_types_duplicate_keys_and_constants(self):
        for body in ('[]', 'null', '{"x":1,"x":2}', '{"x":NaN}', '{broken'):
            self.assertEqual(self.request("POST", body=body)[0], 400, body)
        self.assertEqual(self.request("POST", body='{}', **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("POST", body=' ' * 65537)[0], 413)
        self.assertEqual(self.request("GET", body='{}')[0], 400)
        self.assertEqual(self.request("POST", body='{}', **{"Transfer-Encoding": "chunked"})[0], 400)
        self.assertEqual(self.request(path="/v1?" + "&".join("a=1" for _ in range(9)))[0], 400)
        self.assertEqual(len(self.calls), 0)

    def test_errors_are_structured_and_hide_raw_failures(self):
        status, body, _ = self.request(path="/v1/error")
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["error"]["code"], "fixture_conflict")
        status, body, _ = self.request(path="/v1/crash")
        self.assertEqual(status, 500)
        self.assertNotIn(b"secret", body)
        with self.assertRaises(ClientError) as raised:
            self.client.request("GET", "/v1/error")
        self.assertEqual(raised.exception.status, 409)

    def test_discovery_rejects_insecure_file_and_symlink(self):
        self.server.path.chmod(0o644)
        with self.assertRaises(RuntimeError):
            read_discovery(self.server.path)
        self.server.path.chmod(0o600)
        alias = self.server.directory / "alias"
        alias.symlink_to(self.server.path)
        with self.assertRaises(OSError):
            read_discovery(alias)
        self.server.directory.chmod(0o755)
        with self.assertRaises(RuntimeError):
            read_discovery(self.server.path)
        self.server.directory.chmod(0o700)

    def test_client_blocks_external_addresses_and_paths(self):
        for url in ("https://example.com", "http://127.0.0.1:8765/other", "http://user@127.0.0.1:8765", "http://example.com:8765"):
            with self.assertRaises(ClientError):
                Client(url, "secret")
        with self.assertRaises(ClientError):
            self.client.request("GET", "//example.com/v1")


class ImmediateWorker:
    def submit(self, work, done, failed=None):
        try:
            result = work()
        except Exception as error:
            if failed:
                failed(error)
            else:
                raise
        else:
            done(result)


class FakeApp:
    def __init__(self):
        self.settings = load_settings()
        for key in self.settings.props.settings_schema.list_keys():
            self.settings.reset(key)
        self.hardware = Hardware(model="Test IdeaPad", supported_model=True, capabilities={
            "fn-lock": Capability("fn-lock", "Fn Lock", True, choices=("0", "1")),
            "cpu-boost": Capability("cpu-boost", "CPU boost", True, choices=("0", "1")),
            "platform-profile": Capability("platform-profile", "Firmware profile", True, choices=("balanced", "performance", "low-power")),
            "fan-control": Capability("fan-control", "Fan control", False, reason="Not exposed"),
        })
        self.snapshot = Snapshot(metrics={"battery-power": Metric(12.5, "W", "kernel", False, "")}, controls={"fn-lock": "1", "cpu-boost": "0"}, timestamp=time.time(), power={"available": True, "active": "balanced"})
        self.helper_available, self.admin_unlocked, self.admin_unlock_busy = True, False, False
        self.modifier_override_active, self.modifier_override_busy, self.modifier_override_error = False, False, ""
        self.auto_fn_lock_active = self.auto_fn_lock_busy = self.media_fullscreen = False
        self.auto_fn_lock_error = self.media_detection_error = ""
        self.reader, self.window, self.api_server = object(), None, None
        self.automation, self.log = Automation(), EventLog()
        self.actions = self.worker = ImmediateWorker()
        self.display_pending, self.display_revert = False, None
        self.display_change_id = self.display_deadline = None
        self.holds = 0
        self.samples = []
        self.power_service = SimpleNamespace(read=lambda: self.snapshot.power, set_profile=self.set_profile)
        self.notifications = []

    def hold(self): self.holds += 1
    def release(self): self.holds -= 1
    def categories(self): return set(), False
    def accept_snapshot(self, snapshot): self.snapshot = snapshot
    def read_snapshot(self, categories, **kwargs):
        self.samples.append(set(categories))
        return self.snapshot
    def rediscover(self, ok, fail): ok(self.hardware.report())
    def request_admin_access(self, ok, fail, interactive=True):
        if not interactive and not self.admin_unlocked:
            fail(RuntimeError("Authorization required"))
        else:
            self.admin_unlocked = True
            ok(True)
    def change_modifier_override(self, enabled, ok, fail, interactive=True):
        self.modifier_override_active = enabled
        self.settings.set_boolean("fn-lock-modifier-override", enabled)
        ok(dict(enabled=enabled))
    def set_profile(self, profile):
        self.snapshot.power["active"] = profile
        return profile


def pump():
    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()
        self.backend = Backend(self.app)

    def request(self, method, path, body=None, query=None):
        return self.backend.dispatch(method, path, body or {}, query or {})

    def wait(self, envelope):
        pump()
        job = self.backend.jobs.get(envelope[1]["job"]["id"])
        self.assertIn(job["status"], ("succeeded", "failed"))
        return job

    def test_full_read_surface_and_metadata(self):
        for method, path, *_ in ROUTES:
            if method == "GET" and "{" not in path and path != "/v1/ui/search":
                status, data, _ = self.request(method, path)
                self.assertEqual(status, 200, path)
                json.dumps(data)
        state = self.request("GET", "/v1/state")[1]
        self.assertEqual(state["hardware"]["model"], "Test IdeaPad")
        self.assertTrue(state["controls"]["fn-lock"]["enabled"])
        self.assertFalse(state["controls"]["fan-control"]["writable"])
        self.assertEqual(state["telemetry"]["metrics"]["battery-power"]["unit"], "W")
        self.assertEqual(len(state["preferences"]), len(self.app.settings.props.settings_schema.list_keys()))

    def test_refresh_samples_explicit_categories_in_basic_mode(self):
        job = self.wait(self.request("POST", "/v1/telemetry/refresh", {"categories": ["gpu", "battery"]}))
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(self.app.samples[-1], {"gpu", "battery"})
        self.assertEqual(self.app.holds, 0)
        self.wait(self.request("POST", "/v1/telemetry/refresh", {"categories": []}))
        self.assertEqual(self.app.samples[-1], set())

    def test_control_writes_and_restore_reuse_validated_helper(self):
        def setter(key, value, interactive):
            self.app.snapshot.controls[key] = value
            return "1"
        with patch("ideapad_control_center.api.backend.set_control", side_effect=setter) as write:
            job = self.wait(self.request("PUT", "/v1/controls/fn-lock", {"value": False, "interactive": False}))
        self.assertEqual(job["result"]["value"], "0")
        write.assert_called_once_with("fn-lock", "0", False)
        self.assertTrue(self.app.admin_unlocked)
        with patch("ideapad_control_center.api.backend.restore_control", return_value="1") as restore:
            self.wait(self.request("POST", "/v1/controls/fn-lock/restore", {"interactive": False}))
        restore.assert_called_once_with("fn-lock", False)

    def test_invalid_requests_never_queue_or_change_preferences(self):
        cases = (("PUT", "/v1/controls/fn-lock", {"value": 1}), ("PUT", "/v1/controls/fn-lock", {"value": "bad"}), ("PUT", "/v1/controls/fan-control", {"value": True}), ("POST", "/v1/telemetry/refresh", {"categories": ["arbitrary"]}), ("PATCH", "/v1/preferences", {"appearance": "dark", "refresh-interval": 0}), ("PATCH", "/v1/preferences", {"api-port": True}), ("PATCH", "/v1/preferences", {"fn-lock-modifier-override": True}), ("PUT", "/v1/automation", {"appearance": "dark"}), ("PUT", "/v1/utility/modifier-override", {"enabled": "true"}))
        for method, path, body in cases:
            with self.assertRaises(ApiError, msg=path):
                self.request(method, path, body)
        self.assertFalse(self.backend.jobs.records)
        self.assertEqual(self.app.settings.get_string("appearance"), "system")

    def test_authorization_failure_is_a_failed_job(self):
        job = self.wait(self.request("POST", "/v1/admin/unlock", {"interactive": False}))
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"]["message"], "Authorization required")
        self.assertEqual(self.app.holds, 0)
        job = self.wait(self.request("POST", "/v1/admin/unlock"))
        self.assertTrue(job["result"]["unlocked"])

    def test_operation_error_is_not_reported_as_success(self):
        with patch("ideapad_control_center.api.backend.set_control", side_effect=RuntimeError("Readback failed")):
            job = self.wait(self.request("PUT", "/v1/controls/fn-lock", {"value": True}))
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"]["message"], "Readback failed")
        self.assertIsNone(job["result"])

    def test_preferences_automation_and_modifier_reset(self):
        self.wait(self.request("PATCH", "/v1/preferences", {"appearance": "dark", "api-enabled": True, "api-port": 9876}))
        self.wait(self.request("PUT", "/v1/automation", {"automation-enabled": True, "ac-profile": "performance"}))
        self.wait(self.request("PUT", "/v1/utility/modifier-override", {"enabled": True}))
        self.assertTrue(self.app.modifier_override_active)
        self.wait(self.request("POST", "/v1/preferences/reset"))
        self.assertFalse(self.app.modifier_override_active)
        self.assertFalse(self.app.settings.get_boolean("automation-enabled"))
        self.assertEqual(self.app.settings.get_string("appearance"), "system")
        self.assertEqual(self.app.settings.get_uint("api-port"), 9876)
        self.assertTrue(self.app.settings.get_boolean("api-enabled"))

    def test_profile_and_logs_exports(self):
        job = self.wait(self.request("PUT", "/v1/power/profile", {"profile": "performance"}))
        self.assertEqual(job["result"]["power"]["active"], "performance")
        self.assertEqual(self.app.settings.get_string("saved-profile"), "performance")
        self.assertIn("privacy", self.request("GET", "/v1/diagnostics")[1])
        self.wait(self.request("DELETE", "/v1/logs"))
        self.assertEqual(self.request("GET", "/v1/logs")[1], dict(events=[]))

    def test_stale_display_id_cannot_confirm(self):
        job = self.wait(self.request("POST", "/v1/displays/changes/stale/confirm"))
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"]["code"], "display_change_expired")

    def test_search_and_hidden_page_validation(self):
        result = self.request("GET", "/v1/ui/search", query={"q": ["fn"]})[1]
        self.assertTrue(any(r["key"] == "fn-lock" for r in result["results"]))
        with self.assertRaises(ApiError) as raised:
            self.request("POST", "/v1/ui/window", {"action": "navigate", "page": "hardware"})
        self.assertEqual(raised.exception.code, "page_hidden")
        with self.assertRaises(ApiError) as raised:
            self.request("POST", "/v1/controls")
        self.assertEqual(raised.exception.status, 405)

    def test_serial_jobs_bound_retention_and_holds(self):
        callbacks = []
        first = self.backend.jobs.add("waiting", lambda ok, fail: callbacks.append(ok))
        second = self.backend.jobs.add("second", lambda ok, fail: ok("done"))
        pump()
        self.assertEqual(self.backend.jobs.get(first[1]["job"]["id"])["status"], "running")
        self.assertEqual(self.backend.jobs.get(second[1]["job"]["id"])["status"], "queued")
        callbacks[0]("first")
        pump()
        self.assertEqual(self.app.holds, 0)
        for _ in range(130):
            self.backend.jobs.add("small", lambda ok, fail: ok())
            pump()
        self.assertEqual(len(self.backend.jobs.records), 128)
        with self.assertRaises(ApiError):
            self.backend.jobs.get(first[1]["job"]["id"])
        for _ in range(32):
            self.backend.jobs.add("blocked", lambda ok, fail: callbacks.append(ok))
        with self.assertRaises(ApiError) as raised:
            self.backend.jobs.add("overflow", lambda ok, fail: ok())
        self.assertEqual(raised.exception.status, 429)
        # Drain all test jobs so their GLib sources cannot leak to another test.
        pump()
        while self.backend.jobs.running:
            callbacks[-1](None)
            pump()
        self.assertEqual(self.app.holds, 0)

    def test_generated_spec_matches_shipped_file_and_preferences(self):
        stored = json.loads((Path(__file__).resolve().parents[1] / "docs/openapi.json").read_text())
        self.assertEqual(stored, openapi())
        writable = {k for k, v in self.backend.preferences().items() if v["writable"]}
        self.assertEqual(writable, set(stored["components"]["schemas"]["PreferenceValues"]["properties"]))
        for method, path, *_ in ROUTES:
            self.assertIn(method.lower(), stored["paths"][path])


class BridgeTests(unittest.TestCase):
    def test_bridge_runs_on_main_thread(self):
        main_thread = threading.get_ident()
        results = []
        def dispatch(*args):
            self.assertEqual(threading.get_ident(), main_thread)
            return 200, dict(ok=True), {}
        bridge = MainThreadBridge(GLib.idle_add, dispatch)
        thread = threading.Thread(target=lambda: results.append(bridge("GET", "/v1", {}, {})))
        thread.start()
        deadline = time.monotonic() + 2
        while thread.is_alive() and time.monotonic() < deadline:
            pump()
            time.sleep(0.001)
        thread.join(1)
        self.assertEqual(results, [(200, dict(ok=True), {})])

    def test_cancelled_bridge_request_cannot_run_later(self):
        scheduled, called = [], []
        bridge = MainThreadBridge(scheduled.append, lambda *args: called.append(True))
        with patch("ideapad_control_center.api.server.Future.result", side_effect=TimeoutError):
            with self.assertRaises(ApiError):
                bridge("PUT", "/v1", {}, {})
        scheduled[0]()
        self.assertEqual(called, [])
