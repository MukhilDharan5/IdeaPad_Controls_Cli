"""Read-only MPRIS and KWin fullscreen detection. Never reads media metadata."""
import json
from pathlib import Path
import tempfile
import threading
import time
import uuid

from gi.repository import Gio, GLib

from .dbus import call, connection, names

MPRIS = "org.mpris.MediaPlayer2"
MPRIS_PATH = "/org/mpris/MediaPlayer2"
WINDOW_PATH = "/io/github/ideapadcontrolcenter/Fullscreen"
WINDOW_IFACE = "io.github.ideapadcontrolcenter.Fullscreen"
WINDOW_XML = f"""<node><interface name="{WINDOW_IFACE}">
<method name="Report"><arg type="b" direction="in"/>
<arg type="s" direction="in"/><arg type="s" direction="in"/>
</method></interface></node>"""


def app_id(value):
    return Path(str(value)).name.removesuffix(".desktop").lower()


def media_property(bus, name, interface, key, default=None):
    try:
        return call(bus, name, MPRIS_PATH, "org.freedesktop.DBus.Properties", "Get",
                    GLib.Variant("(ss)", (interface, key)), timeout=750)[0]
    except GLib.Error:
        return default


def fullscreen_media(root, player, window=None):
    # Pausing a fullscreen video should not change the keyboard layout.
    if player.get("PlaybackStatus") not in ("Playing", "Paused"):
        return False
    if window is None:
        return root.get("Fullscreen") is True
    fullscreen, desktop, resource = window
    if not fullscreen:
        return False
    identity = app_id(root.get("DesktopEntry", ""))
    return bool(identity and identity in {app_id(desktop), app_id(resource)})


class KWinWindow:
    """A temporary script reports only fullscreen and application identifiers."""
    def __init__(self, bus):
        self.bus = bus
        self.plugin = "ideapad-auto-fn-" + uuid.uuid4().hex
        self.registration = 0
        self.directory = None
        self.state = None
        self.lock = threading.Lock()
        self.owner = ""

    def report(self, bus, sender, path, interface, method, params, invocation):
        if sender != self.owner:
            invocation.return_dbus_error(WINDOW_IFACE + ".Denied", "KWin sender required")
            return
        with self.lock:
            self.state = params.unpack()
        invocation.return_value(None)

    def start(self):
        self.owner = call(self.bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                          "org.freedesktop.DBus", "GetNameOwner",
                          GLib.Variant("(s)", ("org.kde.KWin",)))[0]
        self.registration = self.bus.register_object(WINDOW_PATH,
            Gio.DBusNodeInfo.new_for_xml(WINDOW_XML).interfaces[0], self.report, None, None)
        self.directory = tempfile.TemporaryDirectory(prefix="ideapad-fullscreen-")
        script = Path(self.directory.name) / "fullscreen.js"
        # No captions, URLs, window contents or playback titles cross the bus.
        script.write_text("""
function report() {
    var w = workspace.activeWindow;
    callDBus(SERVICE, PATH, IFACE, "Report", Boolean(w && w.fullScreen),
             w ? String(w.desktopFileName) : "", w ? String(w.resourceClass) : "");
}
function watch(w) {
    w.fullScreenChanged.connect(report);
}
workspace.windowList().forEach(watch);
workspace.windowAdded.connect(watch);
workspace.windowActivated.connect(report);
workspace.windowRemoved.connect(report);
workspace.currentDesktopChanged.connect(report);
report();
""".replace("SERVICE", json.dumps(self.bus.get_unique_name()))
            .replace("PATH", json.dumps(WINDOW_PATH)).replace("IFACE", json.dumps(WINDOW_IFACE)))
        try:
            index = call(self.bus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript",
                         GLib.Variant("(ss)", (str(script), self.plugin)))[0]
            if index < 0:
                raise RuntimeError("KWin could not load fullscreen detection")
            call(self.bus, "org.kde.KWin", f"/Scripting/Script{index}", "org.kde.kwin.Script", "run")
        except Exception:
            self.close()
            raise

    def read(self):
        with self.lock:
            return self.state

    def close(self):
        try:
            if self.registration:
                call(self.bus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript",
                     GLib.Variant("(s)", (self.plugin,)))
        except GLib.Error:
            pass
        finally:
            if self.registration:
                self.bus.unregister_object(self.registration)
                self.registration = 0
            if self.directory:
                self.directory.cleanup()
                self.directory = None


class MediaService:
    def __init__(self):
        self.kwin = None
        self.retry_at = 0

    def read(self):
        try:
            bus = connection(False)
            owned = names(bus)
            error = ""
            kde = "org.kde.KWin" in owned
            if self.kwin and (not kde or self.kwin.owner not in owned):
                self.close()
            if kde and not self.kwin and time.monotonic() >= self.retry_at:
                watcher = KWinWindow(bus)
                try:
                    watcher.start()
                    self.kwin = watcher
                except (GLib.Error, OSError, RuntimeError):
                    self.retry_at = time.monotonic() + 30
            window = self.kwin.read() if self.kwin else None
            if kde and window is None:
                error = "Waiting for KDE fullscreen detection; players can also report fullscreen directly"
            elif not kde:
                error = "Browser fullscreen detection requires KDE Plasma; other desktops use the player's fullscreen report"
            if window is not None and not window[0]:
                return False, ""
            for name in owned:
                if not name.startswith(MPRIS + "."):
                    continue
                root = {"DesktopEntry": media_property(bus, name, MPRIS, "DesktopEntry", "")}
                if window is None:
                    root["Fullscreen"] = media_property(bus, name, MPRIS, "Fullscreen", False)
                player = {"PlaybackStatus": media_property(bus, name, MPRIS + ".Player", "PlaybackStatus")}
                if fullscreen_media(root, player, window):
                    return True, ""
            return False, error
        except GLib.Error:
            return False, "Media detection is unavailable; check the desktop session bus"

    def close(self):
        if self.kwin:
            self.kwin.close()
            self.kwin = None
