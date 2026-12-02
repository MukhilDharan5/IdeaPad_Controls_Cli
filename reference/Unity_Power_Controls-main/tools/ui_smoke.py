"""Live GTK validation. In-memory preferences, no hardware writes or auth prompts."""
import os
from pathlib import Path
import sys
import time
import traceback
from unittest.mock import patch

os.environ["GSETTINGS_BACKEND"] = "memory"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ideapad_control_center.app import Application
from ideapad_control_center.hardware.model import Capability, Hardware, Snapshot
from ideapad_control_center.ui.window import ADVANCED_PAGES, PAGES
from gi.repository import Adw, GLib, Gtk

app = Application()
app.set_application_id(app.get_application_id() + ".Validation" + str(os.getpid()))
app.settings.set_string("last-page", "overview")  # Migrate a saved page from the previous UI.
app.settings.set_boolean("automation-enabled", False)
app.settings.set_boolean("launch-on-login", False)
output = Path(__file__).resolve().parent.parent / "build/ui-validation"
output.mkdir(parents=True, exist_ok=True)
results = []
failures = []
started = time.monotonic()
stages = iter([(key, False, "light", 1020, 760) for key, *_ in PAGES if key not in ADVANCED_PAGES] +
              [("performance", False, "dark", 440, 760), ("battery", False, "light", 440, 760), ("settings", False, "dark", 440, 760), ("utility", False, "dark", 440, 760)] +
              [(key, True, "light", 1020, 760) for key, *_ in PAGES] +
              [("performance", True, "dark", 1020, 760), ("battery", True, "dark", 440, 760)])
current = None
stage_started = 0
paintable = None


def capture(name):
    from gi.repository import Graphene
    window = app.window
    snapshot = Gtk.Snapshot.new()
    width, height = window.get_width(), window.get_height()
    paintable.snapshot(snapshot, width, height)
    node = snapshot.to_node()
    if node is None:
        raise RuntimeError("Empty rendered window")
    bounds = Graphene.Rect()
    bounds.init(0, 0, width, height)
    texture = window.get_renderer().render_texture(node, bounds)
    texture.save_to_png(str(output / (name + ".png")))
    return width, height


def step():
    global current, stage_started
    try:
        if app.snapshot.timestamp == 0 or not app.admin_unlocked:
            app.window.present()
            if time.monotonic() - started > 15:
                raise RuntimeError(f"Telemetry or startup administrator access never arrived: timestamp={app.snapshot.timestamp}, admin={app.admin_unlocked}, helper={app.helper_available}, discovery={app.discovery_started}, poll={app.poll_busy}, visible={app.window.monitoring_visible()}")
            return GLib.SOURCE_CONTINUE
        if current:
            key, advanced, theme, width, height = current
            page = app.window.pages[key]
            if not app.window.monitoring_visible():
                app.window.present()
                return GLib.SOURCE_CONTINUE
            if width == 440 and not app.window.split.get_collapsed():
                app.window.set_default_size(width, height)
                if time.monotonic() - stage_started > 10:
                    raise RuntimeError(f"Narrow sidebar did not collapse: {key}, actual width {app.window.get_width()}")
                return GLib.SOURCE_CONTINUE
            if not page.get_mapped():
                raise RuntimeError(f"{key} is not mapped")
            size = capture(f"{key}-{'advanced' if advanced else 'basic'}-{theme}-{width}")
            results.append(dict(page=key, advanced=advanced, theme=theme, size=size, mapped=True))
        try:
            current = next(stages)
        except StopIteration:
            validate_search()
            print("UI VALIDATION:", results, flush=True)
            app.quit_app()
            return GLib.SOURCE_REMOVE
        key, advanced, theme, width, height = current
        app.settings.set_boolean("advanced-mode", advanced)
        app.settings.set_string("appearance", theme)
        app.window.navigate(key)
        app.window.set_default_size(width, height)
        stage_started = time.monotonic()
        return GLib.SOURCE_CONTINUE
    except Exception:
        failures.append(traceback.format_exc())
        print(failures[-1], flush=True)
        app.quit_app()
        return GLib.SOURCE_REMOVE


def validate_search():
    window = app.window
    app.settings.set_boolean("advanced-mode", False)
    assert "overview" not in window.pages
    assert window.search_button.get_ancestor(Adw.HeaderBar) is window.content_header
    battery = window.pages["battery"]
    assert battery.values["battery-power"][0].get_visible()
    assert battery.values["battery-status"][0].get_visible()
    assert not battery.values["battery-percent"][0].get_visible()
    assert not battery.values["battery-health"][0].get_visible()
    keyboard = window.pages["utility"].fn_lock
    assert keyboard.get_visible(), "Basic mode hides Fn Lock"
    for key, page in window.pages.items():
        assert window.sidebar_rows[key].get_visible() == (key not in ADVANCED_PAGES)
        for group in page.groups:
            for row, advanced_only in group.mode_rows:
                if advanced_only:
                    assert not row.get_visible(), f"Basic mode exposes information: {row.get_title()}"
            if not any(row.get_visible() for row, _ in group.mode_rows):
                assert not group.get_visible(), "Basic mode exposes an empty group"
    window.navigate("graphics")
    assert window.current_page != "graphics", "Basic mode opens an informational page"
    window.search_button.set_active(True)
    window.search_entry.set_text("current frequency")
    window.search_changed(window.search_entry)
    assert not window.search_rows, "Basic search exposes hidden readings"
    window.search_entry.set_text("power draw")
    window.search_changed(window.search_entry)
    assert any(row.target_key == "battery" for row in window.search_rows), "Basic search misses battery power"
    window.search_entry.set_text("fn lock")
    window.search_changed(window.search_entry)
    assert any(row.target_widget is keyboard.row for row in window.search_rows), "Basic search misses Fn Lock"
    window.search_entry.set_text("current frequency")
    window.search_changed(window.search_entry)
    toggle = window.pages["settings"].advanced_mode
    toggle.set_active(True)
    assert app.settings.get_boolean("advanced-mode")
    assert all(row.get_visible() for row in window.sidebar_rows.values())
    assert window.pages["performance"].values["cpu-frequency"][0].get_visible()
    assert any(row.target_key == "performance" for row in window.search_rows), "Advanced search misses readings"
    window.navigate("hardware")
    toggle.set_active(False)
    assert not app.settings.get_boolean("advanced-mode")
    assert window.current_page == "performance", "Disabling advanced mode leaves a hidden page selected"
    window.search_button.set_active(True)
    window.search_entry.set_text("charging mode")
    window.search_changed(window.search_entry)
    assert any(row.target_key == "battery" for row in window.search_rows), "Search misses charging control"
    row = next(row for row in window.search_rows if row.target_key == "battery")
    window.search_activated(window.search_list, row)
    assert window.current_page == "battery"
    window.search_button.set_active(True)
    window.search_entry.set_text("zzzzunfindable")
    window.search_changed(window.search_entry)
    assert not window.search_rows and window.search_status.get_visible()
    window.search_button.set_active(False)
    assert window.current_page == "battery"
    app.settings.set_boolean("advanced-mode", True)
    window.navigate("about")
    assert not app.poll_source, "About page schedules unnecessary polling"
    window.navigate("settings")
    assert not app.poll_source, "Settings page schedules unnecessary keyboard polling"
    window.navigate("utility")
    cap = app.hardware.capabilities.get("fn-lock")
    assert bool(app.poll_source) == bool(cap and cap.available), "Utility page does not respect keyboard state availability"
    validate_fn_lock()
    validate_auto_fn_lock()
    validate_modifier_override()
    validate_admin_access()
    window.navigate("battery")
    app.settings.set_boolean("advanced-mode", False)
    assert app.categories()[0] == {"battery-power"}, "Basic battery page does not sample power"
    window.navigate("performance")
    assert app.categories()[0] == set(), "Basic performance page samples hidden sensors"
    window.navigate("battery")
    app.settings.set_boolean("monitor-battery", False)
    assert not app.categories()[0], "Battery monitoring preference is ignored"
    app.settings.set_boolean("monitor-battery", True)
    app.settings.set_string("appearance", "dark")
    assert app.get_style_manager().get_color_scheme() == Adw.ColorScheme.FORCE_DARK
    window.set_visible(False)
    selected, visible = app.categories()
    assert not visible and not selected, "Hidden window continues monitoring"
    app.settings.set_boolean("monitor-battery", False)
    app.settings.set_boolean("automation-enabled", True)
    selected, visible = app.categories()
    assert selected == {"power-source"}, "Automation ignores disabled telemetry categories"
    app.settings.set_boolean("automation-enabled", False)
    print("PASS: default basic mode, basic battery power, Fn Lock, header search, advanced toggle, informational visibility, empty groups, navigation fallback, mode-aware search, appearance, hidden monitoring pause, independent power source sampling", flush=True)


def validate_fn_lock():
    page = app.window.pages["utility"]
    control = page.fn_lock
    original = app.hardware, app.snapshot, app.helper_available
    cap = Capability("fn-lock", "Fn Lock", True, choices=("0", "1"))
    try:
        app.hardware = Hardware(supported_model=True, capabilities={"fn-lock": cap})
        app.snapshot = Snapshot(controls={"fn-lock": "0"})
        app.helper_available = True
        with patch.object(app, "change_control") as change, patch.object(app, "restore_control") as restore:
            page.update(app.hardware, app.snapshot)
            assert control.get_sensitive() and not control.get_active()
            change.assert_not_called()  # State synchronization must never write.
            control.set_active(True)
            change.assert_called_once_with("fn-lock", "1", control.finished)
            assert control.busy and not control.get_sensitive()
            control.sync(app.hardware, app.snapshot)
            assert control.get_active(), "Polling overwrites a pending change"
            app.snapshot.controls["fn-lock"] = "1"
            change.call_args.args[2]()
            assert control.get_active() and control.get_sensitive() and not control.busy
            page.restore_fn_lock.emit("clicked")
            restore.assert_called_once_with("fn-lock")
            change.reset_mock()
            control.set_active(False)
            change.assert_called_once_with("fn-lock", "0", control.finished)
            change.call_args.args[2]()  # Failed/denied write leaves the sampled state intact.
            assert control.get_active() and control.get_sensitive(), "Denied change does not restore the displayed state"
            change.reset_mock()
            app.helper_available = False
            page.update(app.hardware, app.snapshot)
            assert not control.get_sensitive() and not page.restore_fn_lock.get_sensitive()
            app.helper_available = True
            app.snapshot.controls["fn-lock"] = None
            page.update(app.hardware, app.snapshot)
            assert not control.get_sensitive()
            assert "unreadable" in control.get_subtitle()
            app.hardware.capabilities["fn-lock"] = Capability("fn-lock", "Fn Lock", False, reason="Not exposed by this laptop")
            page.update(app.hardware, app.snapshot)
            assert not control.get_sensitive() and "Not exposed" in control.get_subtitle()
            change.assert_not_called()
    finally:
        app.hardware, app.snapshot, app.helper_available = original
        control.busy = False
        page.update(app.hardware, app.snapshot)
    print("PASS: Fn Lock state sync, both toggle directions, pending action, denied action, restore routing, missing helper and unavailable interface (fake writer; no hardware writes)", flush=True)


def validate_auto_fn_lock():
    page = app.window.pages["utility"]
    toggle = page.auto_fn_lock
    original = app.hardware, app.snapshot, app.helper_available, app.admin_unlocked
    assert not app.settings.get_boolean("auto-fn-lock"), "Auto Fn Lock must default off"
    try:
        app.hardware = Hardware(supported_model=True, capabilities={"fn-lock": Capability("fn-lock", "Fn Lock", True, choices=("0", "1"))})
        app.snapshot = Snapshot(controls={"fn-lock": "0"})
        app.helper_available = True
        app.admin_unlocked = False
        with patch.object(app.actions, "submit") as actions, patch.object(app.media_worker, "submit") as media, \
             patch.object(app.worker, "submit"), patch.object(app, "notify"):
            page.update(app.hardware, app.snapshot)
            assert toggle.get_visible() and toggle.get_sensitive() and not toggle.get_active()
            app.snapshot.controls["fn-lock"] = "1"
            page.update(app.hardware, app.snapshot)
            assert not toggle.get_visible(), "Auto Fn Lock should be offered when Fn Lock is off"
            app.snapshot.controls["fn-lock"] = "0"
            page.update(app.hardware, app.snapshot)
            toggle.set_active(True)
            assert app.settings.get_boolean("auto-fn-lock") and app.held
            media.call_args.args[1]((True, ""))
            actions.assert_not_called()  # Background startup never prompts.
            app.admin_unlocked = True
            app.reconcile_auto_fn_lock()
            assert app.auto_fn_lock_busy
            actions.call_args.args[1](True)
            assert app.auto_fn_lock_active and app.auto_fn_lock_requested
            app.snapshot.controls["fn-lock"] = "1"
            page.update(app.hardware, app.snapshot)
            assert toggle.get_visible() and toggle.get_active(), "Automatic On must not hide its toggle"
            app.poll_media()
            media.call_args.args[1]((False, ""))
            actions.call_args.args[1](False)
            assert not app.auto_fn_lock_active and not app.auto_fn_lock_requested
            # Leaving fullscreen while activation is in flight queues restoration.
            app.media_fullscreen = True
            app.reconcile_auto_fn_lock()
            app.media_fullscreen = False
            actions.call_args.args[1](True)
            assert app.auto_fn_lock_busy
            actions.call_args.args[1](False)
            assert not app.auto_fn_lock_active
            app.snapshot.controls["fn-lock"] = "0"
            page.update(app.hardware, app.snapshot)
            toggle.set_active(False)
            if app.media_timer:
                GLib.source_remove(app.media_timer)
            app.poll_media()  # Disabled polling releases its timer.
            assert not app.held
            app.helper_available = False
            page.update(app.hardware, app.snapshot)
            assert not toggle.get_sensitive()
    finally:
        if app.media_timer:
            GLib.source_remove(app.media_timer)
            app.media_timer = 0
        app.hardware, app.snapshot, app.helper_available, app.admin_unlocked = original
        app.settings.set_boolean("auto-fn-lock", False)
        app.auto_fn_lock_requested = app.auto_fn_lock_active = app.auto_fn_lock_busy = False
        app.media_fullscreen = app.media_poll_busy = False
        app.update_hold()
        page.update(app.hardware, app.snapshot)
    print("PASS: Auto Fn Lock visibility, saved opt-in, background hold, deferred authorization, fullscreen entry/exit and in-flight restoration (fake helper)", flush=True)


def validate_modifier_override():
    page = app.window.pages["utility"]
    toggle = page.modifier_override
    original = app.hardware, app.snapshot, app.helper_available
    assert not app.settings.get_boolean("fn-lock-modifier-override"), "Modifier override must default off"
    try:
        app.hardware = Hardware(supported_model=True, capabilities={"fn-lock": Capability("fn-lock", "Fn Lock", True, choices=("0", "1"))})
        app.snapshot = Snapshot(controls={"fn-lock": "1"})
        app.helper_available = True
        with patch.object(app.actions, "submit") as submit, patch.object(app, "notify"):
            page.update(app.hardware, app.snapshot)
            assert toggle.get_sensitive() and not toggle.get_active()
            submit.assert_not_called()
            toggle.set_active(True)
            assert app.modifier_override_busy and not toggle.get_sensitive() and toggle.get_active()
            submit.call_args.args[1](True)
            assert app.modifier_override_active and toggle.get_active() and toggle.get_sensitive()
            assert app.settings.get_boolean("fn-lock-modifier-override") and app.held
            assert submit.call_count == 1, "Saving preference duplicates helper request"
            stale = Snapshot(controls={"fn-lock": "1"}, utility={"enabled": False, "revision": app.modifier_override_revision - 1})
            app.accept_snapshot(stale)
            assert app.modifier_override_active, "Stale status overwrites a completed toggle"
            app.snapshot.utility = {"enabled": True, "paused": True, "logical_value": "1"}
            page.update(app.hardware, app.snapshot)
            assert page.fn_lock.get_active() and "temporarily off" in toggle.get_subtitle()
            toggle.set_active(False)
            submit.call_args.args[2](RuntimeError("Shortcut change was denied"))
            assert toggle.get_active() and app.modifier_override_active
            assert "denied" in toggle.get_subtitle()
            toggle.set_active(False)
            submit.call_args.args[1](False)
            assert not toggle.get_active() and not app.modifier_override_active
            assert not app.settings.get_boolean("fn-lock-modifier-override") and not app.held
            toggle.set_active(True)
            submit.call_args.args[2](RuntimeError("No readable keyboard"))
            assert not toggle.get_active() and "No readable keyboard" in toggle.get_subtitle()
            # Saved opt-in is applied after the one launch authorization.
            app.modifier_override_busy = True
            app.settings.set_boolean("fn-lock-modifier-override", True)
            app.modifier_override_busy = False
            app.admin_unlocked = False
            app.request_admin_access()
            submit.call_args.args[1](True)
            assert app.modifier_override_busy
            submit.call_args.args[1](True)
            assert app.modifier_override_active
            # Resetting the preference stops the listener too.
            app.settings.reset("fn-lock-modifier-override")
            assert app.modifier_override_busy
            submit.call_args.args[1](False)
            assert not app.modifier_override_active and not app.held
            app.helper_available = False
            page.update(app.hardware, app.snapshot)
            assert not toggle.get_sensitive()
            app.helper_available = True
            app.hardware.capabilities["fn-lock"] = Capability("fn-lock", "Fn Lock", False, reason="Not supported")
            page.update(app.hardware, app.snapshot)
            assert not toggle.get_sensitive()
    finally:
        app.hardware, app.snapshot, app.helper_available = original
        app.modifier_override_active = app.modifier_override_busy = False
        app.modifier_override_error = ""
        app.settings.set_boolean("fn-lock-modifier-override", False)
        app.update_hold()
        page.update(app.hardware, app.snapshot)
    print("PASS: Utility modifier toggle, default off, pending/denied actions, saved opt-in, reset cleanup, background lifetime, logical Fn state and stale status protection (fake helper)", flush=True)


def validate_admin_access():
    button = app.window.pages["settings"].admin_access
    original = app.admin_unlocked, app.admin_unlock_busy, app.admin_authorization_started, app.helper_available
    try:
        app.admin_unlocked = app.admin_unlock_busy = app.admin_authorization_started = False
        app.helper_available = True
        with patch.object(app.actions, "submit") as submit, patch.object(app, "notify"):
            app.request_admin_access()
            assert app.admin_unlock_busy and not button.get_sensitive()
            assert button.get_label() == "Unlocking…"
            app.request_admin_access()
            assert submit.call_count == 1, "Unlock request is duplicated while pending"
            submit.call_args.args[1](True)
            assert app.admin_unlocked and not app.admin_unlock_busy
            assert button.get_label() == "Enabled" and not button.get_sensitive()
            app.request_admin_access()
            assert submit.call_count == 1, "Unlocked session prompts again"
            app.admin_unlocked = False
            app.request_admin_access()
            submit.call_args.args[2](RuntimeError("Authorization was cancelled"))
            assert not app.admin_unlocked and not app.admin_unlock_busy
            assert button.get_label() == "Unlock" and button.get_sensitive()
            button.emit("clicked")
            assert submit.call_count == 3, "Cancelled unlock cannot be retried"
    finally:
        app.admin_unlocked, app.admin_unlock_busy, app.admin_authorization_started, app.helper_available = original
        app.window.update()
    print("PASS: startup admin access, single pending unlock, no repeated unlock, cancelled authorization and manual retry (fake authorization)", flush=True)


def activated(*_):
    global paintable
    assert not app.settings.get_boolean("advanced-mode"), "Advanced mode is enabled by default"
    assert app.window.current_page == "performance", "Old Overview preference is not migrated"
    assert app.settings.get_string("last-page") == "performance"
    app.settings.set_boolean("remember-page", False)
    # Keep frame timing deterministic when GNOME resizes the adaptive window.
    Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
    paintable = Gtk.WidgetPaintable.new(app.window)
    GLib.timeout_add(1500, step)


app.connect_after("activate", activated)
with patch("ideapad_control_center.app.unlock_controls", return_value=True) as unlock, \
     patch("ideapad_control_center.app.set_media_fn_lock", side_effect=AssertionError("Unexpected hardware request")), \
     patch("ideapad_control_center.app.set_modifier_override", side_effect=AssertionError("Unexpected hardware request")), \
     patch("ideapad_control_center.app.modifier_override_status", side_effect=lambda: {"enabled": app.modifier_override_active, "paused": False, "logical_value": "", "error": ""}):
    status = app.run([sys.argv[0]])
    if unlock.call_count != 1:
        failures.append(f"Expected one startup admin unlock, got {unlock.call_count}")
raise SystemExit(1 if failures or not results else status)
