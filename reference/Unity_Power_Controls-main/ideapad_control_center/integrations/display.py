"""Compositor adapters. Refresh changes preserve resolution, layout and scale."""
import json
import os
import re
import shutil
import subprocess
import time

from gi.repository import GLib

from .dbus import call, connection, names, properties

MUTTER = "org.gnome.Mutter.DisplayConfig"
MUTTER_PATH = "/org/gnome/Mutter/DisplayConfig"


def same_resolution_modes(modes, current):
    if current is None:
        return []
    return sorted([m for m in modes if (m["width"], m["height"]) ==
                   (current["width"], current["height"])], key=lambda m: m["rate"])


def parse_kscreen(data):
    outputs = []
    for output in data.get("outputs", []):
        if not output.get("connected") or not output.get("enabled"):
            continue
        modes = [dict(id=str(m["id"]), width=m["size"]["width"], height=m["size"]["height"],
                      rate=float(m["refreshRate"])) for m in output.get("modes", [])]
        current = next((m for m in modes if m["id"] == str(output.get("currentModeId"))), None)
        outputs.append(dict(name=output["name"], id=str(output["id"]), current=current,
                            modes=same_resolution_modes(modes, current), scale=output.get("scale", 1),
                            builtin=output["name"].startswith("eDP")))
    return dict(available=bool(outputs), backend="KDE Plasma", outputs=outputs)


def parse_mutter(state):
    serial, monitors, logical, props = state
    outputs = []
    for spec, modes, info in monitors:
        current_tuple = next((m for m in modes if m[6].get("is-current")), None)
        if current_tuple is None:
            continue
        modes_parsed = [dict(id=m[0], width=m[1], height=m[2], rate=m[3], scales=m[5]) for m in modes]
        current = next(m for m in modes_parsed if m["id"] == current_tuple[0])
        lm = next((l for l in logical if any(s[0] == spec[0] for s in l[5])), None)
        outputs.append(dict(name=spec[0], id=spec[0], current=current,
            modes=same_resolution_modes(modes_parsed, current), scale=lm[2] if lm else 1,
            builtin=info.get("is-builtin", spec[0].startswith("eDP"))))
    return dict(available=bool(outputs), backend="GNOME", outputs=outputs)


def mutter_configuration(state, connector, mode_id):
    """Generate a complete configuration, refusing unverified complex layouts."""
    serial, monitors, logical, props = state
    lookup = {spec[0]: (modes, info) for spec, modes, info in monitors}
    if any(info.get("is-for-lease") for _, _, info in monitors):
        raise RuntimeError("Leased displays must be configured in GNOME Settings")
    config = []
    found = False
    for x, y, scale, transform, primary, specs, _ in logical:
        if len(specs) != 1:
            raise RuntimeError("Mirrored displays must be configured in GNOME Settings")
        members = []
        for spec in specs:
            name = spec[0]
            modes, info = lookup[name]
            current = next((m for m in modes if m[6].get("is-current")), None)
            selected = next((m for m in modes if m[0] == mode_id), None) if name == connector else current
            if not current or not selected or selected[1:3] != current[1:3]:
                raise RuntimeError("The selected rate is no longer valid at this resolution")
            if name == connector:
                found = True
                if not any(abs(scale - s) < 0.001 for s in selected[5]):
                    raise RuntimeError("The selected mode does not support the current display scale")
            if info.get("rgb-range", 1) != 1:
                raise RuntimeError("A custom RGB range must be managed in GNOME Settings")
            monitor_props = {}
            if "is-underscanning" in info:
                monitor_props["underscanning"] = GLib.Variant("b", info["is-underscanning"])
            if "color-mode" in info:
                monitor_props["color-mode"] = GLib.Variant("u", info["color-mode"])
            members.append((name, selected[0], monitor_props))
        config.append((x, y, scale, transform, primary, members))
    if not found:
        raise RuntimeError("The display was disconnected")
    global_props = {}
    if props.get("supports-changing-layout-mode"):
        global_props["layout-mode"] = GLib.Variant("u", props.get("layout-mode", 1))
    return serial, config, global_props


class DisplayService:
    def _kde(self, args):
        command = shutil.which("kscreen-doctor")
        if not command:
            raise RuntimeError("Install libkscreen to access Plasma display settings")
        result = subprocess.run([command, *args], capture_output=True, text=True,
                                timeout=8, check=True, env={**os.environ, "QT_LOGGING_RULES": "*.debug=false"})
        return result.stdout

    def _gnome_state(self):
        return call(connection(False), MUTTER, MUTTER_PATH, MUTTER, "GetCurrentState", timeout=5000)

    def read(self):
        try:
            if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
                return parse_kscreen(json.loads(self._kde(["-j"])))
            if MUTTER in names(connection(False)):
                state = self._gnome_state()
                result = parse_mutter(state)
                permitted = properties(connection(False), MUTTER, MUTTER_PATH, MUTTER).get("ApplyMonitorsConfigAllowed", True)
                result["writable"] = permitted
                return result
            return dict(available=False, reason="This compositor has no supported display adapter", outputs=[])
        except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError, GLib.Error):
            return dict(available=False, reason="Display service unavailable or configuration unreadable", outputs=[])

    def set_mode(self, connector, mode_id):
        state = self.read()
        output = next((o for o in state.get("outputs", []) if o["name"] == connector), None)
        if not output or mode_id not in [m["id"] for m in output["modes"]]:
            raise RuntimeError("The selected display mode is no longer available")
        original = output["current"]["id"]
        if original == mode_id:
            return original
        self._apply_mode(state, output, mode_id)
        for attempt in range(3):
            if attempt:
                time.sleep(0.15)
            after = self.read()
            reported = next((o for o in after.get("outputs", []) if o["name"] == connector), None)
            if reported and reported.get("current", {}).get("id") == mode_id:
                return original
        try:
            self._apply_mode(state, output, original)
        except (RuntimeError, OSError, subprocess.SubprocessError, GLib.Error):
            pass
        raise RuntimeError("The compositor did not confirm the refresh rate; restoring the previous mode was attempted")

    def _apply_mode(self, state, output, mode_id):
        if state["backend"] == "KDE Plasma":
            if not re.fullmatch(r"\d+", output["id"]) or not re.fullmatch(r"[A-Za-z0-9_-]+", mode_id):
                raise RuntimeError("Invalid compositor mode identifier")
            self._kde([f"output.{output['id']}.mode.{mode_id}"])
        else:
            if not state.get("writable", True):
                raise RuntimeError("GNOME has disabled monitor configuration")
            serial, config, props = mutter_configuration(self._gnome_state(), output["name"], mode_id)
            for method in (0, 1):  # Verify first; do not persist GNOME monitor configuration.
                call(connection(False), MUTTER, MUTTER_PATH, MUTTER, "ApplyMonitorsConfig",
                     GLib.Variant("(uua(iiduba(ssa{sv}))a{sv})", (serial, method, config, props)), timeout=5000)

    def set_rate(self, rate):
        state = self.read()
        output = next((o for o in state.get("outputs", []) if o["builtin"]), None)
        if not output:
            raise RuntimeError("No active built-in display was found")
        mode = next((m for m in output["modes"] if abs(m["rate"] - rate) < 0.5), None)
        if not mode:
            raise RuntimeError("The saved refresh rate is unavailable at the current resolution")
        return self.set_mode(output["name"], mode["id"])
