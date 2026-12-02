import os
from pathlib import Path
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_ID, APP_NAME
from .async_utils import Worker
from .automation import Automation, Rules
from .diagnostics import EventLog, export
from .hardware.controls import (disconnect_controls, helper_available, modifier_override_status, restore_control,
                                set_control, set_media_fn_lock, set_modifier_override, unlock_controls)
from .hardware.discovery import discover
from .hardware.model import Hardware, Snapshot
from .hardware.monitor import Reader
from .integrations.display import DisplayService
from .integrations.power import PowerService
from .integrations.media import MediaService
from .settings import load_settings, set_autostart


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option("background", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Start quietly for enabled automation", None)
        self.add_main_option("api", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Enable the local HTTP API and start quietly", None)
        self.add_main_option("api-port", 0, GLib.OptionFlags.NONE, GLib.OptionArg.INT, "Local HTTP API port (1024–65535)", "PORT")
        self.window = None
        self.hardware = Hardware()
        self.snapshot = Snapshot()
        self.reader = None
        self.helper_available = False
        self.admin_authorization_started = False
        self.admin_unlock_busy = False
        self.admin_unlocked = False
        self.modifier_override_active = False
        self.modifier_override_busy = False
        self.modifier_override_error = ""
        self.modifier_override_revision = 0
        self.settings = load_settings()
        self.worker = Worker()
        self.actions = Worker()
        self.media_worker = Worker()
        self.media_service = MediaService()
        self.media_timer = 0
        self.media_poll_busy = False
        self.media_fullscreen = False
        self.auto_fn_lock_requested = False
        self.auto_fn_lock_active = False
        self.auto_fn_lock_busy = False
        self.auto_fn_lock_error = ""
        self.auto_fn_lock_retry_at = 0
        self.media_detection_error = ""
        self.power_service = PowerService()
        self.display_service = DisplayService()
        self.automation = Automation()
        self.log = EventLog()
        self.poll_source = 0
        self.poll_busy = False
        self.held = False
        self.discovery_started = False
        self.service_read_at = 0
        self.display_read_at = 0
        self.display_revert = None
        self.display_timer = 0
        self.display_dialog = None
        self.display_pending = False
        self.display_holding = False
        self.quit_requested = False
        self.api_server = None
        self.api_backend = None
        self.api_error = ""
        self.discovery_waiters = []
        self.admin_waiters = []
        self.display_change_id = None
        self.display_deadline = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        GLib.set_application_name(APP_NAME)
        # The graphical process never accepts root privileges.
        if os.geteuid() == 0:
            raise RuntimeError("Run the graphical application as an ordinary user")
        from .ui.style import load_styles
        self.style_provider = load_styles(Gdk.Display.get_default())
        for name, callback in (("quit", self.quit_app), ("refresh", self.rediscover), ("export", self.export_report)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda a, p, cb=callback: cb())
            self.add_action(action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("app.refresh", ["<Control>r"])
        icons = Path(__file__).resolve().parent.parent / "data/icons"
        if icons.exists():
            Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(icons))
        self.settings.connect("changed", self.settings_changed)
        self.apply_appearance()
        self.update_hold()
        self.configure_api()
        self.configure_auto_fn_lock()

    def do_command_line(self, command_line):
        options = command_line.get_options_dict()
        if options.contains("api-port"):
            port = options.lookup_value("api-port", None).unpack()
            if not 1024 <= port <= 65535:
                command_line.printerr("API port must be between 1024 and 65535\n")
                return 2
            self.settings.set_uint("api-port", port)
        if options.contains("api"):
            self.settings.set_boolean("api-enabled", True)
            self.configure_api()
            if self.api_error:
                command_line.printerr(self.api_error + "\n")
                return 1
        if options.contains("background") or options.contains("api"):
            if self.settings.get_boolean("automation-enabled") or self.settings.get_boolean("fn-lock-modifier-override") or self.settings.get_boolean("auto-fn-lock") or self.settings.get_boolean("api-enabled"):
                self.rediscover()
            return 0
        self.activate()
        return 0

    def do_activate(self):
        if not self.window:
            from .ui.window import Window
            self.window = Window(self)
        self.window.present()
        if not self.reader:
            self.rediscover()
        elif not self.admin_authorization_started:
            self.request_admin_access()

    def apply_appearance(self):
        style = {"system": Adw.ColorScheme.DEFAULT, "light": Adw.ColorScheme.FORCE_LIGHT, "dark": Adw.ColorScheme.FORCE_DARK}
        self.get_style_manager().set_color_scheme(style[self.settings.get_string("appearance")])

    def settings_changed(self, settings, key):
        if key in ("api-enabled", "api-port"):
            # Respond to the current HTTP request before changing its listener.
            GLib.idle_add(self.configure_api)
            self.update_hold()
        if key == "appearance":
            self.apply_appearance()
        if key == "launch-on-login":
            enabled = settings.get_boolean(key)
            try:
                if enabled and not Path("/usr/bin/ideapad-control-center").exists():
                    raise RuntimeError("Install the RPM before enabling launch on login")
                set_autostart(enabled)
            except (OSError, RuntimeError) as error:
                if enabled:
                    settings.set_boolean(key, False)
                self.notify(str(error) if isinstance(error, RuntimeError) else "Could not update the login entry")
        if key == "automation-enabled":
            self.automation.reset()
            self.update_hold()
            if settings.get_boolean(key):
                self.notify("Automation enabled; rules continue while the window is closed")
        if key == "fn-lock-modifier-override":
            self.update_hold()
            enabled = settings.get_boolean(key)
            if not self.modifier_override_busy and enabled != self.modifier_override_active and self.admin_unlocked:
                self.change_modifier_override(enabled)
        if key == "auto-fn-lock":
            self.configure_auto_fn_lock()
        if key not in ("last-page", "saved-profile"):
            if self.window:
                self.window.update()
            self.schedule_poll(immediate=True)

    def update_hold(self):
        enabled = (self.settings.get_boolean("automation-enabled") or self.settings.get_boolean("fn-lock-modifier-override") or
                   self.modifier_override_active or self.settings.get_boolean("auto-fn-lock") or self.auto_fn_lock_busy or
                   self.auto_fn_lock_requested or self.settings.get_boolean("api-enabled"))
        if enabled and not self.held:
            self.hold()
            self.held = True
        elif not enabled and self.held:
            self.release()
            self.held = False

    def configure_auto_fn_lock(self):
        enabled = self.settings.get_boolean("auto-fn-lock")
        self.update_hold()
        if enabled or self.auto_fn_lock_requested or self.auto_fn_lock_busy:
            if not self.media_timer:
                self.media_timer = GLib.timeout_add_seconds(1, self.poll_media)
        if enabled:
            self.poll_media()
        else:
            self.media_fullscreen = False
            self.media_detection_error = ""
            self.media_worker.submit(self.media_service.close, lambda _: None)
            self.reconcile_auto_fn_lock()

    def poll_media(self):
        if not self.settings.get_boolean("auto-fn-lock"):
            self.reconcile_auto_fn_lock()
            if not self.auto_fn_lock_requested and not self.auto_fn_lock_busy:
                self.media_timer = 0
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE
        if self.media_poll_busy:
            return GLib.SOURCE_CONTINUE
        self.media_poll_busy = True
        def sampled(result):
            self.media_poll_busy = False
            if not self.settings.get_boolean("auto-fn-lock"):
                return
            self.media_fullscreen, self.media_detection_error = result
            self.reconcile_auto_fn_lock()
            if self.window:
                self.window.update()
        def failed(error):
            sampled((False, "Media detection is unavailable"))
        self.media_worker.submit(self.media_service.read, sampled, failed)
        return GLib.SOURCE_CONTINUE

    def reconcile_auto_fn_lock(self):
        desired = self.settings.get_boolean("auto-fn-lock") and self.media_fullscreen
        if self.auto_fn_lock_busy or desired == self.auto_fn_lock_requested or time.monotonic() < self.auto_fn_lock_retry_at:
            return
        if desired and not self.admin_unlocked:
            return
        self.auto_fn_lock_busy = True
        self.auto_fn_lock_error = ""
        self.update_hold()
        def changed(active):
            self.auto_fn_lock_busy = False
            self.auto_fn_lock_requested = desired
            self.auto_fn_lock_active = bool(active)
            self.update_hold()
            # Refresh only control state, without reading unrelated sensors.
            if self.reader:
                self.worker.submit(lambda: self.read_snapshot(set(), force=True),
                                   lambda snap: self.action_refreshed(snap, None))
            self.reconcile_auto_fn_lock()
            if self.window:
                self.window.update()
        def failed(error):
            self.auto_fn_lock_busy = False
            self.auto_fn_lock_error = str(error)
            # Do not repeatedly attempt a failed activation. A new media session
            # can retry; a failed restoration retains its hold and can be retried.
            if desired:
                self.auto_fn_lock_requested = True
            else:
                self.auto_fn_lock_retry_at = time.monotonic() + 30
            self.update_hold()
            self.action_failed(error, None, automatic=True)
            if self.window:
                self.window.update()
        self.actions.submit(lambda: set_media_fn_lock(desired), changed, failed)

    def configure_api(self):
        enabled = self.settings.get_boolean("api-enabled")
        port = self.settings.get_uint("api-port")
        if self.api_server and enabled and self.api_server.requested_port == port:
            return GLib.SOURCE_REMOVE
        if self.api_server:
            self.api_server.stop()
            self.api_server = None
        self.api_error = ""
        if enabled:
            from .api.backend import Backend
            from .api.server import LocalServer, MainThreadBridge
            if not self.api_backend:
                self.api_backend = Backend(self)
            try:
                self.api_server = LocalServer(MainThreadBridge(GLib.idle_add, self.api_backend.dispatch), port).start()
                self.log.add("api", "Local API listening on " + self.api_server.url)
            except (OSError, RuntimeError) as error:
                self.api_error = "Could not start the local API: port in use or private runtime directory unavailable"
                self.log.add("error", self.api_error)
                self.notify(self.api_error)
        if self.window:
            self.window.update()
        return GLib.SOURCE_REMOVE

    def open_api_docs(self):
        if self.api_server:
            Gio.AppInfo.launch_default_for_uri(self.api_server.url + "/docs", None)

    def rediscover(self, done_callback=None, error_callback=None):
        if done_callback or error_callback:
            self.discovery_waiters.append((done_callback, error_callback))
        if self.discovery_started:
            return
        self.discovery_started = True
        def work():
            hardware = discover()
            return hardware, Reader(hardware), helper_available()
        def done(result):
            self.hardware, self.reader, self.helper_available = result
            self.discovery_started = False
            self.service_read_at = self.display_read_at = 0
            self.log.add("discovery", "Hardware capability scan completed")
            if self.window:
                self.window.update()
                if not self.admin_authorization_started:
                    self.request_admin_access()
            self.schedule_poll(immediate=True)
            waiters, self.discovery_waiters = self.discovery_waiters, []
            for callback, _ in waiters:
                if callback:
                    callback(self.hardware.report())
        def failed(error):
            self.discovery_started = False
            self.notify("Hardware discovery failed; monitoring remains unavailable")
            waiters, self.discovery_waiters = self.discovery_waiters, []
            for _, callback in waiters:
                if callback:
                    callback(error)
        self.worker.submit(work, done, failed)

    def request_admin_access(self, done_callback=None, error_callback=None, interactive=True):
        if self.admin_unlocked:
            if done_callback:
                done_callback(True)
            return
        if not self.helper_available:
            if error_callback:
                error_callback(RuntimeError("Install the system helper before unlocking hardware controls"))
            return
        if done_callback or error_callback:
            self.admin_waiters.append((done_callback, error_callback))
        if self.admin_unlock_busy:
            return
        self.admin_authorization_started = True
        self.admin_unlock_busy = True
        if self.window:
            self.window.update()
        def unlocked(result):
            self.admin_unlock_busy = False
            self.admin_unlocked = bool(result)
            self.notify("Administrator access enabled until you quit the app")
            if self.window:
                self.window.update()
            if self.admin_unlocked and self.settings.get_boolean("fn-lock-modifier-override"):
                self.change_modifier_override(True)
            self.reconcile_auto_fn_lock()
            waiters, self.admin_waiters = self.admin_waiters, []
            for callback, _ in waiters:
                if callback:
                    callback(self.admin_unlocked)
        def failed(error):
            self.admin_unlock_busy = False
            self.admin_unlocked = False
            self.action_failed(error, None)
            if self.window:
                self.window.update()
            waiters, self.admin_waiters = self.admin_waiters, []
            for _, callback in waiters:
                if callback:
                    callback(error)
        self.actions.submit(lambda: unlock_controls(interactive), unlocked, failed)

    def categories(self):
        from .ui.window import CATEGORIES
        visible = bool(self.window and self.window.monitoring_visible())
        advanced = self.settings.get_boolean("advanced-mode")
        if advanced and visible:
            page = "search" if self.window.search_button.get_active() else self.window.current_page
            selected = set(CATEGORIES[page])
        elif visible and self.window.current_page == "battery" and not self.window.search_button.get_active():
            selected = {"battery-power"}
        elif advanced and self.window and self.settings.get_boolean("background-monitoring"):
            selected = {"cpu", "thermal", "battery"}
        else:
            selected = set()
        selected = {category for category in selected if self.settings.get_boolean(
            "monitor-" + ("battery" if category == "battery-power" else category))}
        if self.settings.get_boolean("automation-enabled"):
            selected.add("power-source")
        return selected, visible

    def schedule_poll(self, immediate=False):
        if self.poll_source:
            GLib.source_remove(self.poll_source)
            self.poll_source = 0
        if not self.reader or self.poll_busy:
            return
        selected, visible = self.categories()
        needs_service_state = visible and not self.window.search_button.get_active() and self.window.current_page not in ("about", "settings", "hardware", "utility")
        fn_lock = self.hardware.capabilities.get("fn-lock")
        needs_keyboard_state = visible and not self.window.search_button.get_active() and self.window.current_page == "utility" and bool(fn_lock and fn_lock.available)
        active = needs_service_state or needs_keyboard_state or bool(selected)
        if active:
            self.poll_source = GLib.idle_add(self.poll) if immediate else GLib.timeout_add_seconds(
                self.settings.get_uint("refresh-interval") if visible else 30, self.poll)

    def read_snapshot(self, categories, force=False, display_needed=False):
        override = self.modifier_override_active or self.settings.get_boolean("fn-lock-modifier-override")
        snapshot = self.reader.read(categories, force_controls=force or override)
        if override and self.admin_unlocked:
            revision = self.modifier_override_revision
            try:
                snapshot.utility = modifier_override_status()
                if snapshot.utility.get("paused") and snapshot.utility.get("logical_value") in ("0", "1"):
                    snapshot.controls["fn-lock"] = snapshot.utility["logical_value"]
            except RuntimeError as error:
                snapshot.utility = {"enabled": False, "error": str(error)}
            snapshot.utility["revision"] = revision
        now = time.monotonic()
        if force or now - self.service_read_at >= 15:
            snapshot.power = self.power_service.read()
            self.service_read_at = now
        else:
            snapshot.power = self.snapshot.power
        if display_needed and (force or now - self.display_read_at >= 30):
            snapshot.display = self.display_service.read()
            self.display_read_at = now
        else:
            snapshot.display = self.snapshot.display
        return snapshot

    def poll(self):
        self.poll_source = 0
        if self.poll_busy or not self.reader:
            return GLib.SOURCE_REMOVE
        categories, visible = self.categories()
        display_needed = bool(visible and self.window.current_page == "display") or self.settings.get_boolean("refresh-automation")
        self.poll_busy = True
        start = time.monotonic()
        def done(snapshot):
            self.accept_snapshot(snapshot)
            self.poll_busy = False
            if self.window:
                self.window.update()
            if self.settings.get_boolean("debug"):
                self.log.add("timing", f"Sensor sample completed in {(time.monotonic() - start) * 1000:.0f} ms")
            self.run_automation(snapshot)
            self.schedule_poll()
        def failed(error):
            self.poll_busy = False
            self.notify("A monitoring update failed; retrying at the next interval")
            self.schedule_poll()
        self.worker.submit(lambda: self.read_snapshot(categories, display_needed=display_needed), done, failed)
        return GLib.SOURCE_REMOVE

    def run_automation(self, snapshot):
        s = self.settings
        rules = Rules(s.get_boolean("automation-enabled"), s.get_string("battery-profile"), s.get_string("ac-profile"),
                      s.get_boolean("refresh-automation"), s.get_uint("battery-refresh"), s.get_uint("ac-refresh"),
                      s.get_boolean("apply-startup"), s.get_string("saved-profile"))
        for kind, value in self.automation.evaluate(snapshot.get("ac-online").value, rules, snapshot.power):
            if kind == "profile":
                self.perform(lambda v=value: self.power_service.set_profile(v, automatic=True), "Power source profile applied", automatic=True)
            elif not self.display_revert and not self.display_pending:
                self.perform(lambda v=value: self.display_service.set_rate(v), "Power source refresh rate applied", automatic=True)

    def perform(self, work, message, done=None, automatic=False, on_error=None):
        # Privileged authorization cannot block monitoring: actions have a separate worker.
        def finish(value):
            self.service_read_at = self.display_read_at = 0
            self.log.add("automation" if automatic else "control", message)
            self.notify(message, automatic=automatic)
            if self.reader:
                categories, _ = self.categories()
                self.worker.submit(lambda: self.read_snapshot(categories, force=True, display_needed=True),
                    lambda snap: self.action_refreshed(snap, done), lambda e: self.action_failed(e, done, automatic))
            elif done:
                done()
        def failed(error):
            self.action_failed(error, None if on_error else done, automatic)
            if on_error:
                on_error(error)
        self.actions.submit(work, finish, failed)

    def action_refreshed(self, snapshot, done):
        self.accept_snapshot(snapshot)
        if self.window:
            self.window.update()
        if done:
            done()

    def accept_snapshot(self, snapshot):
        self.snapshot = snapshot
        if snapshot.utility and not self.modifier_override_busy and snapshot.utility.get("revision", self.modifier_override_revision) == self.modifier_override_revision:
            self.modifier_override_active = snapshot.utility.get("enabled", False)
            self.modifier_override_error = snapshot.utility.get("error", "")
            self.update_hold()

    def action_failed(self, error, done, automatic=False):
        message = str(error) if isinstance(error, (RuntimeError, ValueError, PermissionError)) else "Operation failed or authorization was denied; check the system helper and supported interfaces"
        self.log.add("error", message)
        self.notify(message, automatic=automatic)
        if done:
            done()

    def change_profile(self, profile, done):
        def work():
            if self.power_service.read().get("available"):
                self.power_service.set_profile(profile)
            else:
                set_control("platform-profile", profile)
        def finished():
            if self.snapshot.power.get("active") == profile or self.snapshot.controls.get("platform-profile") == profile:
                if profile in ("power-saver", "balanced", "performance"):
                    self.settings.set_string("saved-profile", profile)
            done()
        self.perform(work, "Performance mode updated", finished)

    def change_control(self, key, value, done):
        self.perform(lambda: set_control(key, value), "Hardware setting updated", done)

    def change_modifier_override(self, enabled, done_callback=None, error_callback=None, interactive=True):
        if self.modifier_override_busy:
            if error_callback:
                error_callback(RuntimeError("A modifier shortcut change is already in progress"))
            return
        self.modifier_override_busy = True
        self.modifier_override_revision += 1
        self.modifier_override_error = ""
        if self.window:
            self.window.update()
        def changed(result):
            self.admin_unlocked = True
            self.modifier_override_active = bool(result)
            # Set the preference while busy so its change signal cannot resubmit.
            self.settings.set_boolean("fn-lock-modifier-override", bool(result))
            self.modifier_override_busy = False
            self.modifier_override_revision += 1
            self.snapshot.utility = {}
            self.update_hold()
            self.notify("Modifier shortcuts enabled; hold Ctrl, Shift or Alt before the function key" if result else "Modifier shortcuts disabled; Fn Lock restored")
            if self.window:
                self.window.update()
            self.schedule_poll(immediate=True)
            if done_callback:
                done_callback({"enabled": self.modifier_override_active})
        def failed(error):
            self.modifier_override_busy = False
            self.modifier_override_revision += 1
            self.modifier_override_error = str(error)
            self.action_failed(error, None)
            if self.window:
                self.window.update()
            if error_callback:
                error_callback(error)
        self.actions.submit(lambda: set_modifier_override(enabled, interactive), changed, failed)

    def restore_control(self, key):
        if key == "conservation" and self.hardware.capabilities.get("charge-type") and self.hardware.capabilities["charge-type"].available:
            key = "charge-type"
        self.perform(lambda: restore_control(key), "Original hardware setting restored")

    def change_display(self, connector, mode, done, present_dialog=True, applied=None, on_error=None):
        if self.display_revert or self.display_pending:
            if on_error:
                on_error(RuntimeError("A display change is already in progress"))
            if done:
                done()
            return
        self.display_pending = True
        self.hold()
        self.display_holding = True
        def changed(original):
            self.display_pending = False
            self.display_revert = (connector, original, done)
            import uuid
            self.display_change_id = uuid.uuid4().hex
            self.display_deadline = time.time() + 15
            if (present_dialog and not self.window) or self.quit_requested:
                if on_error:
                    on_error(RuntimeError("Display change cancelled because the window closed or the app is quitting"))
                self.revert_display()
                return
            self.display_timer = GLib.timeout_add(15000, self.revert_display)
            if applied:
                applied({"change_id": self.display_change_id, "connector": connector, "mode_id": mode, "previous_mode_id": original, "expires_at": self.display_deadline, "requires_confirmation": True})
            if not present_dialog:
                return
            self.display_dialog = Adw.AlertDialog(heading="Keep This Refresh Rate?", body="The previous refresh rate will be restored in 15 seconds unless you keep this change.")
            self.display_dialog.add_response("revert", "Revert")
            self.display_dialog.add_response("keep", "Keep")
            self.display_dialog.set_default_response("keep")
            self.display_dialog.set_close_response("revert")
            self.display_dialog.set_response_appearance("keep", Adw.ResponseAppearance.SUGGESTED)
            self.display_dialog.choose(self.window, None, self.display_choice)
        def failed(error):
            self.display_pending = False
            self.action_failed(error, lambda: self.finish_display(done))
            if on_error:
                on_error(error)
        self.actions.submit(lambda: self.display_service.set_mode(connector, mode), changed, failed)

    def finish_display(self, done):
        self.display_pending = False
        self.display_change_id = self.display_deadline = None
        if done:
            done()
        if self.display_holding:
            self.display_holding = False
            self.release()
        if self.quit_requested:
            self.quit()

    def display_choice(self, dialog, result):
        response = dialog.choose_finish(result)
        if not self.display_revert:
            return
        if response == "keep":
            self.confirm_display()
        else:
            self.revert_display()

    def confirm_display(self, finished=None):
        if not self.display_revert:
            return
        _, _, done = self.display_revert
        self.display_revert = None
        self.display_pending = True
        if self.display_timer:
            GLib.source_remove(self.display_timer)
            self.display_timer = 0
        if self.display_dialog:
            self.display_dialog.close()
            self.display_dialog = None
        def complete():
            self.finish_display(done)
            if finished:
                finished({"confirmed": True})
        self.perform(lambda: None, "Display refresh rate updated", complete)

    def revert_display(self, finished=None, on_error=None):
        if not self.display_revert:
            return GLib.SOURCE_REMOVE
        connector, mode, done = self.display_revert
        self.display_revert = None
        self.display_pending = True
        if self.display_timer:
            GLib.source_remove(self.display_timer)
            self.display_timer = 0
        if self.display_dialog:
            self.display_dialog.close()
            self.display_dialog = None
        def complete():
            self.finish_display(done)
            if finished:
                finished({"reverted": True})
        def failed(error):
            self.finish_display(done)
            if on_error:
                on_error(error)
        self.perform(lambda: self.display_service.set_mode(connector, mode), "Previous refresh rate restored", complete, on_error=failed)
        return GLib.SOURCE_REMOVE

    def notify(self, text, automatic=False):
        if self.window:
            self.window.toast(text)
        elif automatic and self.settings.get_boolean("notifications"):
            notification = Gio.Notification.new(APP_NAME)
            notification.set_body(text)
            self.send_notification("automation", notification)

    def save_file(self, title, name, writer):
        if not self.window:
            return
        dialog = Gtk.FileDialog(title=title, initial_name=name)
        def response(dialog, result):
            try:
                file = dialog.save_finish(result)
                path = file.get_path()
                if not path:
                    raise RuntimeError("Choose a local file for export")
            except GLib.Error:
                return
            except RuntimeError as error:
                self.notify(str(error))
                return
            self.actions.submit(lambda: writer(path), lambda _: self.notify("Export completed"), lambda e: self.notify("The export could not be written"))
        dialog.save(self.window, None, response)

    def export_report(self):
        hw, snapshot = self.hardware, self.snapshot
        self.save_file("Export Diagnostic Report", "ideapad-diagnostics.json", lambda path: export(path, hw, snapshot))

    def export_logs(self):
        self.save_file("Export Application Log", "ideapad-log.json", self.log.export)

    def reset_settings(self):
        if not self.window:
            return
        dialog = Adw.AlertDialog(heading="Restore Application Defaults?", body="Preferences and power source rules will be reset. Auto Fn Lock and modifier shortcuts will stop and restore temporary changes. Use Utility, Battery or Performance to restore other hardware settings.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("restore", "Restore Defaults")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        def chosen(dialog, result):
            if dialog.choose_finish(result) == "restore":
                for key in self.settings.props.settings_schema.list_keys():
                    self.settings.reset(key)
                self.notify("Application defaults restored")
        dialog.choose(self.window, None, chosen)

    def quit_app(self):
        if self.display_revert or self.display_pending or self.display_holding:
            self.quit_requested = True
            if self.display_revert:
                self.revert_display()
        else:
            self.quit()

    def do_shutdown(self):
        if self.api_server:
            self.api_server.stop()
            self.api_server = None
        if self.poll_source:
            GLib.source_remove(self.poll_source)
        if self.media_timer:
            GLib.source_remove(self.media_timer)
        self.media_worker.close(self.media_service.close)
        if self.admin_unlocked or self.modifier_override_busy:
            try:
                disconnect_controls()
            except GLib.Error:
                pass
        self.worker.close()
        self.actions.close()
        Adw.Application.do_shutdown(self)
