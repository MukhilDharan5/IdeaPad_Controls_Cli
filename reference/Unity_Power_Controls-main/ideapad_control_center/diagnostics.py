"""Allowlisted report: no serial numbers, user names, EDID or network details."""
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path

from . import VERSION


def report(hardware, snapshot):
    power = {k: snapshot.power.get(k) for k in ("available", "active", "profiles", "driver", "degraded", "reason")}
    displays = [dict(connector=o["name"], mode=o.get("current"), scale=o.get("scale"))
                for o in snapshot.display.get("outputs", [])]
    return dict(application_version=VERSION, generated_at=datetime.now(timezone.utc).isoformat(),
        hardware=hardware.report(), metrics={k: asdict(v) for k, v in snapshot.metrics.items()},
        controls=snapshot.controls, power_service=power, displays=displays,
        privacy="No serial numbers, account names, hostnames, EDID, network details or environment variables collected")


def export(path, hardware, snapshot):
    Path(path).write_text(json.dumps(report(hardware, snapshot), indent=2) + "\n")


class EventLog:
    """Bounded, in-memory operational log; deliberately excludes raw exceptions."""
    def __init__(self):
        self.events = []

    def add(self, category, message):
        self.events.append(dict(time=datetime.now(timezone.utc).isoformat(), category=category, message=message))
        self.events = self.events[-200:]

    def export(self, path):
        Path(path).write_text(json.dumps(dict(events=self.events), indent=2) + "\n")
