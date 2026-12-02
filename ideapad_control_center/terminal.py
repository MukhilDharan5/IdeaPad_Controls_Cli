"""Minimal terminal frontend for the Linux hardware backend."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import curses
import os
from pathlib import Path
import signal
import sys
import tempfile
import time

from .hardware import controls
from .hardware.discovery import discover
from .hardware.monitor import Reader
from .hardware.sysfs import Sysfs
from .integrations.power import PowerService
from .telemetry import INTERVAL, sample

CHARGE = {"Fast": "Rapid Charge", "Standard": "Normal", "Long_Life": "Conservation"}
FIRMWARE_MODES = {"low-power": "Battery Saving", "balanced": "Intelligent Cooling",
                  "performance": "Extreme Performance"}


def profile_label(token):
    return token.replace("-", " ").title() if token else None


def gamezone_label(token):
    return "Quiet" if token == "low-power" else profile_label(token)


def preference_path():
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "ideapad-controls" / "telemetry"


def save_preference(path, enabled):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write("on\n" if enabled else "off\n")
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


class Backend:
    def __init__(self):
        self.fs = Sysfs()
        self.power = PowerService()
        self.control_bus = None

    def connect_controls(self):
        try:
            self.control_bus = controls.open_control_session()
        except controls.GLib.Error:
            pass

    def close_controls(self):
        if self.control_bus is not None:
            try:
                controls.disconnect_controls(bus=self.control_bus)
            except controls.GLib.Error:
                pass

    def unlock(self):
        if self.control_bus is None or not controls.helper_available(bus=self.control_bus):
            raise RuntimeError("Administrator access unavailable. Check the system helper.")
        if not controls.unlock_controls(bus=self.control_bus):
            raise RuntimeError("Administrator access was denied.")

    def state(self):
        hw = discover(self.fs, scan_gpus=False, scan_sensors=False)
        values = Reader(hw, self.fs).read((), force_controls=True).controls
        service = self.power.read()
        helper = self.control_bus is not None and controls.helper_available(bus=self.control_bus)
        smart = {}
        if helper and hw.capabilities["fn-lock"].available:
            try:
                smart = controls.modifier_override_status(bus=self.control_bus)
            except RuntimeError as error:
                smart = {"error": str(error)}
        caps = hw.capabilities
        profiles = [(profile_label(token), token) for token in service.get("profiles", ())]
        can_set_gamezone = helper and hw.supported_model
        firmware_mode = None
        if can_set_gamezone:
            try:
                firmware_mode = controls.read_firmware_mode(bus=self.control_bus)
            except RuntimeError:
                pass
        if firmware_mode in FIRMWARE_MODES:
            gamezone = ("Lenovo GameZone power mode (firmware)", FIRMWARE_MODES[firmware_mode],
                        [(label, token) for token, label in FIRMWARE_MODES.items()],
                        lambda token: controls.set_firmware_mode(token, bus=self.control_bus))
        else:
            modes = caps["gamezone-mode"].choices if can_set_gamezone else ()
            gamezone = ("Lenovo GameZone power mode (driver)", gamezone_label(values.get("gamezone-mode")),
                        [(gamezone_label(token), token) for token in modes], self.set_gamezone_mode)
        if caps["charge-type"].available:
            charge = [(CHARGE[token], token) for token in CHARGE if token in caps["charge-type"].choices]
            charge_value = CHARGE.get(values.get("charge-type"))
        else:
            legacy = values.get("conservation")
            charge = [("Normal", "0")] if caps["conservation"].available else []
            charge_value = {"0": "Normal", "1": "Conservation"}.get(legacy)
        fn = smart.get("logical_value") or values.get("fn-lock")
        fn_choices = [("Off", "0"), ("On", "1")] if helper and caps["fn-lock"].available else []
        return [
            ("Power Profiles Daemon", profile_label(service.get("active")), profiles,
             self.power.set_profile),
            gamezone,
            ("Battery mode", charge_value, charge if helper else [],
             lambda token: controls.set_control("charge-type" if caps["charge-type"].available else "conservation",
                                                token, bus=self.control_bus)),
            ("Fn Lock", {"0": "Off", "1": "On"}.get(fn), fn_choices,
             lambda token: controls.set_control("fn-lock", token, bus=self.control_bus)),
            ("Smart Fn Lock", "Temporarily off" if smart.get("paused") else "On" if smart.get("enabled") else "Off",
             [("Off", False), ("On", True)] if fn_choices else [],
             lambda enabled: controls.set_modifier_override(enabled, bus=self.control_bus)),
        ], smart.get("error") or ("System helper unavailable. Install the helper RPM for hardware controls." if not helper else "")

    def set_gamezone_mode(self, token):
        try:
            controls.set_control("gamezone-mode", token, bus=self.control_bus)
        except RuntimeError as error:
            if str(error) == "Unsupported operation":
                raise RuntimeError("Install the updated helper RPM to change the Lenovo GameZone mode.") from error
            raise


class Dashboard:
    def __init__(self, backend, path, clock=time.monotonic):
        self.backend = backend
        self.path = path
        self.clock = clock
        try:
            self.enabled = path.read_text().strip() != "off"
        except OSError:
            self.enabled = True
        self.tracking = False
        self.generation = 0
        self.next_sample = 0
        self.readings = []
        self.battery_power = None
        self.pending = None

    def toggle_telemetry(self):
        save_preference(self.path, not self.enabled)
        self.enabled = not self.enabled
        self.tracking = False
        self.generation += 1
        self.readings = []
        self.battery_power = None

    def toggle_tracking(self):
        if self.enabled:
            self.tracking = not self.tracking
            self.generation += 1
            self.battery_power = None
            if not self.tracking:
                self.readings = [line for line in self.readings if not line.endswith("(estimated from power)")]

    def tracking_status(self):
        if not self.enabled:
            return "Unavailable"
        if not self.tracking:
            return "Off"
        return self.battery_power or "Waiting for sample"

    def tick(self, pool):
        if self.pending and self.pending[1].done():
            generation, future = self.pending
            self.pending = None
            if self.enabled and generation == self.generation:
                try:
                    result = future.result()
                    self.readings = result.lines
                    self.battery_power = result.battery_power
                except (RuntimeError, OSError) as error:
                    self.readings = [f"Telemetry unavailable ({error})"]
                    self.battery_power = "Unavailable"
        if self.enabled and self.pending is None and self.clock() >= self.next_sample:
            self.pending = (self.generation, pool.submit(self.measure, self.generation, self.tracking))
            self.next_sample = self.clock() + INTERVAL

    def measure(self, generation, tracking):
        if self.enabled and generation == self.generation:
            return sample(self.backend.fs, tracking)
        return None


def screen(window, backend, dashboard):
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    window.keypad(True)
    window.timeout(100)
    selected = 0
    choice = None
    offset = 0
    rows = []
    notice = ""
    status = ""
    next_refresh = 0
    with ExitStack() as stack:
        actions = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        telemetry = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        stack.callback(backend.close_controls)
        backend.connect_controls()
        refresh = actions.submit(backend.state)
        action = actions.submit(backend.unlock)
        authorizing = True
        while True:
            if refresh and refresh.done():
                try:
                    rows, status = refresh.result()
                except (RuntimeError, OSError) as error:
                    status = str(error)
                refresh = None
                next_refresh = time.monotonic() + INTERVAL
            if action and action.done():
                try:
                    action.result()
                    notice = "Administrator access granted." if authorizing else "Setting updated."
                except (RuntimeError, OSError, ValueError) as error:
                    notice = f"{error} Press u to retry." if authorizing else str(error)
                action = None
                authorizing = False
                next_refresh = 0
            if not refresh and not action and time.monotonic() >= next_refresh:
                refresh = actions.submit(backend.state)
            dashboard.tick(telemetry)
            menu = rows + [
                ("Telemetry", "On" if dashboard.enabled else "Off", [], None),
                ("Track battery power", dashboard.tracking_status(), [], None),
            ]
            selected = min(selected, len(menu) - 1)
            options = menu[selected][2]
            if choice is not None and choice >= len(options):
                choice = None
            activity = "Waiting for administrator authorization…" if authorizing else "Applying setting…" if action else notice
            lines = ["IdeaPad Controls", activity]
            active_line = 2
            for index, (label, value, _, _) in enumerate(menu):
                active = index == selected
                if active:
                    active_line = len(lines)
                lines.append(f"{'> ' if active and choice is None else '  '}{label}: {value or 'Unavailable'}")
                if active and choice is not None:
                    for position, (item, _) in enumerate(options):
                        if position == choice:
                            active_line = len(lines)
                        lines.append(f"{'  > ' if position == choice else '    '}{item}")
            lines.append("")
            if dashboard.enabled:
                lines.extend(dashboard.readings or ["Waiting for telemetry…"])
            else:
                lines.append("Telemetry is off")
            if status:
                lines.append(status)
            height, width = window.getmaxyx()
            visible = max(1, height - 1)
            if active_line < offset:
                offset = active_line
            elif active_line >= offset + visible:
                offset = active_line - visible + 1
            offset = min(offset, max(0, len(lines) - visible))
            window.erase()
            try:
                for y, line in enumerate(lines[offset:offset + visible]):
                    window.addnstr(y, 0, line, max(0, width - 1))
                window.addnstr(height - 1, 0, "↑↓ Move   Enter Select   Esc Back   u Unlock   q Quit", max(0, width - 1))
            except curses.error:
                pass
            window.refresh()
            key = window.getch()
            if key in (ord("q"), ord("Q")):
                return
            if key in (ord("u"), ord("U")) and not action:
                authorizing = True
                action = actions.submit(backend.unlock)
            if key == 27:
                choice = None
            if key in (curses.KEY_UP, curses.KEY_DOWN):
                step = 1 if key == curses.KEY_DOWN else -1
                if choice is None:
                    selected = (selected + step) % len(menu)
                else:
                    choice = (choice + step) % len(options)
            if key in (10, 13, curses.KEY_ENTER):
                _, _, options, setter = menu[selected]
                try:
                    if selected == len(rows):
                        dashboard.toggle_telemetry()
                    elif selected == len(rows) + 1:
                        dashboard.toggle_tracking()
                    elif action:
                        continue
                    elif choice is not None:
                        action = actions.submit(setter, options[choice][1])
                        choice = None
                    elif options:
                        choice = 0
                    else:
                        notice = "This control is unavailable with the current hardware or system service."
                except OSError as error:
                    notice = f"Could not save telemetry preference ({error})."


def main():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Open ideapad-controls in a terminal.", file=sys.stderr)
        return 2

    def stop(_signal, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    backend = Backend()
    try:
        curses.wrapper(screen, backend, Dashboard(backend, preference_path()))
    except KeyboardInterrupt:
        pass
    return 0
