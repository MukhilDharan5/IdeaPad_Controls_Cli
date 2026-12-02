#!/usr/bin/python3
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ideapad_control_center.diagnostics import report
from ideapad_control_center.hardware.discovery import discover
from ideapad_control_center.hardware.monitor import Reader
from ideapad_control_center.integrations.display import DisplayService
from ideapad_control_center.integrations.power import PowerService

parser = argparse.ArgumentParser(description="Export an allowlisted, read-only hardware diagnostic report")
parser.add_argument("--output", type=Path)
args = parser.parse_args()
hardware = discover()
snapshot = Reader(hardware).read({"battery", "cpu", "gpu", "thermal"})
snapshot.power = PowerService().read()
snapshot.display = DisplayService().read()
text = json.dumps(report(hardware, snapshot), indent=2) + "\n"
if args.output:
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text)
else:
    print(text, end="")
