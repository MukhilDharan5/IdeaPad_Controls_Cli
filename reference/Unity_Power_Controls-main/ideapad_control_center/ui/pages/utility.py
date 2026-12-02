from gi.repository import Adw

from ..widgets import ControlSwitch, Page


class UtilityPage(Page):
    def __init__(self, app):
        super().__init__(app, "Utility", "Keyboard shortcuts and everyday controls")
        keyboard = self.group("Keyboard")
        self.fn_lock = ControlSwitch(app, "fn-lock", "Fn Lock", "Switch between function keys and media shortcuts; same as Fn + Esc")
        self.control(keyboard, self.fn_lock.row)
        self.auto_fn_lock = Adw.SwitchRow(title="Auto Fn Lock")
        self.control(keyboard, self.auto_fn_lock)
        self.auto_fn_lock.connect("notify::active", self.auto_changed)
        self.restore_fn_lock = self.button(keyboard, "Restore Fn Lock", "Restore the setting saved before this application changed it", "Restore", lambda *_: app.restore_control("fn-lock"))
        self.fn_lock.connect("notify::sensitive", lambda row, _: self.restore_fn_lock.set_sensitive(row.get_sensitive()))
        shortcuts = self.group("Function key shortcuts", "Works in other apps and with this window closed. Choose Quit to stop. Hold the modifier before pressing a function key, such as Alt + F4.")
        self.modifier_override = Adw.SwitchRow(title="Use function keys with modifiers")
        self.control(shortcuts, self.modifier_override)
        self.syncing = False
        self.modifier_override.connect("notify::active", self.changed)

    def changed(self, row, *_):
        if not self.syncing and row.get_sensitive() and not self.app.modifier_override_busy:
            self.app.change_modifier_override(row.get_active())

    def auto_changed(self, row, *_):
        if not self.syncing and row.get_sensitive():
            self.app.settings.set_boolean("auto-fn-lock", row.get_active())

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        self.fn_lock.sync(hw, snapshot)
        self.restore_fn_lock.set_sensitive(self.fn_lock.get_sensitive())
        cap = hw.capabilities.get("fn-lock")
        available = bool(cap and cap.available and hw.supported_model and self.app.helper_available)
        self.syncing = True
        try:
            auto_enabled = self.app.settings.get_boolean("auto-fn-lock")
            auto_error = self.app.auto_fn_lock_error or self.app.media_detection_error
            self.auto_fn_lock.set_visible(snapshot.controls.get("fn-lock") == "0" or auto_enabled or bool(auto_error))
            self.auto_fn_lock.set_active(auto_enabled)
            self.auto_fn_lock.set_sensitive(auto_enabled or (available and snapshot.controls.get("fn-lock") == "0"))
            self.auto_fn_lock.set_subtitle(
                "Updating Fn Lock…" if self.app.auto_fn_lock_busy else
                auto_error if auto_error else
                "Unlock administrator access in Settings to resume Auto Fn Lock" if auto_enabled and not self.app.admin_unlocked else
                "Fn Lock is on for fullscreen media; it will turn off when you leave fullscreen" if self.app.auto_fn_lock_active else
                "Turn Fn Lock on for fullscreen videos and off when you leave; continues with this window closed")
            if not self.app.modifier_override_busy:
                self.modifier_override.set_active(self.app.modifier_override_active)
            self.modifier_override.set_sensitive(not self.app.modifier_override_busy and not self.app.admin_unlock_busy and
                (available or self.app.modifier_override_active))
            self.modifier_override.set_subtitle(
                "Updating modifier shortcuts…" if self.app.modifier_override_busy else
                "Waiting for administrator authorization" if self.app.admin_unlock_busy else
                self.app.modifier_override_error if self.app.modifier_override_error else
                "Install the RPM system helper to enable modifier shortcuts" if not self.app.helper_available else
                cap.reason if cap and not cap.available else
                "Hardware detection in progress" if not cap else
                "Fn Lock is temporarily off while a modifier is held" if snapshot.utility.get("paused") else
                "Temporarily disable Fn Lock while Ctrl, Shift or Alt is held; restore it on release")
        finally:
            self.syncing = False
