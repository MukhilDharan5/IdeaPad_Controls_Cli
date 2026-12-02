import sys
import os

from . import APP_NAME

if os.geteuid() == 0:
    raise SystemExit(f"Run {APP_NAME} as an ordinary user; only the separate system helper may run as root.")

from .app import Application

raise SystemExit(Application().run(sys.argv))
