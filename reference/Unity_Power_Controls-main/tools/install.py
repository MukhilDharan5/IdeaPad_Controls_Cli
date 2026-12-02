#!/usr/bin/python3
"""RPM-friendly, dependency-free staging installer. Never invokes sudo."""
import argparse
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent.parent
APP_ID = "io.github.ideapadcontrolcenter.IdeapadControlCenter"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--destdir", default="")
    parser.add_argument("--prefix", default="/usr")
    parser.add_argument("--compile-schemas", action="store_true")
    args = parser.parse_args()
    destination = Path(args.destdir or "/")
    prefix = Path(args.prefix)
    if not prefix.is_absolute():
        parser.error("--prefix must be absolute")
    share = str(prefix / "share/ideapad-control-center")

    def target(path):
        return destination / str(path).lstrip("/")

    def copy(source, path, mode=0o644):
        path = target(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / source, path)
        path.chmod(mode)

    for source in (ROOT / "ideapad_control_center").rglob("*.py"):
        copy(source.relative_to(ROOT), Path(share) / source.relative_to(ROOT))
    for executable, module, base in (("ideapad-control-center", "ideapad_control_center", "bin"),
                                     ("ideapad-control-center-api", "ideapad_control_center.api.client", "bin"),
                                     ("ideapad-control-center-helper", "ideapad_control_center.helper.service", "libexec")):
        path = target(prefix / base / executable)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/usr/bin/python3 -I\nimport runpy, sys\nsys.path.insert(0, " + repr(share) + ")\nrunpy.run_module(" + repr(module) + ", run_name='__main__')\n")
        path.chmod(0o755)
    mapping = {
        APP_ID + ".desktop": prefix / "share/applications",
        APP_ID + ".metainfo.xml": prefix / "share/metainfo",
        APP_ID + ".gschema.xml": prefix / "share/glib-2.0/schemas",
        APP_ID + ".policy": prefix / "share/polkit-1/actions",
        APP_ID + ".Helper.service": prefix / "share/dbus-1/system-services",
        APP_ID + ".Helper.conf": prefix / "share/dbus-1/system.d",
        "ideapad-control-center-helper.service": prefix / "lib/systemd/system",
    }
    for filename, directory in mapping.items():
        copy("data/" + filename, directory / filename)
    copy("data/icons/hicolor/scalable/apps/" + APP_ID + ".svg", prefix / "share/icons/hicolor/scalable/apps" / (APP_ID + ".svg"))
    for filename in ("api.md", "openapi.json"):
        copy("docs/" + filename, prefix / "share/doc/ideapad-control-center" / filename)
    if args.compile_schemas:
        subprocess.run(["glib-compile-schemas", "--strict", str(target(prefix / "share/glib-2.0/schemas"))], check=True)


if __name__ == "__main__":
    main()
