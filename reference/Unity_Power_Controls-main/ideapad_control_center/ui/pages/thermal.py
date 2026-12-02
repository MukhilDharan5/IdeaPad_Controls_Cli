from ..widgets import Page


class ThermalPage(Page):
    def __init__(self, app):
        super().__init__(app, "Thermal", "Temperature sensors and firmware cooling")
        temperature = self.group("Temperatures")
        self.value(temperature, "cpu-temperature", "CPU temperature", "CPU control sensor reported by hwmon")
        self.value(temperature, "igpu-temperature", "Integrated GPU temperature", metric=False)
        self.value(temperature, "gpu-temperature", "Discrete GPU temperature", metric=False)
        self.value(temperature, "status", "Thermal status", "No inferred thermal limits are applied", metric=False)
        self.fans = self.group("Fans")
        self.value(self.fans, "fan-state", "Fan speed", metric=False)
        cooling = self.group("Cooling")
        self.info(cooling, "Automatic firmware control", "Cooling follows the current platform profile. This model's manual fan controls have not been verified.", "fan-symbolic")
        self.button(cooling, "Cooling preference", "Select a supported system power mode", "Power Mode", lambda *_: app.window.navigate("performance"))

    def update(self, hw, snapshot):
        super().update(hw, snapshot)
        index = next((i for i, g in enumerate(hw.gpus) if g["vendor"] == "0x10de"), None)
        value = snapshot.get(f"gpu-{index}-temperature")
        self.set_value("gpu-temperature", value.text(), value.reason)
        integrated = next((i for i, g in enumerate(hw.gpus) if g["vendor"] == "0x1002"), None)
        value = snapshot.get(f"gpu-{integrated}-temperature")
        self.set_value("igpu-temperature", value.text(), value.reason)
        self.set_value("status", snapshot.power.get("degraded") or "Not reported by firmware")
        fans = [v.text(0) for k, v in snapshot.metrics.items() if k.startswith("fan-") and v.value is not None]
        self.set_value("fan-state", " / ".join(fans) if fans else "Unavailable")
