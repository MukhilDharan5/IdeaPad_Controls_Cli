from ..widgets import Page


class HardwarePage(Page):
    def __init__(self, app):
        super().__init__(app, "Hardware", "Detected hardware and interface capabilities")
        device = self.group("System")
        for key, title in (("model", "Model"), ("product", "Machine type"), ("bios", "BIOS version"), ("kernel", "Kernel"), ("drivers", "Relevant loaded drivers")):
            self.value(device, key, title, metric=False)
        self.interfaces = self.group("Capabilities", "Availability means an interface was found and read. Hardware writes are not tested during discovery.")
        self.cap_rows = {}
        diagnostics = self.group("Diagnostics")
        self.button(diagnostics, "Export diagnostic report", "Includes capabilities and telemetry. Excludes device serials, account names and network information.", "Export…", lambda *_: app.export_report())
        self.button(diagnostics, "Refresh hardware discovery", "Rescan supported kernel interfaces", "Refresh", lambda *_: app.rediscover())
        self.info(diagnostics, "Independent of LenovoLegionLinux", "An installed Legion driver may expose a standard platform profile. Its private controls and EC sensors are not used.")

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        for key in ("model", "product", "bios", "kernel"):
            self.set_value(key, getattr(hw, key) or "Unavailable")
        self.set_value("drivers", ", ".join(hw.drivers) or "None detected")
        for key, cap in hw.capabilities.items():
            if key not in self.cap_rows:
                self.cap_rows[key] = self.value(self.interfaces, key, cap.title, metric=False)
            self.cap_rows[key].set_subtitle(cap.path if cap.available else cap.reason)
            self.set_value(key, "Available" if cap.available else "Unavailable", cap.reason)
