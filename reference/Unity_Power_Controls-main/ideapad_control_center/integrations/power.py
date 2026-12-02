from pathlib import Path

from gi.repository import GLib

from .dbus import call, connection, names, properties

ENDPOINTS = (
    ("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles"),
    ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles"),
)
LABELS = {"power-saver": "Quiet", "low-power": "Quiet", "quiet": "Quiet",
          "balanced": "Balanced", "performance": "Performance"}


class PowerService:
    def read(self):
        try:
            bus = connection()
            owned = names(bus)
            conflicts = [s for s in ("org.tlp.TLP",) if s in owned]
            if Path("/run/tlp/last_pwr").exists():
                conflicts.append("TLP")
            for name, path in ENDPOINTS:
                if name not in owned:
                    continue
                props = properties(bus, name, path, name)
                return dict(available=True, name=name, path=path,
                    active=props.get("ActiveProfile", ""),
                    profiles=[p["Profile"] for p in props.get("Profiles", [])],
                    driver=", ".join(sorted({p.get("Driver", "unknown") for p in props.get("Profiles", [])})),
                    holds=props.get("ActiveProfileHolds", []),
                    degraded=props.get("PerformanceDegraded", ""),
                    battery_aware=props.get("BatteryAware", False),
                    conflicts=conflicts)
            return dict(available=False, reason="Power profile service is not running",
                        conflicts=conflicts + [s for s in ("com.redhat.tuned",) if s in owned])
        except GLib.Error:
            return dict(available=False, reason="System D-Bus is unavailable", conflicts=["D-Bus unavailable"])

    def set_profile(self, profile, automatic=False):
        state = self.read()
        if not state["available"] or profile not in state["profiles"]:
            raise RuntimeError("This power profile is not available from the system service")
        if automatic and (state["holds"] or state["conflicts"] or state["battery_aware"]):
            raise RuntimeError("Automation paused: a system service is managing the profile")
        bus = connection()
        call(bus, state["name"], state["path"], "org.freedesktop.DBus.Properties", "Set",
             GLib.Variant("(ssv)", (state["name"], "ActiveProfile", GLib.Variant("s", profile))))
        after = self.read()
        if after.get("active") != profile:
            raise RuntimeError("The system service did not confirm the requested profile")
        return profile
