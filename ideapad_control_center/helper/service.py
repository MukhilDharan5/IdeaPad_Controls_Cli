"""D-Bus activated helper; admin access is scoped to one live app connection."""
from concurrent.futures import ThreadPoolExecutor
import os
import signal

from gi.repository import Gio, GLib

from .. import APP_ID
from ..integrations.dbus import call, names
from .gamezone import GameZoneFirmware
from .writer import CONTROLS, ValidatedWriter
from .modifiers import ModifierOverride
from .media import MediaFnLock

BUS_NAME = APP_ID + ".Helper"
OBJECT_PATH = "/io/github/ideapadcontrolcenter/Helper"
ADMIN_ACTION = APP_ID + ".manage-hardware"
XML = f"""<node><interface name="{BUS_NAME}">
<method name="Unlock"><arg type="b" direction="in" name="interactive"/>
<arg type="b" direction="out" name="unlocked"/></method>
<method name="SetModifierOverride"><arg type="b" direction="in" name="enabled"/>
<arg type="b" direction="in" name="interactive"/><arg type="b" direction="out" name="enabled"/></method>
<method name="GetModifierOverride"><arg type="b" direction="out" name="enabled"/>
<arg type="b" direction="out" name="paused"/><arg type="s" direction="out" name="logical_value"/>
<arg type="s" direction="out" name="error"/></method>
<method name="SetMediaFnLock"><arg type="b" direction="in" name="active"/>
<arg type="b" direction="out" name="changed"/></method>
<method name="GetFirmwareMode"><arg type="s" direction="out" name="mode"/></method>
<method name="SetFirmwareMode"><arg type="s" direction="in" name="mode"/>
<arg type="b" direction="in" name="interactive"/>
<arg type="s" direction="out" name="active"/></method>
<method name="SetControl"><arg type="s" direction="in" name="control"/>
<arg type="s" direction="in" name="value"/><arg type="b" direction="in" name="interactive"/>
<arg type="s" direction="out" name="previous"/></method>
<method name="RestoreControl"><arg type="s" direction="in" name="control"/>
<arg type="b" direction="in" name="interactive"/><arg type="s" direction="out" name="restored"/></method>
</interface></node>"""


class Helper:
    def __init__(self, bus):
        self.bus = bus
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="polkit-helper")
        self.writer = ValidatedWriter(profile_managed=self.managed)
        self.gamezone = GameZoneFirmware(self.writer.fs)
        self.modifiers = ModifierOverride(self.writer)
        self.media = MediaFnLock(self.writer)
        self.authorized_senders = {}
        self.loop = GLib.MainLoop()
        self.bus.register_object(OBJECT_PATH, Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], self.invoke, None, None)
        self.bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                                 "/org/freedesktop/DBus", None, Gio.DBusSignalFlags.NONE, self.owner_changed)

    def managed(self):
        owned = names(self.bus)
        if any(n in owned for n in ("net.hadess.PowerProfiles", "org.freedesktop.UPower.PowerProfiles", "com.redhat.tuned", "org.tlp.TLP")):
            return True
        return os.path.exists("/run/tlp/last_pwr")

    def owner_changed(self, bus, sender, path, iface, signal, params):
        name, old, new = params.unpack()
        if name.startswith(":") and old and not new:
            try:
                self.media.forget(name)
                self.modifiers.forget(name)
            except (OSError, ValueError):
                pass
            self.pool.submit(self.forget, name)

    def forget(self, sender):
        self.authorized_senders.pop(sender, None)
        try:
            self.media.forget(sender)
            self.modifiers.forget(sender)
        finally:
            self.writer.forget(sender)

    def sender_uid(self, sender):
        if not sender.startswith(":"):
            raise ValueError("A unique application connection is required")
        return call(self.bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                    "GetConnectionUnixUser", GLib.Variant("(s)", (sender,)))[0]

    def authorize(self, sender, interactive):
        uid = self.sender_uid(sender)
        if self.authorized_senders.get(sender) == uid:
            return
        subject = ("system-bus-name", {"name": GLib.Variant("s", sender)})
        # CheckAuthorization returns ONE output argument containing a (bba{ss})
        # struct. Gio unpacks the method reply as ((authorized, challenge, details),).
        (authorized, _, _), = call(self.bus, "org.freedesktop.PolicyKit1", "/org/freedesktop/PolicyKit1/Authority",
            "org.freedesktop.PolicyKit1.Authority", "CheckAuthorization",
            GLib.Variant("((sa{sv})sa{ss}us)", (subject, ADMIN_ACTION, {}, 1 if interactive else 0, "")), timeout=120000)
        if not authorized:
            raise PermissionError("Administrator authorization was denied or cancelled")
        # A disconnected caller must never acquire a saved admin session.
        if self.sender_uid(sender) != uid:
            raise PermissionError("The application connection changed during authorization")
        self.authorized_senders[sender] = uid

    def invoke(self, bus, sender, path, interface, method, params, invocation):
        self.pool.submit(self.execute, sender, method, params.unpack(), invocation)

    def execute(self, sender, method, args, invocation):
        try:
            if method == "SetMediaFnLock":
                self.authorize(sender, False)
                changed = self.media.set_active(sender, args[0])
                GLib.idle_add(invocation.return_value, GLib.Variant("(b)", (changed,)))
                return
            if method == "GetModifierOverride":
                GLib.idle_add(invocation.return_value, GLib.Variant("(bbss)", self.modifiers.status(sender)))
                return
            if method == "SetModifierOverride":
                self.authorize(sender, args[1])
                enabled = self.modifiers.set_enabled(sender, args[0])
                GLib.idle_add(invocation.return_value, GLib.Variant("(b)", (enabled,)))
                return
            if method == "Unlock":
                self.authorize(sender, args[0])
                GLib.idle_add(invocation.return_value, GLib.Variant("(b)", (True,)))
                return
            if method == "GetFirmwareMode":
                GLib.idle_add(invocation.return_value, GLib.Variant("(s)", (self.gamezone.read(),)))
                return
            if method == "SetFirmwareMode":
                self.authorize(sender, args[1])
                mode = self.gamezone.set(args[0])
                GLib.idle_add(invocation.return_value, GLib.Variant("(s)", (mode,)))
                return
            key = args[0]
            if key not in CONTROLS or method not in ("SetControl", "RestoreControl"):
                raise ValueError("Unsupported operation")
            self.authorize(sender, args[-1])
            value = self.writer.set(sender, key, args[1]) if method == "SetControl" else self.writer.restore(sender, key)
            GLib.idle_add(invocation.return_value, GLib.Variant("(s)", (value,)))
        except (ValueError, PermissionError, OSError, GLib.Error) as error:
            # Do not return file contents, paths supplied by callers, or arbitrary exceptions.
            message = str(error) if isinstance(error, (ValueError, PermissionError)) else "The authorized operation failed; the interface may have changed"
            GLib.idle_add(invocation.return_dbus_error, BUS_NAME + ".Failed", message)


def main():
    if os.geteuid() != 0:
        raise SystemExit("The helper must be started by the system D-Bus service")
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    helper = Helper(bus)
    owner = Gio.bus_own_name_on_connection(bus, BUS_NAME, Gio.BusNameOwnerFlags.NONE, None, None)
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, helper.loop.quit)
    try:
        helper.loop.run()
    finally:
        for manager in (helper.media, helper.modifiers):
            try:
                manager.close()
            except (OSError, ValueError):
                pass
        helper.pool.shutdown(wait=True, cancel_futures=True)
        Gio.bus_unown_name(owner)


if __name__ == "__main__":
    main()
