from ..widgets import Choices, Page, setting_switch

PROFILES = [("none", "Keep current profile"), ("power-saver", "Quiet"), ("balanced", "Balanced"), ("performance", "Performance")]


class AutomationPage(Page):
    def __init__(self, app):
        super().__init__(app, "Automation", "Optional rules for changes in power source")
        master = self.group("Automation")
        setting_switch(master, app.settings, "automation-enabled", "Enable automation", "Keep the application running while power source rules are enabled")
        self.value(master, "automation-status", "Status", metric=False)
        profiles = self.group("Performance rules", "Rules run once per power source change and respect active profile holds. Manual selections are not repeatedly overwritten.")
        self.battery = Choices("On battery", "Power mode when AC power is disconnected", lambda p: app.settings.set_string("battery-profile", p))
        self.ac = Choices("On AC power", "Power mode when AC power is connected", lambda p: app.settings.set_string("ac-profile", p))
        self.control(profiles, self.battery)
        self.control(profiles, self.ac)
        startup = self.group("Startup")
        setting_switch(startup, app.settings, "apply-startup", "Apply preferences at startup", "Restore the last explicitly selected profile, or the power source rule")
        setting_switch(startup, app.settings, "launch-on-login", "Launch on login", "Start quietly; installed application required")
        self.value(startup, "saved-profile", "Saved profile", metric=False)
        display = self.group("Display rules")
        self.button(display, "Refresh rate preferences", "Choose supported rates for the built-in panel", "Configure", lambda *_: app.window.navigate("display"))
        self.info(display, "Cooperating with the system", "Profile rules pause when a profile is held, a conflicting service is detected, or the service manages battery-aware profiles. Direct sysfs writes are never automated.")

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        supported = set(snapshot.power.get("profiles", []))
        options = [(k, v if k == "none" or k in supported else v + " — unavailable") for k, v in PROFILES]
        self.battery.sync(options, self.app.settings.get_string("battery-profile"))
        self.ac.sync(options, self.app.settings.get_string("ac-profile"))
        enabled = self.app.settings.get_boolean("automation-enabled")
        blocked = snapshot.power.get("holds") or snapshot.power.get("conflicts") or snapshot.power.get("battery_aware")
        self.set_value("automation-status", "Disabled" if not enabled else "Profile rules paused by system service" if blocked else "Waiting for a power source change")
        self.set_value("saved-profile", self.app.settings.get_string("saved-profile").replace("-", " ").title() or "None")
