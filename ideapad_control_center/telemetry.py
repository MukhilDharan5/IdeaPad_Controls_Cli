"""Terminal telemetry using cached PCI state and the reference battery reader."""
from dataclasses import dataclass

from .hardware.discovery import discover
from .hardware.model import Metric, Snapshot
from .hardware.monitor import Reader
from .integrations.dbus import call, connection, GLib

INTERVAL = 5


@dataclass
class TelemetrySample:
    lines: list[str]
    battery_power: str = "Unavailable"


def upower_time():
    try:
        value, = call(connection(), "org.freedesktop.UPower",
                      "/org/freedesktop/UPower/devices/DisplayDevice",
                      "org.freedesktop.DBus.Properties", "Get",
                      GLib.Variant("(ss)", ("org.freedesktop.UPower.Device", "TimeToEmpty")))
        return value if value > 0 else None
    except GLib.Error:
        return None


def sample(fs, track_power, time_to_empty=upower_time):
    lines = []
    hw = discover(fs, scan_sensors=False)
    for gpu in hw.gpus:
        if gpu["vendor"] != "0x10de":
            continue
        path = gpu["path"]
        runtime = fs.read(path + "/power/runtime_status") or "Unavailable"
        state = fs.read(path + "/power_state") or "Unavailable"
        detail = {
            "active": "No passive driver reading",
            "suspended": "GPU suspended",
            "suspending": "GPU suspending",
            "resuming": "GPU resuming",
        }.get(runtime, "GPU runtime state unconfirmed")
        lines.extend([gpu["name"], f"  PCI power state: {state}  |  Runtime: {runtime}",
                      f"  P-state / GPU draw: {detail}"])
    if not lines:
        lines.append("NVIDIA GPU: Unavailable")

    reader = Reader(hw, fs)
    base = reader._battery_base()
    if base is None:
        return TelemetrySample(lines + ["Battery: Unavailable"])
    out = Snapshot()
    for key, energy, charge in (("full", "energy_full", "charge_full"),
                                ("remaining", "energy_now", "charge_now")):
        reader._metric(out, key, f"{base}/{energy}", "Wh", 1_000_000)
        if out.get(key).value is None:
            amps = fs.number(f"{base}/{charge}", 1_000_000)
            voltage = fs.number(f"{base}/voltage_min_design", 1_000_000)
            if amps is not None and voltage:
                out.metrics[key] = Metric(amps * voltage, "Wh", calculated=True)

    if track_power:
        reader._battery_power(out, base)
        status = out.get("battery-status").value
    else:
        status = fs.read(f"{base}/status")
    watts = out.get("battery-power")
    remaining = out.get("remaining").value
    seconds = time_to_empty() if status == "Discharging" else None
    estimated = seconds is None and status == "Discharging" and remaining is not None and bool(watts.value)
    if estimated:
        seconds = remaining / abs(watts.value) * 3600
    time_text = "Unavailable"
    if seconds is not None:
        hours, minutes = divmod(int(seconds) // 60, 60)
        time_text = f"{hours}h {minutes:02d}m" + (" (estimated from power)" if estimated else "")
    for label, key in (("Full charge", "full"), ("Remaining", "remaining")):
        metric = out.get(key)
        lines.append(f"{label}: {metric.text()}" + (" (estimated)" if metric.calculated else ""))
    power_text = watts.text()
    if watts.value is not None and status:
        power_text += f" ({status.lower()})"
    return TelemetrySample(lines + [f"Time left: {time_text}"], power_text)
