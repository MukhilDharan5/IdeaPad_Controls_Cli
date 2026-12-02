"""Optional, passive modifier listener. Never grabs devices or retains typing."""
from evdev import InputDevice, ecodes, list_devices
from gi.repository import GLib


MODIFIERS = frozenset((ecodes.KEY_LEFTCTRL, ecodes.KEY_RIGHTCTRL,
                      ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT,
                      ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT))


class ModifierOverride:
    def __init__(self, writer, device_factory=InputDevice, device_paths=list_devices):
        self.writer = writer
        writer.fn_override = self
        self.device_factory = device_factory
        self.device_paths = device_paths
        self.owners = set()
        self.devices = {}
        self.sources = {}
        self.held = {}
        self.dropped = set()
        self.path = None
        self.baseline = None
        self.timer = 0
        self.error = ""
        self.closed = False

    def logical(self, actual):
        return self.baseline if self.baseline is not None else actual

    def effective(self, requested):
        return "0" if self.owners and any(self.held.values()) else requested

    def accepted(self, requested):
        self.baseline = "1" if requested == "1" and self.effective(requested) == "0" else None

    def write(self, value):
        previous = self.writer.current(self.path, "fn-lock")
        if previous not in ("0", "1"):
            raise ValueError("Fn Lock state is unreadable")
        if previous == value:
            return
        try:
            self.writer.write_attribute(self.path, value)
            if self.writer.current(self.path, "fn-lock") != value:
                raise OSError("Kernel did not confirm the temporary Fn Lock setting")
        except (OSError, ValueError):
            try:
                self.writer.write_attribute(self.path, previous)
            except OSError:
                pass
            raise

    def reconcile(self):
        if self.owners and any(self.held.values()):
            current = self.writer.current(self.path, "fn-lock")
            if current not in ("0", "1"):
                raise ValueError("Fn Lock state is unreadable")
            if current == "1":
                self.write("0")
                self.baseline = "1"
        else:
            self.restore()

    def restore(self):
        if self.baseline is not None:
            # Respect an external change made while the temporary override ran.
            current = self.writer.current(self.path, "fn-lock")
            if current not in ("0", "1"):
                raise ValueError("Fn Lock state is unreadable")
            if current == "0":
                self.write(self.baseline)
            self.baseline = None

    def set_enabled(self, owner, enabled):
        with self.writer.lock:
            if enabled and self.closed:
                raise ValueError("The helper is stopping; reopen the application to retry")
            if not enabled:
                # Keep the owner until restoration succeeds, allowing a retry.
                if not (self.owners - {owner}):
                    self.stop()
                self.owners.discard(owner)
                return False
            if owner in self.owners:
                return True
            if self.owners:
                self.owners.add(owner)
                return True
            # The fixed, discovered attribute is validated once when opting in.
            # Input events never accept caller paths or issue arbitrary writes.
            self.path = self.writer.target("fn-lock", "0")
            self.owners.add(owner)
            try:
                self.scan()
                if not self.devices:
                    raise ValueError("No readable keyboard input devices; modifier shortcuts are unavailable")
                self.reconcile()
                self.timer = GLib.timeout_add_seconds(2, self.refresh)
                self.error = ""
            except (OSError, ValueError):
                self.owners.discard(owner)
                self.stop()
                raise
            return True

    def scan(self):
        paths = set(self.device_paths())
        for path in set(self.devices) - paths:
            self.remove_device(path)
        for path in paths - set(self.devices):
            device = None
            try:
                device = self.device_factory(path)
                keys = set(device.capabilities().get(ecodes.EV_KEY, ()))
                if not keys.intersection(MODIFIERS):
                    device.close()
                    continue
                held = set(device.active_keys()).intersection(MODIFIERS)
                self.devices[path] = device
                self.held[path] = held
                self.sources[path] = GLib.io_add_watch(device.fd,
                    GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.input_ready, path)
            except OSError:
                if device is not None:
                    device.close()

    def remove_device(self, path, current_source=False):
        source = self.sources.pop(path, None)
        if source and not current_source:
            GLib.source_remove(source)
        device = self.devices.pop(path, None)
        if device:
            device.close()
        self.held.pop(path, None)
        self.dropped.discard(path)

    def refresh(self):
        with self.writer.lock:
            if not self.owners:
                try:
                    self.restore()
                except (OSError, ValueError):
                    return GLib.SOURCE_CONTINUE
                self.timer = 0
                return GLib.SOURCE_REMOVE
            try:
                self.scan()
                self.reconcile()
                self.error = "" if self.devices else "Waiting for a readable keyboard"
            except (OSError, ValueError):
                self.error = "Keyboard input or Fn Lock is unavailable"
            return GLib.SOURCE_CONTINUE

    def input_ready(self, fd, condition, path):
        with self.writer.lock:
            if not self.owners or path not in self.devices:
                return GLib.SOURCE_REMOVE
            try:
                if condition & (GLib.IO_HUP | GLib.IO_ERR):
                    self.remove_device(path, current_source=True)
                    self.reconcile()
                    return GLib.SOURCE_REMOVE
                device = self.devices[path]
                for event in device.read():
                    if event.type == ecodes.EV_SYN and event.code == ecodes.SYN_DROPPED:
                        self.dropped.add(path)
                        continue
                    if path in self.dropped:
                        if event.type == ecodes.EV_SYN and event.code == ecodes.SYN_REPORT:
                            self.held[path] = set(device.active_keys()).intersection(MODIFIERS)
                            self.dropped.discard(path)
                            self.reconcile()
                        continue
                    if event.type != ecodes.EV_KEY or event.code not in MODIFIERS or event.value == 2:
                        continue
                    if event.value == 1:
                        self.held[path].add(event.code)
                    elif event.value == 0:
                        self.held[path].discard(event.code)
                    self.reconcile()
                self.error = ""
            except BlockingIOError:
                pass
            except (OSError, ValueError):
                self.error = "Keyboard input or Fn Lock is unavailable"
                self.remove_device(path, current_source=True)
                try:
                    self.reconcile()
                except (OSError, ValueError):
                    pass
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

    def status(self, owner):
        with self.writer.lock:
            enabled = owner in self.owners
            return enabled, enabled and self.baseline is not None, self.baseline or "", self.error if enabled else ""

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        for path in list(self.devices):
            self.remove_device(path)
        self.restore()

    def forget(self, owner):
        with self.writer.lock:
            self.owners.discard(owner)
            if not self.owners:
                try:
                    self.stop()
                except (OSError, ValueError):
                    # Stop listening immediately, but retry a failed restoration.
                    self.timer = GLib.timeout_add_seconds(2, self.refresh)

    def close(self):
        with self.writer.lock:
            self.closed = True
            self.owners.clear()
            self.stop()
