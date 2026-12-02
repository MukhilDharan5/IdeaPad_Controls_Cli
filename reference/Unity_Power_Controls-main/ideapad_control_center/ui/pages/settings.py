from gi.repository import Adw, Gtk

from ..widgets import Choices, Page, setting_switch


class SettingsPage(Page):
    def __init__(self, app):
        super().__init__(app, "Settings", "Appearance and application behavior")
        access = self.group("Administrator access")
        self.admin_access = self.button(access, "Hardware controls", "Authenticate once to enable hardware changes for this app session", "Unlock", lambda *_: app.request_admin_access())
        interface = self.group("Interface", "Basic mode shows controls and battery power.")
        self.advanced_mode = setting_switch(interface, app.settings, "advanced-mode", "Advanced mode", "Show hardware information, sensor readings and diagnostics")
        appearance = self.group("Appearance")
        self.appearance = Choices("Style", "Follow the system preference or choose an appearance", lambda v: app.settings.set_string("appearance", v))
        self.control(appearance, self.appearance)
        monitoring = self.group("Monitoring", "Only sensors relevant to the visible page are sampled. Suspended GPUs are always skipped.", advanced_only=True)
        interval = Adw.SpinRow(title="Refresh interval", subtitle="Seconds between visible sensor updates", adjustment=Gtk.Adjustment(lower=3, upper=60, step_increment=1, page_increment=5))
        interval.set_value(app.settings.get_uint("refresh-interval"))
        interval.connect("notify::value", lambda row, _: app.settings.set_uint("refresh-interval", int(row.get_value())))
        self.interval = interval
        self.control(monitoring, interval)
        setting_switch(monitoring, app.settings, "background-monitoring", "Monitor while minimized", "Use a slower 30-second interval while the window is minimized")
        for key, title in (("cpu", "CPU"), ("gpu", "Graphics"), ("battery", "Battery"), ("thermal", "Thermal")):
            setting_switch(monitoring, app.settings, "monitor-" + key, title)
        behavior = self.group("Behavior")
        setting_switch(behavior, app.settings, "launch-on-login", "Launch on login", "Start quietly; installed application required")
        setting_switch(behavior, app.settings, "remember-page", "Remember last page")
        setting_switch(behavior, app.settings, "automation-enabled", "Enable automation", "Power source rules may continue after the window closes")
        setting_switch(behavior, app.settings, "notifications", "Show notifications", "Notify when an automation rule succeeds or needs attention")
        api = self.group("Local API", "Access all controls and monitoring from scripts and other apps. Requests require your private access token.")
        setting_switch(api, app.settings, "api-enabled", "Enable HTTP API", "Listen on 127.0.0.1 and continue while the window is closed")
        self.api_port = Adw.SpinRow(title="API port", subtitle="Changing the port restarts the API and rotates its token", adjustment=Gtk.Adjustment(lower=1024, upper=65535, step_increment=1, page_increment=10))
        self.api_port.set_value(app.settings.get_uint("api-port"))
        self.api_port.connect("notify::value", lambda row, _: app.settings.set_uint("api-port", int(row.get_value())))
        self.control(api, self.api_port)
        self.api_docs = self.button(api, "API documentation", "Enable the API to open its documentation and request explorer", "Open", lambda *_: app.open_api_docs())
        advanced = self.group("Diagnostics", advanced_only=True)
        self.button(advanced, "Hardware diagnostics", "Review available and unsupported controls", "Open", lambda *_: app.window.navigate("hardware"))
        self.button(advanced, "Export logs", "Export a bounded operational log with no personal data", "Export…", lambda *_: app.export_logs())
        setting_switch(advanced, app.settings, "debug", "Debug mode", "Record polling timing in the operational log")
        reset = self.group("Restore")
        self.button(reset, "Restore application defaults", "Reset preferences and disable automation; hardware settings are restored separately", "Restore…", lambda *_: app.reset_settings())

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        self.admin_access.set_label("Unlocking…" if self.app.admin_unlock_busy else "Enabled" if self.app.admin_unlocked else "Unlock")
        self.admin_access.set_sensitive(self.app.helper_available and not self.app.admin_unlock_busy and not self.app.admin_unlocked)
        self.admin_access.get_ancestor(Adw.ActionRow).set_subtitle(
            "Administrator access is enabled until you quit the app" if self.app.admin_unlocked else
            "Install the RPM system helper to enable hardware changes" if not self.app.helper_available else
            "Authenticate once to enable hardware changes for this app session")
        self.appearance.sync([("system", "Follow System"), ("light", "Light"), ("dark", "Dark")], self.app.settings.get_string("appearance"))
        self.interval.set_value(self.app.settings.get_uint("refresh-interval"))
        self.api_port.set_value(self.app.settings.get_uint("api-port"))
        self.api_docs.set_sensitive(bool(self.app.api_server))
        self.api_docs.get_ancestor(Adw.ActionRow).set_subtitle(
            self.app.api_server.url + "/docs" if self.app.api_server else self.app.api_error or "Enable the API to open its documentation and request explorer")
