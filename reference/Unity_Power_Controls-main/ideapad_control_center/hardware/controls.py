from gi.repository import Gio, GLib

from .. import APP_ID
from ..integrations.dbus import call, connection, names

HELPER = APP_ID + ".Helper"
PATH = "/io/github/ideapadcontrolcenter/Helper"


def helper_available():
    try:
        bus = connection()
        activatable = call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListActivatableNames")[0]
        return HELPER in set(names(bus) + activatable)
    except GLib.Error:
        return False


def invoke(method, arguments, interactive, full_reply=False):
    try:
        reply = connection().call_sync(HELPER, PATH, HELPER, method, arguments, None,
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION if interactive else Gio.DBusCallFlags.NONE,
            125000 if interactive else 3000, None).unpack()
        return reply if full_reply else reply[0]
    except GLib.Error as error:
        if Gio.DBusError.get_remote_error(error) == HELPER + ".Failed":
            # PyGObject can retain the original message after strip_remote_error.
            message = error.message.removeprefix("GDBus.Error:" + HELPER + ".Failed: ")
            Gio.DBusError.strip_remote_error(error)
            raise RuntimeError(message) from error
        if Gio.DBusError.get_remote_error(error) == "org.freedesktop.DBus.Error.UnknownMethod":
            raise RuntimeError("Install the latest RPM to enable this hardware control") from error
        raise RuntimeError("The system helper could not be reached or authorization was denied") from error


def unlock_controls(interactive=True):
    return invoke("Unlock", GLib.Variant("(b)", (interactive,)), interactive)


def disconnect_controls():
    # Revoke the helper owner immediately, even with a pending action worker.
    connection().close_sync(None)


def set_control(key, value, interactive=True):
    return invoke("SetControl", GLib.Variant("(ssb)", (key, value, interactive)), interactive)


def restore_control(key, interactive=True):
    return invoke("RestoreControl", GLib.Variant("(sb)", (key, interactive)), interactive)


def set_modifier_override(enabled, interactive=True):
    return invoke("SetModifierOverride", GLib.Variant("(bb)", (enabled, interactive)), interactive)


def modifier_override_status():
    values = invoke("GetModifierOverride", None, False, full_reply=True)
    return dict(zip(("enabled", "paused", "logical_value", "error"), values))


def set_media_fn_lock(active):
    return invoke("SetMediaFnLock", GLib.Variant("(b)", (active,)), False)
