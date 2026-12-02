"""Firmware mode access for the IdeaPad Gaming 3 15ACH6 (82K2)."""
import os
import time

from ..hardware.sysfs import Sysfs

ACPI_CALL = "/proc/acpi/call"
GET_MODE = (rb"\_SB.PCI0.LPC0.EC0.GZ44", rb"\_SB.PCI0.LPC0.EC0.SPMO")
READ_MODES = {b"0x0": "balanced", b"0x1": "performance", b"0x2": "low-power"}
WRITE_MODES = {
    "low-power": rb"\_SB_.GZFD.WMAA 0 0x2C 1",
    "balanced": rb"\_SB_.GZFD.WMAA 0 0x2C 2",
    "performance": rb"\_SB_.GZFD.WMAA 0 0x2C 3",
}


class GameZoneFirmware:
    """The helper's single worker serializes access to the ACPI reply buffer."""

    def __init__(self, fs=None):
        self.fs = fs or Sysfs()
        self.getters = GET_MODE

    @staticmethod
    def _evaluate(command):
        fd = os.open(ACPI_CALL, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if os.write(fd, command) != len(command):
                raise OSError("Incomplete ACPI request")
            return os.read(fd, 4096).rstrip(b"\0\r\n")
        finally:
            os.close(fd)

    def _read_mode(self):
        for getter in self.getters:
            result = self._evaluate(getter)
            if result in (b"Error: AE_NOT_FOUND", b"Error: AE_NOT_EXIST"):
                continue
            self.getters = (getter,)
            return READ_MODES.get(result, "")
        self.getters = ()
        return ""

    def read(self):
        if (self.fs.read("class/dmi/id/sys_vendor", "").upper() != "LENOVO"
                or self.fs.read("class/dmi/id/product_name") != "82K2"):
            return ""
        try:
            return self._read_mode()
        except OSError:
            return ""

    def set(self, mode):
        if mode not in WRITE_MODES:
            raise ValueError("Unsupported Lenovo firmware mode")
        current = self.read()
        if not current:
            raise ValueError("The Lenovo firmware mode is unavailable")
        if current == mode:
            return mode
        if self._evaluate(WRITE_MODES[mode]).startswith(b"Error:"):
            raise ValueError("Lenovo firmware rejected the requested mode")
        for _ in range(10):
            if self._read_mode() == mode:
                return mode
            time.sleep(0.1)
        raise ValueError("Lenovo firmware did not confirm the requested mode")
