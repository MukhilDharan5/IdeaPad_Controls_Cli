from ..widgets import Choices, Page, setting_switch


class DisplayPage(Page):
    def __init__(self, app):
        super().__init__(app, "Display", "Panel refresh rate and power source preferences")
        panel = self.group("Built-in display", "Only refresh rates at the current resolution are offered.")
        self.value(panel, "resolution", "Resolution", metric=False)
        self.value(panel, "scale", "Scale", metric=False)
        self.value(panel, "backend", "Display service", metric=False)
        self.rates = Choices("Refresh rate", "Changes are reverted unless you confirm them within 15 seconds", self.change_mode)
        self.control(panel, self.rates)
        rules = self.group("Refresh rate preferences")
        self.battery = Choices("On battery", "Applied on power source changes when automation is enabled", lambda r: app.settings.set_uint("battery-refresh", r))
        self.ac = Choices("On AC power", "Applied on power source changes when automation is enabled", lambda r: app.settings.set_uint("ac-refresh", r))
        self.control(rules, self.battery)
        self.control(rules, self.ac)
        setting_switch(rules, app.settings, "refresh-automation", "Automatic refresh rate", "Also enable automation to run power source rules")
        self.info(rules, "Wayland integration", "Plasma uses KScreen. GNOME uses Mutter's display configuration service. Complex GNOME layouts are managed in GNOME Settings.")
        self.output = None
        self.pending = False

    def change_mode(self, mode):
        if self.output:
            self.pending = True
            self.rates.set_sensitive(False)
            self.app.change_display(self.output["name"], mode, self.finished)

    def finished(self):
        self.pending = False
        self.update(self.app.hardware, self.app.snapshot)

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        display = snapshot.display
        self.output = next((o for o in display.get("outputs", []) if o["builtin"]), None)
        self.set_value("backend", display.get("backend", display.get("reason", "Unavailable")))
        modes = self.output["modes"] if self.output else []
        if self.output:
            current = self.output["current"]
            self.set_value("resolution", f"{current['width']} × {current['height']}")
            self.set_value("scale", f"{self.output['scale'] * 100:g}%")
        if not self.pending:
            self.rates.sync([(m["id"], f"{m['rate']:.2f} Hz") for m in modes],
                            self.output["current"]["id"] if self.output else None,
                            enabled=bool(self.output) and display.get("writable", True) and not self.app.display_pending and not self.app.display_revert)
        saved_rates = [(0, "Keep current rate")] + [(r, f"{r} Hz") for r in sorted({round(m["rate"]) for m in modes})]
        for row, key in ((self.battery, "battery-refresh"), (self.ac, "ac-refresh")):
            selected = self.app.settings.get_uint(key)
            items = list(saved_rates)
            if selected and selected not in [r for r, _ in items]:
                items.append((selected, f"{selected} Hz — currently unavailable"))
            row.sync(items, selected, bool(modes))
