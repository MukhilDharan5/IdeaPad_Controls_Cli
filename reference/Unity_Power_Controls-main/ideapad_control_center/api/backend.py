"""API adapter. Every method and callback executes on the application main thread."""
from collections import deque
from dataclasses import asdict
import time
import uuid

from gi.repository import GLib

from .. import APP_ID, APP_NAME, VERSION
from ..diagnostics import report
from ..hardware.controls import restore_control, set_control
from .server import ApiError

WRITABLE = frozenset({"cpu-boost", "conservation", "charge-type", "fn-lock", "platform-profile"})
CATEGORIES = frozenset({"cpu", "gpu", "thermal", "battery", "battery-power", "power-source"})
AUTOMATION_KEYS = frozenset({"automation-enabled", "battery-profile", "ac-profile", "refresh-automation", "battery-refresh", "ac-refresh", "apply-startup", "saved-profile", "launch-on-login"})
PAGES = (("performance", "Performance"), ("battery", "Battery"), ("graphics", "Graphics"), ("thermal", "Thermal"), ("display", "Display"), ("utility", "Utility"), ("automation", "Automation"), ("hardware", "Hardware"), ("settings", "Settings"), ("about", "About"))
ADVANCED = frozenset({"graphics", "thermal", "hardware", "about"})


def fields(body, allowed, required=()):
    unknown = set(body) - set(allowed)
    missing = set(required) - set(body)
    if unknown or missing:
        raise ApiError(400, "invalid_fields", "Unknown fields: " + ", ".join(sorted(unknown)) if unknown else "Required fields: " + ", ".join(sorted(missing)))


def boolean(body, key, default=True):
    value = body.get(key, default)
    if type(value) is not bool:
        raise ApiError(400, "invalid_value", key + " must be a boolean")
    return value


def string(body, key):
    value = body.get(key)
    if not isinstance(value, str) or not value or len(value) > 128:
        raise ApiError(400, "invalid_value", key + " must be a nonempty string of at most 128 characters")
    return value


class Jobs:
    """Bounded serial queue; an application hold covers every accepted job."""
    def __init__(self, app):
        self.app = app
        self.records = {}
        self.pending = deque()
        self.running = None

    def add(self, operation, start):
        if len(self.pending) + bool(self.running) >= 32:
            raise ApiError(429, "queue_full", "At most 32 jobs may be pending")
        while len(self.records) >= 128:
            old = next((k for k, v in self.records.items() if v["status"] in ("succeeded", "failed")), None)
            if old is None:
                break
            del self.records[old]
        job = dict(id=uuid.uuid4().hex, operation=operation, status="queued", created_at=time.time(), started_at=None, finished_at=None, result=None, error=None)
        self.records[job["id"]] = job
        self.pending.append((job, start))
        self.app.hold()
        GLib.idle_add(self.next)
        return 202, dict(job=job.copy()), {"Location": "/v1/jobs/" + job["id"]}

    def next(self):
        if self.running or not self.pending:
            return GLib.SOURCE_REMOVE
        job, start = self.pending.popleft()
        self.running = job["id"]
        job.update(status="running", started_at=time.time())
        def complete(result=None, error=None):
            if job["status"] != "running":
                return
            job.update(status="failed" if error else "succeeded", result=result, finished_at=time.time())
            if error:
                job["error"] = {"code": error.code if isinstance(error, ApiError) else "operation_failed", "message": str(error) if isinstance(error, (RuntimeError, ValueError, PermissionError, ApiError)) else "Operation failed or authorization was denied; check the system helper and supported interfaces"}
                self.app.log.add("error", job["error"]["message"])
            self.running = None
            self.app.release()
            GLib.idle_add(self.next)
        try:
            start(lambda result=None: complete(result=result), lambda error: complete(error=error))
        except Exception as error:
            complete(error=error)
        return GLib.SOURCE_REMOVE

    def get(self, identity):
        if identity not in self.records:
            raise ApiError(404, "job_not_found", "Job was not found or has expired")
        return self.records[identity].copy()


class Backend:
    def __init__(self, app):
        self.app = app
        self.jobs = Jobs(app)

    def admin(self):
        a = self.app
        return dict(helper_available=a.helper_available, unlocked=a.admin_unlocked, busy=a.admin_unlock_busy, scope="This application connection; revoked on quit")

    def utility(self):
        a = self.app
        return dict(fn_lock=self.control("fn-lock"),
            auto_fn_lock=dict(enabled=a.settings.get_boolean("auto-fn-lock"), active=a.auto_fn_lock_active,
                              fullscreen_media=a.media_fullscreen, busy=a.auto_fn_lock_busy,
                              error=a.auto_fn_lock_error or a.media_detection_error),
            modifier_override=dict(preferred=a.settings.get_boolean("fn-lock-modifier-override"), enabled=a.modifier_override_active, busy=a.modifier_override_busy, paused=a.snapshot.utility.get("paused", False), error=a.modifier_override_error))

    def control(self, key):
        a = self.app
        cap = a.hardware.capabilities.get(key)
        if not cap:
            if key == "fn-lock" and not a.reader:
                return dict(key=key, available=False, writable=False, value=None, reason="Hardware discovery has not completed", choices=[])
            raise ApiError(404, "control_not_found", "Unknown hardware control")
        value = a.snapshot.controls.get(key)
        return dict(**asdict(cap), writable=cap.available and key in WRITABLE and a.helper_available, value=value, enabled=(value == "1") if value in ("0", "1") else None)

    def controls(self):
        return {key: self.control(key) for key in self.app.hardware.capabilities}

    def preferences(self, subset=None):
        s = self.app.settings
        schema = s.props.settings_schema
        result = {}
        for key in sorted(schema.list_keys()):
            if subset and key not in subset:
                continue
            sk = schema.get_key(key)
            result[key] = dict(value=s.get_value(key).unpack(), default=sk.get_default_value().unpack(), type=sk.get_value_type().dup_string(), range=sk.get_range().unpack(), description=sk.get_summary(), writable=key != "fn-lock-modifier-override" and s.is_writable(key), write_endpoint="/v1/utility/modifier-override" if key == "fn-lock-modifier-override" else "/v1/preferences")
        return result

    def validate_preferences(self, values, subset=None):
        schema = self.app.settings.props.settings_schema
        fields(values, subset or schema.list_keys())
        variants = {}
        for key, value in values.items():
            if key == "fn-lock-modifier-override":
                raise ApiError(400, "utility_endpoint_required", "Change modifier shortcuts through /v1/utility/modifier-override")
            sk = schema.get_key(key)
            signature = sk.get_value_type().dup_string()
            valid = ((signature == "b" and type(value) is bool) or (signature == "u" and type(value) is int and 0 <= value <= 4294967295) or (signature == "s" and isinstance(value, str) and len(value) <= 128))
            if not valid:
                raise ApiError(400, "invalid_preference", "Invalid type or value for " + key)
            variant = GLib.Variant(signature, value)
            if not sk.range_check(variant):
                raise ApiError(400, "invalid_preference", "Value outside the supported range for " + key)
            if key == "last-page" and value not in dict(PAGES):
                raise ApiError(400, "invalid_preference", "Unknown page")
            if key == "saved-profile" and value not in ("", "power-saver", "balanced", "performance"):
                raise ApiError(400, "invalid_preference", "Unknown saved profile")
            variants[key] = variant
        return variants

    def apply_preferences(self, variants):
        for key, variant in variants.items():
            if not self.app.settings.is_writable(key):
                raise ApiError(409, "preference_locked", "Preference is locked by system policy: " + key)
        for key, variant in variants.items():
            if not self.app.settings.set_value(key, variant) or self.app.settings.get_value(key) != variant:
                raise ApiError(409, "preference_failed", "Could not apply " + key)
        return self.preferences(set(variants)) if variants else {}

    def displays(self):
        a = self.app
        pending = None
        if a.display_revert:
            connector, mode, _ = a.display_revert
            pending = dict(change_id=a.display_change_id, connector=connector, previous_mode_id=mode, expires_at=a.display_deadline)
        return dict(**a.snapshot.display, changing=a.display_pending, pending_change=pending)

    def automation(self):
        a = self.app
        return dict(preferences=self.preferences(AUTOMATION_KEYS), runtime=dict(initialized=a.automation.initialized, last_power_source=a.automation.last_source, holds=a.snapshot.power.get("holds", []), conflicts=a.snapshot.power.get("conflicts", []), battery_aware=a.snapshot.power.get("battery_aware", False)))

    def ui(self):
        a = self.app
        advanced = a.settings.get_boolean("advanced-mode")
        return dict(advanced_mode=advanced, visible=bool(a.window and a.window.get_visible()), current_page=a.window.current_page if a.window else None, pages=[dict(key=k, title=t, visible=advanced or k not in ADVANCED) for k, t in PAGES])

    def info(self):
        a = self.app
        return dict(name=APP_NAME, application_id=APP_ID, application_version=VERSION, api_version="1", url=a.api_server.url if a.api_server else None, docs="/docs", openapi="/openapi.json", ready=bool(a.reader), authentication="Bearer token in $XDG_RUNTIME_DIR/ideapad-control-center/api.json")

    def telemetry(self):
        return asdict(self.app.snapshot)

    def refresh(self, success, failure, categories=None):
        a = self.app
        if not a.reader:
            a.rediscover(lambda _: self.refresh(success, failure, categories), failure)
            return
        selected = set(categories) if categories is not None else {c for c in ("cpu", "gpu", "thermal", "battery") if a.settings.get_boolean("monitor-" + c)} | {"power-source"}
        def done(snapshot):
            a.accept_snapshot(snapshot)
            if a.window:
                a.window.update()
            success(self.telemetry())
        a.worker.submit(lambda: a.read_snapshot(selected, force=True, display_needed=True), done, failure)

    def work(self, action, success, failure, transform=None, privileged=False):
        def changed(result):
            if privileged:
                self.app.admin_unlocked = True
            self.app.log.add("api", "API operation completed")
            def refreshed(_):
                try:
                    transformed = transform(result) if transform else result
                except Exception as error:
                    failure(error)
                    return
                success(transformed)
            # Refresh only the categories already monitored by the application.
            self.refresh(refreshed, failure, self.app.categories()[0])
        self.app.actions.submit(action, changed, failure)

    def require_control(self, key):
        cap = self.control(key)
        if not cap["available"] or not cap["writable"]:
            raise ApiError(409, "control_unavailable", cap.get("reason") or "This control is not available or the system helper is missing")
        return cap

    def dispatch(self, method, path, body, query):
        a = self.app
        if query and not (method == "GET" and path == "/v1/ui/search"):
            raise ApiError(400, "invalid_query", "This endpoint does not accept query parameters")
        read = {
            "/v1": self.info, "/v1/hardware": a.hardware.report, "/v1/telemetry": self.telemetry,
            "/v1/controls": self.controls, "/v1/power": lambda: a.snapshot.power,
            "/v1/utility": self.utility, "/v1/preferences": self.preferences,
            "/v1/automation": self.automation, "/v1/displays": self.displays,
            "/v1/admin": self.admin, "/v1/diagnostics": lambda: report(a.hardware, a.snapshot),
            "/v1/logs": lambda: dict(events=list(a.log.events)), "/v1/ui": self.ui,
            "/v1/jobs": lambda: dict(jobs=[v.copy() for v in self.jobs.records.values()]),
            "/v1/state": lambda: dict(application=self.info(), hardware=a.hardware.report(), telemetry=self.telemetry(), controls=self.controls(), utility=self.utility(), admin=self.admin(), preferences=self.preferences(), automation=self.automation(), displays=self.displays(), ui=self.ui()),
        }
        if method == "GET" and path in read:
            return 200, read[path](), {}
        parts = path.strip("/").split("/")
        if method == "GET" and len(parts) == 3 and parts[:2] == ["v1", "jobs"]:
            return 200, dict(job=self.jobs.get(parts[2])), {}
        if len(parts) in (3, 4) and parts[:2] == ["v1", "controls"]:
            key = parts[2]
            if method == "GET" and len(parts) == 3:
                return 200, self.control(key), {}
            if method == "PUT" and len(parts) == 3:
                fields(body, ("value", "interactive"), ("value",))
                cap = self.require_control(key)
                value = body["value"]
                if type(value) is bool:
                    value = "1" if value else "0"
                if not isinstance(value, str) or value not in cap["choices"]:
                    raise ApiError(400, "invalid_value", "value must be one of the control's advertised choices")
                interactive = boolean(body, "interactive")
                return self.jobs.add("set-control", lambda ok, fail: self.work(lambda: set_control(key, value, interactive), ok, fail, lambda _: self.control(key), privileged=True))
            if method == "POST" and len(parts) == 4 and parts[3] == "restore":
                fields(body, ("interactive",))
                self.require_control(key)
                interactive = boolean(body, "interactive")
                target = "charge-type" if key == "conservation" and a.hardware.capabilities.get("charge-type") and a.hardware.capabilities["charge-type"].available else key
                return self.jobs.add("restore-control", lambda ok, fail: self.work(lambda: restore_control(target, interactive), ok, fail, lambda _: self.control(target), privileged=True))
        if method == "POST" and path == "/v1/hardware/refresh":
            fields(body, ())
            return self.jobs.add("discover-hardware", lambda ok, fail: a.rediscover(ok, fail))
        if method == "POST" and path == "/v1/telemetry/refresh":
            fields(body, ("categories",))
            categories = body.get("categories")
            if categories is not None and (not isinstance(categories, list) or any(not isinstance(c, str) or c not in CATEGORIES for c in categories) or len(categories) > 6):
                raise ApiError(400, "invalid_value", "categories must be a list drawn from cpu, gpu, thermal, battery, battery-power, power-source")
            return self.jobs.add("refresh-telemetry", lambda ok, fail: self.refresh(ok, fail, categories))
        if method == "PUT" and path == "/v1/power/profile":
            fields(body, ("profile", "interactive"), ("profile",))
            profile, interactive = string(body, "profile"), boolean(body, "interactive")
            if profile not in ("power-saver", "balanced", "performance", "low-power", "quiet"):
                raise ApiError(400, "invalid_value", "Unknown power profile; inspect /v1/power and platform-profile choices")
            def change():
                if a.power_service.read().get("available"):
                    return a.power_service.set_profile(profile)
                return set_control("platform-profile", profile, interactive)
            def selected(_):
                if profile in ("power-saver", "balanced", "performance"):
                    a.settings.set_string("saved-profile", profile)
                return dict(power=a.snapshot.power, platform_profile=a.snapshot.controls.get("platform-profile"))
            return self.jobs.add("set-power-profile", lambda ok, fail: self.work(change, ok, fail, selected))
        if method == "PUT" and path == "/v1/utility/modifier-override":
            fields(body, ("enabled", "interactive"), ("enabled",))
            enabled, interactive = boolean(body, "enabled"), boolean(body, "interactive")
            if enabled:
                self.require_control("fn-lock")
            return self.jobs.add("modifier-override", lambda ok, fail: a.change_modifier_override(enabled, ok, fail, interactive))
        if method in ("PATCH", "PUT") and path in ("/v1/preferences", "/v1/automation"):
            if method == "PUT" and path == "/v1/preferences":
                raise ApiError(405, "method_not_allowed", "Use PATCH for preferences")
            if method == "PATCH" and path == "/v1/automation":
                raise ApiError(405, "method_not_allowed", "Use PUT for automation")
            variants = self.validate_preferences(body, AUTOMATION_KEYS if path.endswith("automation") else None)
            return self.jobs.add("set-preferences", lambda ok, fail: ok(self.apply_preferences(variants)))
        if method == "POST" and path == "/v1/preferences/reset":
            fields(body, ("keep_api", "interactive"))
            keep_api, interactive = boolean(body, "keep_api"), boolean(body, "interactive")
            def start(ok, fail):
                def reset(_=None):
                    for key in a.settings.props.settings_schema.list_keys():
                        if keep_api and key in ("api-enabled", "api-port"):
                            continue
                        a.settings.reset(key)
                    ok(self.preferences())
                if a.modifier_override_active or a.modifier_override_busy:
                    a.change_modifier_override(False, reset, fail, interactive)
                else:
                    reset()
            return self.jobs.add("reset-preferences", start)
        if method == "POST" and path == "/v1/admin/unlock":
            fields(body, ("interactive",))
            interactive = boolean(body, "interactive")
            return self.jobs.add("unlock-admin", lambda ok, fail: a.request_admin_access(lambda _: ok(self.admin()), fail, interactive))
        if method == "POST" and path == "/v1/displays/changes":
            fields(body, ("connector", "mode_id"), ("connector", "mode_id"))
            connector, mode = string(body, "connector"), string(body, "mode_id")
            if a.display_revert or a.display_pending:
                raise ApiError(409, "display_busy", "Confirm or revert the current display change first")
            return self.jobs.add("change-display", lambda ok, fail: a.change_display(connector, mode, None, present_dialog=False, applied=ok, on_error=fail))
        if method == "POST" and len(parts) == 5 and parts[:3] == ["v1", "displays", "changes"] and parts[4] in ("confirm", "revert"):
            fields(body, ())
            def start(ok, fail):
                if not a.display_revert or parts[3] != a.display_change_id:
                    raise ApiError(409, "display_change_expired", "This display change has expired or is no longer pending")
                if parts[4] == "confirm":
                    a.confirm_display(ok)
                else:
                    a.revert_display(ok, fail)
            return self.jobs.add("confirm-display" if parts[4] == "confirm" else "revert-display", start)
        if method == "DELETE" and path == "/v1/logs":
            fields(body, ())
            return self.jobs.add("clear-logs", lambda ok, fail: (a.log.events.clear(), ok(dict(events=[]))))
        if method == "POST" and path == "/v1/ui/window":
            fields(body, ("action", "page"), ("action",))
            action = string(body, "action")
            if action not in ("show", "hide", "navigate"):
                raise ApiError(400, "invalid_value", "action must be show, hide or navigate")
            page = body.get("page")
            if action == "navigate" and page is None:
                raise ApiError(400, "invalid_value", "navigate requires a page")
            if page is not None and (not isinstance(page, str) or page not in dict(PAGES)):
                raise ApiError(400, "invalid_value", "Unknown page")
            if page in ADVANCED and not a.settings.get_boolean("advanced-mode"):
                raise ApiError(409, "page_hidden", "Enable advanced-mode to show this page")
            def start(ok, fail):
                if action == "hide":
                    if page is not None:
                        raise ApiError(400, "invalid_fields", "hide does not accept a page")
                    if a.window:
                        a.window.close()
                else:
                    a.activate()
                    if page:
                        a.window.navigate(page)
                ok(self.ui())
            return self.jobs.add("window-action", start)
        if method == "GET" and path == "/v1/ui/search":
            if set(query) != {"q"} or len(query["q"]) != 1 or len(query["q"][0]) > 128:
                raise ApiError(400, "invalid_query", "Use one q parameter of at most 128 characters")
            needle = query["q"][0].casefold().strip()
            results = []
            for key, title in PAGES:
                if needle in (key + " " + title).casefold():
                    results.append(dict(kind="page", key=key, title=title))
            for key, pref in self.preferences().items():
                if needle in (key + " " + (pref["description"] or "")).casefold():
                    results.append(dict(kind="preference", key=key, **pref))
            for key, control in self.controls().items():
                if needle in (key + " " + control["title"]).casefold():
                    results.append(dict(kind="control", **control))
            return 200, dict(results=results), {}
        if method == "POST" and path == "/v1/application/quit":
            fields(body, ())
            def start(ok, fail):
                ok(dict(quitting=True))
                GLib.timeout_add(250, lambda: (a.quit_app(), GLib.SOURCE_REMOVE)[1])
            return self.jobs.add("quit-application", start)
        from .schema import ROUTES, match_route
        matches = [r for r in ROUTES if match_route(r[1], path)]
        if matches:
            raise ApiError(405, "method_not_allowed", "Supported methods: " + ", ".join(sorted({r[0] for r in matches})))
        raise ApiError(404, "endpoint_not_found", "Unknown endpoint; see /docs")
