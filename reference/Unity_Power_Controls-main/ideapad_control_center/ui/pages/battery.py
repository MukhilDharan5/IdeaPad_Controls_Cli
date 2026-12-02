from ..widgets import Choices, ControlSwitch, Page


class BatteryPage(Page):
    def __init__(self, app):
        super().__init__(app, "Battery", "Charging, capacity and battery care")
        status = self.group("Battery status")
        self.value(status, "battery-percent", "Charge")
        self.value(status, "battery-status", "Charging status", advanced_only=False)
        self.value(status, "battery-power", "Battery power", "Power draw when discharging; charging power when plugged in", advanced_only=False)
        health = self.group("Battery health", "Capacity values are reported by the battery controller.")
        self.value(health, "battery-health", "Health", "Calculated: full charge capacity ÷ design capacity")
        self.value(health, "battery-design", "Design capacity")
        self.value(health, "battery-full", "Full charge capacity")
        self.value(health, "battery-cycles", "Charge cycles")
        charging = self.group("Battery care")
        self.conservation = ControlSwitch(app, "conservation", "Conservation mode", "Limit charging to the firmware's conservation threshold")
        self.control(charging, self.conservation.row)
        self.charge_type = Choices("Charging mode", "The kernel keeps rapid charge and conservation mutually exclusive", self.change_charge)
        self.control(charging, self.charge_type)
        self.pending = False
        self.button(charging, "Restore charging behavior", "Restore the original conservation setting saved in this session", "Restore", lambda *_: app.restore_control("conservation"))
        rules = self.group("Power source rules")
        self.button(rules, "Battery automation", "Choose profiles and panel refresh rates for battery and AC power", "Configure", lambda *_: app.window.navigate("automation"))

    def change_charge(self, value):
        self.pending = True
        self.charge_type.set_sensitive(False)
        self.app.change_control("charge-type", value, self.finished)

    def finished(self):
        self.pending = False
        self.update(self.app.hardware, self.app.snapshot)

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        self.conservation.sync(hw, snapshot)
        cap = hw.capabilities.get("charge-type")
        self.conservation.set_visible(not bool(cap and cap.available))
        if not self.pending:
            labels = {"Standard": "Standard", "Fast": "Rapid Charge", "Long_Life": "Conservation"}
            self.charge_type.sync([(c, labels[c]) for c in cap.choices] if cap and cap.available else [], snapshot.controls.get("charge-type"), self.app.helper_available)
            self.charge_type.set_subtitle("The kernel keeps rapid charge and conservation mutually exclusive" if self.app.helper_available else "Install the RPM system helper to change charging mode")
