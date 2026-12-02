import platform
import re

from .model import Capability, Hardware
from .sysfs import Sysfs


def discover(fs=None, *, scan_gpus=True, scan_sensors=True):
    fs = fs or Sysfs()
    hw = Hardware(
        vendor=fs.read("class/dmi/id/sys_vendor", ""),
        product=fs.read("class/dmi/id/product_name", ""),
        model=fs.read("class/dmi/id/product_version", "Unknown laptop"),
        bios=fs.read("class/dmi/id/bios_version", "Unavailable"),
        kernel=platform.release(),
    )
    hw.supported_model = hw.vendor.upper() == "LENOVO" and hw.product == "82K2"
    hw.drivers = [p.name for p in fs.glob("module/*") if p.name.startswith(
        ("ideapad", "amd_pstate", "amdgpu", "nvidia", "legion", "acpi_call"))]
    profile = "firmware/acpi/platform_profile"
    choices = tuple((fs.read(profile + "_choices", "")).split())
    available = fs.read(profile) in choices and bool(choices)
    hw.capabilities["platform-profile"] = Capability(
        "platform-profile", "Kernel platform profiles", available,
        str(fs.path(profile)) if available else "", "No readable platform profile interface" if not available else "",
        choices,
    )
    gamezone_profiles = [
        p for p in fs.glob("class/platform-profile/platform-profile-*")
        if fs.read(fs.relative(p / "name")) == "lenovo-wmi-gamezone"
    ]
    gamezone = Capability("gamezone-mode", "Lenovo GameZone power mode", False,
                          reason="No readable Lenovo GameZone profile")
    if len(gamezone_profiles) == 1:
        device = gamezone_profiles[0]
        path = device / "profile"
        if fs.read(fs.relative(path)):
            choices = tuple(fs.read(fs.relative(device / "choices"), "").split())
            gamezone = Capability("gamezone-mode", gamezone.title, True, str(path), choices=choices)
    hw.capabilities["gamezone-mode"] = gamezone
    boost = "devices/system/cpu/cpufreq/boost"
    hw.capabilities["cpu-boost"] = Capability(
        "cpu-boost", "CPU boost", fs.read(boost) in ("0", "1"),
        str(fs.path(boost)), "Requires the installed Polkit helper",
        ("0", "1"),
    )
    for key, filename, title in (
        ("conservation", "conservation_mode", "Battery conservation"),
        ("fn-lock", "fn_lock", "Fn Lock"),
    ):
        candidates = fs.glob(f"bus/platform/drivers/ideapad_acpi/VPC2004:*/{filename}")
        path = next((p for p in candidates if fs.read(fs.relative(p)) in ("0", "1")), None)
        hw.capabilities[key] = Capability(
            key, title, path is not None and hw.supported_model,
            str(path) if path else "",
            "Verified kernel interface" if path and hw.supported_model else
            "No verified kernel interface for this model; direct ACPI is disabled",
            ("0", "1"),
        )
    hw.capabilities["rapid-charge"] = Capability("rapid-charge", "Rapid charge", False,
        reason="No verified kernel charging interface; direct ACPI is disabled")
    charge_path = next((p for p in fs.glob("class/power_supply/*/charge_types")
                        if fs.read(fs.relative(p.parent) + "/type") == "Battery"
                        and (p.parent / "extensions/ideapad_laptop").exists()), None)
    types = fs.read(fs.relative(charge_path), "") if charge_path else ""
    choices = tuple(t.strip("[]") for t in types.split() if t.strip("[]") in ("Standard", "Fast", "Long_Life"))
    selected = re.findall(r"\[([^]]+)\]", types)
    valid = hw.supported_model and len(selected) == 1 and selected[0] in choices
    hw.capabilities["charge-type"] = Capability("charge-type", "Kernel charging mode", valid,
        str(charge_path) if valid else "", "Verified ideapad_laptop charging extension" if valid else "No verified charging extension", choices)
    if valid:
        for key, mode, title in (("conservation", "Long_Life", "Battery conservation"), ("rapid-charge", "Fast", "Rapid charge")):
            hw.capabilities[key] = Capability(key, title, mode in choices, str(charge_path), "Managed by the kernel charging mode", ("0", "1"))
    hw.capabilities["fan-control"] = Capability(
        "fan-control", "Manual fan control", False,
        reason="Fan mode semantics are not verified for this laptop. Firmware manages cooling.",
    )
    for device in fs.glob("bus/pci/devices/*") if scan_gpus else ():
        prefix = fs.relative(device)
        if not fs.read(prefix + "/class", "").startswith("0x03"):
            continue
        vendor = fs.read(prefix + "/vendor", "")
        chip = fs.read(prefix + "/device", "")
        name = {("0x10de", "0x25a5"): "NVIDIA GeForce RTX 3050 Mobile",
                ("0x1002", "0x1638"): "AMD Radeon integrated graphics"}.get((vendor, chip))
        if not name:
            name = f"{ {'0x10de': 'NVIDIA', '0x1002': 'AMD', '0x8086': 'Intel'}.get(vendor, 'GPU')} ({vendor}:{chip})"
        driver = device / "driver"
        hw.gpus.append(dict(name=name, path=prefix, vendor=vendor, device=chip,
                            driver=driver.resolve().name if driver.exists() else "Not loaded"))
    for sensor in fs.glob("class/hwmon/hwmon*") if scan_sensors else ():
        if fs.suspended(sensor):
            continue
        prefix = fs.relative(sensor)
        name = fs.read(prefix + "/name", "Unknown")
        # EC values from out-of-tree Legion drivers are deliberately not used.
        # No dependency on or firmware access through LenovoLegionLinux.
        if name.startswith("legion"):
            continue
        hw.sensors.append(dict(path=prefix, name=name))
    return hw
