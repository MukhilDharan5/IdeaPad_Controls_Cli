from ..widgets import Page


class GraphicsPage(Page):
    def __init__(self, app):
        super().__init__(app, "Graphics", "Graphics devices and runtime power management")
        self.gpu_groups = []
        safety = self.group("Passive monitoring")
        self.info(safety, "Let the discrete GPU sleep", "Suspended devices are never queried for temperature, power or activity. NVIDIA management tools are not invoked.", "weather-clear-night-symbolic")
        self.info(safety, "D3cold permission", "D3cold allowed indicates a driver policy. It does not verify that the GPU is currently in D3cold.")

    def update(self, hw, snapshot):
        if not self.gpu_groups and hw.gpus:
            for index, gpu in enumerate(hw.gpus):
                group = self.group(gpu["name"], f"Driver: {gpu['driver']} · PCI ID: {gpu['vendor']}:{gpu['device']}")
                self.gpu_groups.append(group)
                for suffix, title in (("runtime", "Runtime state"), ("policy", "Runtime PM policy"), ("d3cold", "D3cold allowed"),
                                      ("temperature", "Temperature"), ("power", "Power consumption"), ("activity", "GPU activity")):
                    self.value(group, f"gpu-{index}-{suffix}", title)
        super().update(hw, snapshot)
