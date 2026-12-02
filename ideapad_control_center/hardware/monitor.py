import time
import re

from .model import Metric, Snapshot
from .sysfs import Sysfs


class Reader:
    def __init__(self, hardware, fs=None):
        self.hardware = hardware
        self.fs = fs or Sysfs()
        self.control_cache = {}
        self.control_read_at = 0

    def read(self, categories, force_controls=False):
        result = Snapshot(timestamp=time.time())
        if "power-source" in categories:
            self._power_source(result)
        if "battery" in categories:
            self._battery(result)
        elif "battery-power" in categories:
            self._battery_power(result)
        if "cpu" in categories:
            self._cpu(result)
        if "gpu" in categories:
            self._gpu(result)
        if "thermal" in categories:
            self._thermal(result)
        if force_controls or time.monotonic() - self.control_read_at >= 30:
            # Shared charging attributes are read once, not once per control.
            paths = {cap.path for cap in self.hardware.capabilities.values() if cap.available and cap.path}
            values = {path: self.fs.read(self.fs.relative(path)) for path in paths}
            self.control_cache = {key: values.get(cap.path) for key, cap in self.hardware.capabilities.items() if cap.available and cap.path}
            self.control_read_at = time.monotonic()
        result.controls = dict(self.control_cache)
        charge = result.controls.get("charge-type")
        if charge:
            modes = re.findall(r"\[([^]]+)\]", charge)
            selected = modes[0] if len(modes) == 1 else None
            result.controls["charge-type"] = selected
            result.controls["conservation"] = "1" if selected == "Long_Life" else "0" if selected else None
            result.controls["rapid-charge"] = "1" if selected == "Fast" else "0" if selected else None
        return result

    def _metric(self, result, key, path, unit="", scale=1):
        value = self.fs.number(path, scale)
        result.metrics[key] = Metric(value, unit, str(self.fs.path(path)), reason="Sensor missing or unreadable")

    def _power_source(self, out):
        sources = [p for p in self.fs.glob("class/power_supply/*")
                   if self.fs.read(self.fs.relative(p) + "/type") in ("Mains", "USB", "USB_C")]
        online = [self.fs.read(self.fs.relative(p) + "/online") for p in sources]
        ac = True if "1" in online else False if "0" in online else None
        out.metrics["ac-online"] = Metric(ac, source="power_supply/online", reason="Power source unknown")

    def _battery_base(self):
        batteries = [p for p in self.fs.glob("class/power_supply/*")
                     if self.fs.read(self.fs.relative(p) + "/type") == "Battery"
                     and self.fs.read(self.fs.relative(p) + "/present", "1") == "1"]
        return self.fs.relative(batteries[0]) if batteries else None

    def _battery_power(self, out, base=None):
        base = base if base is not None else self._battery_base()
        if base is None:
            return
        out.metrics["battery-status"] = Metric(self.fs.read(base + "/status"), source=base + "/status")
        self._metric(out, "battery-power", base + "/power_now", "W", 1_000_000)
        if out.get("battery-power").value is None:
            current = self.fs.number(base + "/current_now", 1_000_000)
            voltage = self.fs.number(base + "/voltage_now", 1_000_000)
            if current is not None and voltage is not None:
                out.metrics["battery-power"] = Metric(abs(current * voltage), "W",
                    base + "/current_now × voltage_now", calculated=True)

    def _battery(self, out):
        self._power_source(out)
        base = self._battery_base()
        if base is None:
            return
        self._battery_power(out, base)
        self._metric(out, "battery-percent", base + "/capacity", "%")
        self._metric(out, "battery-cycles", base + "/cycle_count")
        full = self.fs.number(base + "/energy_full", 1_000_000)
        design = self.fs.number(base + "/energy_full_design", 1_000_000)
        if full is not None and design:
            out.metrics["battery-full"] = Metric(full, "Wh", base + "/energy_full")
            out.metrics["battery-design"] = Metric(design, "Wh", base + "/energy_full_design")
        else:
            full = self.fs.number(base + "/charge_full", 1_000_000)
            design = self.fs.number(base + "/charge_full_design", 1_000_000)
            out.metrics["battery-full"] = Metric(full, "Ah", base + "/charge_full")
            out.metrics["battery-design"] = Metric(design, "Ah", base + "/charge_full_design")
        out.metrics["battery-health"] = Metric(full / design * 100 if full is not None and design else None,
            "%", "Full charge capacity ÷ design capacity", calculated=True)

    def _cpu(self, out):
        base = "devices/system/cpu/cpufreq/policy0"
        self._metric(out, "cpu-frequency", base + "/scaling_cur_freq", "GHz", 1_000_000)
        out.metrics["cpu-driver"] = Metric(self.fs.read(base + "/scaling_driver"), source=base)
        out.metrics["cpu-governor"] = Metric(self.fs.read(base + "/scaling_governor"), source=base)
        out.metrics["cpu-epp"] = Metric(self.fs.read(base + "/energy_performance_preference"), source=base)
        # A GPU PPT sensor is not CPU package power. Only CPU hwmon readings count.
        for sensor in self.hardware.sensors:
            if sensor["name"] in ("zenpower", "amd_energy", "coretemp", "k10temp"):
                for filename in ("power1_input", "power1_average"):
                    path = sensor["path"] + "/" + filename
                    if self.fs.number(path) is not None:
                        self._metric(out, "cpu-power", path, "W", 1_000_000)
                        return

    def _gpu(self, out):
        for index, gpu in enumerate(self.hardware.gpus):
            path = gpu["path"]
            runtime = self.fs.read(path + "/power/runtime_status", "unknown")
            out.metrics[f"gpu-{index}-runtime"] = Metric(runtime, source=path + "/power/runtime_status")
            out.metrics[f"gpu-{index}-policy"] = Metric(self.fs.read(path + "/power/control"), source=path + "/power/control")
            allowed = self.fs.read(path + "/d3cold_allowed")
            out.metrics[f"gpu-{index}-d3cold"] = Metric(None if allowed is None else allowed == "1",
                source=path + "/d3cold_allowed", reason="D3cold permission not exposed")
            # d3cold_allowed is permission, never evidence of the current D-state.
            for key in ("temperature", "power", "activity"):
                out.metrics[f"gpu-{index}-{key}"] = Metric(reason="GPU suspended; sensor reads skipped" if runtime != "active" else "Driver does not expose a passive sensor")
            if runtime != "active":
                continue
            if gpu["vendor"] == "0x1002":
                self._metric(out, f"gpu-{index}-activity", path + "/gpu_busy_percent", "%")
            for h in self.fs.glob(path + "/hwmon/hwmon*"):
                if self.fs.suspended(h):
                    continue
                prefix = self.fs.relative(h)
                self._metric(out, f"gpu-{index}-temperature", prefix + "/temp1_input", "°C", 1000)
                self._metric(out, f"gpu-{index}-power", prefix + "/power1_input", "W", 1_000_000)

    def _thermal(self, out):
        for sensor in self.hardware.sensors:
            path = sensor["path"]
            if self.fs.suspended(self.fs.path(path)):
                continue
            if sensor["name"] in ("k10temp", "coretemp", "zenpower"):
                self._metric(out, "cpu-temperature", path + "/temp1_input", "°C", 1000)
            if sensor["name"] not in ("amdgpu", "nvidia"):
                for f in self.fs.glob(path + "/fan*_input"):
                    self._metric(out, "fan-" + f.stem.replace("_input", ""), self.fs.relative(f), "RPM")
