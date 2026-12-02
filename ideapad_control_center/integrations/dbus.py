"""Synchronous D-Bus primitives used exclusively by worker threads."""
import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib


def connection(system=True):
    return Gio.bus_get_sync(Gio.BusType.SYSTEM if system else Gio.BusType.SESSION, None)


def call(bus, name, path, interface, method, params=None, timeout=2500):
    return bus.call_sync(name, path, interface, method, params, None,
                         Gio.DBusCallFlags.NONE, timeout, None).unpack()


def names(bus):
    return call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                "org.freedesktop.DBus", "ListNames")[0]


def properties(bus, name, path, interface):
    return call(bus, name, path, "org.freedesktop.DBus.Properties", "GetAll",
                GLib.Variant("(s)", (interface,)))[0]
