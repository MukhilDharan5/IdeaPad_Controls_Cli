"""Exercise actual D-Bus reply shapes on a private bus and temporary sysfs."""
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest

from gi.repository import Gio, GLib

from ideapad_control_center.hardware.sysfs import Sysfs
from ideapad_control_center.helper.service import ADMIN_ACTION, BUS_NAME, Helper, OBJECT_PATH
from ideapad_control_center.helper.writer import ValidatedWriter
from ideapad_control_center.helper.modifiers import ModifierOverride
from ideapad_control_center.helper.media import MediaFnLock
from ideapad_control_center.integrations.dbus import call
from test_modifiers import Keyboard
from evdev import ecodes


POLKIT_XML = """<node><interface name="org.freedesktop.PolicyKit1.Authority">
<method name="CheckAuthorization"><arg type="(sa{sv})" direction="in"/>
<arg type="s" direction="in"/><arg type="a{ss}" direction="in"/>
<arg type="u" direction="in"/><arg type="s" direction="in"/>
<arg type="(bba{ss})" direction="out"/></method></interface></node>"""


class HelperDBusTests(unittest.TestCase):
    def test_unlock_writes_restore_and_disconnect_over_real_dbus(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def put(path, value):
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(value + "\n")
            put("class/dmi/id/sys_vendor", "LENOVO")
            put("class/dmi/id/product_name", "82K2")
            put("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", "0")
            put("devices/system/cpu/cpufreq/boost", "1")
            daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(daemon.stdout.close)
            self.addCleanup(daemon.stderr.close)
            try:
                address = daemon.stdout.readline().strip()
                if not address:
                    error = daemon.stderr.read()
                    if "Operation not permitted" in error or "Permission denied" in error:
                        self.skipTest("Private D-Bus sockets are unavailable in this sandbox")
                    self.fail("Private D-Bus failed to start: " + error)
                def connect():
                    bus = Gio.DBusConnection.new_for_address_sync(address,
                        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                        None, None)
                    bus.set_exit_on_close(False)
                    return bus
                provider = connect()
                for name in (BUS_NAME, "org.freedesktop.PolicyKit1"):
                    call(provider, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                         "RequestName", GLib.Variant("(su)", (name, 0)))
                authorizations = []
                def polkit(bus, sender, path, interface, method, params, invocation):
                    subject, action, details, flags, cancellation = params.unpack()
                    authorizations.append((subject, action, flags))
                    authorized = flags == 1  # Simulate acceptance, never contact real Polkit.
                    invocation.return_value(GLib.Variant("((bba{ss}))", ((authorized, not authorized, {}),)))
                provider.register_object("/org/freedesktop/PolicyKit1/Authority",
                    Gio.DBusNodeInfo.new_for_xml(POLKIT_XML).interfaces[0], polkit, None, None)
                helper = Helper(provider)
                helper.writer = ValidatedWriter(Sysfs(root), profile_managed=lambda: False)
                helper.media = MediaFnLock(helper.writer)
                input_fd, input_write = os.pipe()
                self.addCleanup(os.close, input_fd)
                self.addCleanup(os.close, input_write)
                keyboard = Keyboard(active=(ecodes.KEY_LEFTALT,))
                keyboard.fd = input_fd
                helper.modifiers = ModifierOverride(helper.writer, lambda path: keyboard, lambda: ["fake-keyboard"])
                loop = GLib.MainLoop()
                failures = []
                completed = []
                def exercise():
                    clients = []
                    try:
                        first, second = connect(), connect()
                        clients.extend((first, second))
                        first_name = first.get_unique_name()
                        def invoke(bus, method, signature, args):
                            return call(bus, BUS_NAME, OBJECT_PATH, BUS_NAME, method, GLib.Variant(signature, args))
                        self.assertEqual(invoke(first, "Unlock", "(b)", (True,)), (True,))
                        self.assertEqual(invoke(first, "SetControl", "(ssb)", ("fn-lock", "1", True)), ("0",))
                        self.assertEqual(invoke(first, "SetModifierOverride", "(bb)", (True, True)), (True,))
                        self.assertEqual(invoke(first, "GetModifierOverride", "()", ()), (True, True, "1", ""))
                        self.assertEqual(invoke(second, "GetModifierOverride", "()", ()), (False, False, "1", ""))
                        self.assertEqual(Sysfs(root).read("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock"), "0")
                        self.assertEqual(invoke(first, "SetControl", "(ssb)", ("cpu-boost", "0", True)), ("1",))
                        self.assertEqual(invoke(first, "RestoreControl", "(sb)", ("fn-lock", True)), ("0",))
                        self.assertEqual(invoke(first, "SetMediaFnLock", "(b)", (True,)), (True,))
                        self.assertEqual(invoke(first, "GetModifierOverride", "()", ()), (True, True, "1", ""))
                        self.assertEqual(invoke(first, "SetMediaFnLock", "(b)", (False,)), (False,))
                        self.assertEqual(invoke(first, "SetControl", "(ssb)", ("fn-lock", "1", True)), ("0",))
                        self.assertEqual(len(authorizations), 1)
                        self.assertEqual(authorizations[0], (("system-bus-name", {"name": first_name}), ADMIN_ACTION, 1))
                        self.assertEqual(helper.authorized_senders[first_name], os.getuid())
                        with self.assertRaises(GLib.Error):
                            invoke(first, "SetControl", "(ssb)", ("/proc/acpi/call", "1", True))
                        self.assertEqual(len(authorizations), 1)
                        with self.assertRaisesRegex(GLib.Error, "denied"):
                            invoke(second, "SetControl", "(ssb)", ("fn-lock", "1", False))
                        self.assertNotIn(second.get_unique_name(), helper.authorized_senders)
                        self.assertEqual(invoke(second, "Unlock", "(b)", (True,)), (True,))
                        with self.assertRaisesRegex(GLib.Error, "No original value"):
                            invoke(second, "RestoreControl", "(sb)", ("cpu-boost", True))
                        self.assertEqual(len(authorizations), 3)
                        first.close_sync(None)
                        deadline = time.monotonic() + 2
                        while first_name in helper.authorized_senders and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertNotIn(first_name, helper.authorized_senders)
                        self.assertFalse(any(owner == first_name for owner, _ in helper.writer.originals))
                        self.assertEqual(Sysfs(root).read("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock"), "1")
                        self.assertFalse(helper.modifiers.owners)
                        invoke(second, "SetControl", "(ssb)", ("fn-lock", "0", False))
                        self.assertEqual(invoke(second, "SetMediaFnLock", "(b)", (True,)), (True,))
                        second.close_sync(None)
                        deadline = time.monotonic() + 2
                        while helper.media.owners and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertFalse(helper.media.owners)
                        self.assertEqual(Sysfs(root).read("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock"), "0")
                        completed.append(True)
                    except BaseException as error:
                        failures.append(error)
                    finally:
                        for client in clients:
                            if not client.is_closed():
                                client.close_sync(None)
                        GLib.idle_add(loop.quit)
                thread = threading.Thread(target=exercise, daemon=True)
                timeout = GLib.timeout_add_seconds(15, loop.quit)
                thread.start()
                loop.run()
                GLib.source_remove(timeout)
                thread.join(timeout=2)
                helper.pool.shutdown(wait=True)
                helper.modifiers.close()
                provider.close_sync(None)
                if failures:
                    raise failures[0]
                self.assertEqual(completed, [True], "Private D-Bus validation timed out")
            finally:
                daemon.terminate()
                daemon.wait(timeout=5)
