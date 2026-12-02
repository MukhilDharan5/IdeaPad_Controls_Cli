from ...integrations.power import LABELS
from ..widgets import Choices, ControlSwitch, Page


class PerformancePage(Page):
    def __init__(self, app):
        super().__init__(app, "Performance", "Balance performance, temperature and battery life")
        profiles = self.group("Power mode", "Uses Fedora's system power-profile service when available.")
        self.profiles = Choices("Performance mode", "Quiet reduces power use; Performance favors speed", self.change_profile)
        self.control(profiles, self.profiles)
        self.value(profiles, "manager", "Managed by", metric=False)
        self.value(profiles, "platform", "Kernel platform profile", metric=False)
        self.value(profiles, "limits", "Profile status", metric=False)
        processor = self.group("Processor")
        self.boost = ControlSwitch(app, "cpu-boost", "CPU boost", "Allow the CPU to run above its base frequency")
        self.control(processor, self.boost.row)
        self.value(processor, "cpu-frequency", "Current frequency", "First CPU frequency policy")
        self.value(processor, "cpu-power", "Package power", "Shown only when a CPU power sensor is exposed")
        self.value(processor, "cpu-driver", "Scaling driver")
        self.value(processor, "cpu-governor", "Governor")
        self.value(processor, "cpu-epp", "Energy preference", "Read-only: managed by the system power service")
        restore = self.group("Restore")
        self.button(restore, "Restore CPU boost", "Restore the value saved before this application changed it", "Restore", lambda *_: app.restore_control("cpu-boost"))
        self.info(restore, "Fn + Q", "The laptop keyboard can also cycle firmware performance modes.")
        self.pending = False

    def change_profile(self, profile):
        self.pending = True
        self.profiles.set_sensitive(False)
        self.app.change_profile(profile, self.finished)

    def finished(self):
        self.pending = False
        self.update(self.app.hardware, self.app.snapshot)

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        power = snapshot.power
        if not self.pending:
            available = power.get("available", False)
            cap = hw.capabilities.get("platform-profile")
            choices = power.get("profiles", []) if available else cap.choices if cap else []
            selected = power.get("active") if available else snapshot.controls.get("platform-profile")
            enabled = available or bool(cap and cap.available and hw.supported_model and self.app.helper_available and not power.get("conflicts"))
            self.profiles.sync([(p, LABELS.get(p, p.replace("-", " ").title())) for p in choices], selected, enabled)
        self.boost.sync(hw, snapshot)
        self.set_value("manager", power.get("driver", power.get("reason", "Unavailable")))
        self.set_value("platform", snapshot.controls.get("platform-profile") or "Unavailable")
        self.set_value("limits", power.get("degraded") or ("Held by an application" if power.get("holds") else "Ready" if power.get("available") else "Unavailable"))
