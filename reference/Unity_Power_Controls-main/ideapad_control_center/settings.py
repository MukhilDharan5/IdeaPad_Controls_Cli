import os
from pathlib import Path

from gi.repository import Gio

from . import APP_ID, APP_NAME


def load_settings():
    source = Gio.SettingsSchemaSource.get_default()
    local = Path(__file__).resolve().parent.parent / "build/schemas"
    if (local / "gschemas.compiled").exists():
        source = Gio.SettingsSchemaSource.new_from_directory(str(local), source, False)
    schema = source.lookup(APP_ID, True) if source else None
    if schema is None:
        raise RuntimeError("GSettings schema is missing. Launch with ./run-dev or install the RPM.")
    return Gio.Settings.new_full(schema, None, None)


def autostart_path():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart" / (APP_ID + ".desktop")


def set_autostart(enabled):
    path = autostart_path()
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"[Desktop Entry]\nType=Application\nName={APP_NAME}\n"
                        "Exec=ideapad-control-center --background\nIcon=" + APP_ID + "\n"
                        "X-GNOME-Autostart-enabled=true\nNoDisplay=true\n")
    else:
        path.unlink(missing_ok=True)
