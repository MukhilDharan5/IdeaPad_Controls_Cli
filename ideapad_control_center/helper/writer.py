"""Validated writes. Only the system service constructs this with the real sysfs."""
import threading
import re
from pathlib import Path

from ..hardware.discovery import discover
from ..hardware.sysfs import Sysfs

CONTROLS = {"cpu-boost", "conservation", "platform-profile", "gamezone-mode", "charge-type", "fn-lock"}


class ValidatedWriter:
    def __init__(self, fs=None, profile_managed=lambda: True):
        self.fs = fs or Sysfs()
        self.profile_managed = profile_managed
        self.originals = {}
        self.lock = threading.RLock()
        self.fn_override = None
        self.media_override = None

    def target(self, key, value):
        if key not in CONTROLS:
            raise ValueError("Unsupported operation")
        hw = discover(self.fs, scan_gpus=False, scan_sensors=False)
        if not hw.supported_model:
            raise ValueError("Writes are enabled only for the verified Lenovo 82K2 model")
        cap = hw.capabilities[key]
        if not cap.available or value not in cap.choices:
            raise ValueError("Unsupported interface or value")
        if key == "platform-profile" and self.profile_managed():
            raise ValueError("Use the system power-profile service; direct writes would conflict")
        if key == "conservation" and hw.capabilities["charge-type"].available:
            raise ValueError("Use the kernel charging mode on this system")
        path = Path(cap.path).resolve(strict=True)
        # Real sysfs symlinks resolve into /sys/devices. Never accept outside targets.
        if not path.is_relative_to(self.fs.root.resolve()):
            raise ValueError("The interface resolves outside sysfs")
        if key == "conservation" and value == "1":
            rapid = hw.capabilities["rapid-charge"]
            if not rapid.available:
                raise ValueError("Rapid charge state cannot be verified; a supported charging mode interface is required")
            if self.fs.read(self.fs.relative(rapid.path)) != "0":
                raise ValueError("Disable rapid charging with the system's supported utility first")
        return path

    @staticmethod
    def current(path, key):
        text = path.read_text().strip()
        if key == "charge-type":
            modes = re.findall(r"\[([^]]+)\]", text)
            if len(modes) != 1:
                raise ValueError("The kernel charging state is unreadable")
            return modes[0]
        return text

    @staticmethod
    def write_attribute(path, value):
        path.write_text(value + "\n")

    def set(self, owner, key, value, *, temporary=False):
        with self.lock:
            path = self.target(key, value)
            actual_previous = self.current(path, key)
            override = self.fn_override if key == "fn-lock" else None
            previous = override.logical(actual_previous) if override else actual_previous
            effective = override.effective(value) if override else value
            if previous == value and actual_previous == effective:
                if key == "fn-lock" and self.media_override and not temporary:
                    self.media_override.commit()
                return previous
            # Preserve the first original for this D-Bus connection and helper lifetime.
            if not temporary:
                self.originals.setdefault((owner, key), previous)
            try:
                if actual_previous != effective:
                    self.write_attribute(path, effective)
                if self.current(path, key) != effective:
                    raise OSError("Kernel did not confirm the requested value")
                if override:
                    override.accepted(value)
                if key == "fn-lock" and self.media_override and not temporary:
                    self.media_override.commit()
            except (OSError, ValueError):
                try:
                    self.write_attribute(path, actual_previous)
                except OSError:
                    pass
                raise
            return previous

    def restore(self, owner, key):
        original = self.originals.get((owner, key))
        if original is None:
            raise ValueError("No original value is saved for this connection")
        self.set(owner, key, original)
        self.originals.pop((owner, key), None)
        return original

    def forget(self, owner):
        for pair in list(self.originals):
            if pair[0] == owner:
                self.originals.pop(pair, None)
