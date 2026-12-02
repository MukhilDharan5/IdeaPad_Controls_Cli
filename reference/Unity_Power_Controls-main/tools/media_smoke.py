"""KDE fullscreen/MPRIS integration check with a fake player; no hardware writes."""
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

from ideapad_control_center.async_utils import Worker
from ideapad_control_center.integrations.dbus import call, connection
from ideapad_control_center.integrations.media import MediaService, MPRIS, MPRIS_PATH

app_id = "io.github.ideapadcontrolcenter.MediaSmoke.p" + str(os.getpid())
app = Gtk.Application(application_id=app_id)
service, worker = MediaService(), Worker()
window = None
stage = 0
busy = False
started = time.monotonic()
failures = []
registrations = []
bus = None


def get_property(bus, sender, path, interface, name):
    if name == "DesktopEntry":
        return GLib.Variant("s", app_id)
    if name == "Fullscreen":
        # Mimic browsers which omit the fullscreen report or always return false.
        return GLib.Variant("b", False)
    return GLib.Variant("s", "Paused" if stage == 2 else "Playing")


def finish(error=None):
    if error:
        failures.append(str(error))
        print("FAIL:", error, flush=True)
    worker.close(service.close)
    if bus:
        for registration in registrations:
            bus.unregister_object(registration)
        call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
             "ReleaseName", GLib.Variant("(s)", (MPRIS + ".ideapadSmoke",)))
    app.quit()


def sampled(result):
    global busy, stage
    busy = False
    detected, error = result
    if stage == 0 and service.kwin and service.kwin.read() is not None:
        assert not detected, "Windowed player triggered fullscreen media"
        print("PASS: windowed player stays off", flush=True)
        stage = 1
        window.fullscreen()
    elif stage == 1 and detected:
        print("PASS: real KWin fullscreen window matches MPRIS player", flush=True)
        stage = 2
    elif stage == 2 and detected:
        print("PASS: paused fullscreen media remains detected", flush=True)
        stage = 3
        window.unfullscreen()
    elif stage == 3 and not detected:
        print("PASS: exiting fullscreen clears media state", flush=True)
        finish()


def poll():
    global busy
    if time.monotonic() - started > 20:
        finish(RuntimeError("Fullscreen detection timed out at stage " + str(stage)))
        return GLib.SOURCE_REMOVE
    if not busy:
        busy = True
        worker.submit(service.read, sampled, finish)
    return GLib.SOURCE_CONTINUE


def activate(app):
    global window, bus
    bus = connection(False)
    call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
         "RequestName", GLib.Variant("(su)", (MPRIS + ".ideapadSmoke", 4)))
    for interface, props in ((MPRIS, '<property name="DesktopEntry" type="s" access="read"/>'
                                       '<property name="Fullscreen" type="b" access="read"/>'),
                             (MPRIS + ".Player", '<property name="PlaybackStatus" type="s" access="read"/>')):
        xml = f'<node><interface name="{interface}">{props}</interface></node>'
        registrations.append(bus.register_object(MPRIS_PATH, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0],
                                                 None, get_property, None))
    window = Gtk.ApplicationWindow(application=app, title="Fullscreen media validation", default_width=600, default_height=360)
    window.set_child(Gtk.Label(label="Testing fullscreen detection with a simulated media player.\nFn Lock and hardware remain unchanged."))
    window.present()
    GLib.timeout_add(500, poll)


app.connect("activate", activate)
status = app.run([sys.argv[0]])
raise SystemExit(1 if failures or stage != 3 else status)
