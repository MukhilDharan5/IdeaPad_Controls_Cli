from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Metric:
    value: Any = None
    unit: str = ""
    source: str = ""
    calculated: bool = False
    reason: str = "Not exposed by the kernel"

    def text(self, digits=1):
        if self.value is None:
            return "Unavailable"
        if isinstance(self.value, bool):
            return "On" if self.value else "Off"
        if isinstance(self.value, (int, float)):
            return f"{self.value:,.{digits}f}{(' ' + self.unit) if self.unit else ''}"
        return str(self.value)


@dataclass(frozen=True)
class Capability:
    key: str
    title: str
    available: bool
    path: str = ""
    reason: str = ""
    choices: tuple[str, ...] = ()


@dataclass
class Hardware:
    model: str = "Unknown laptop"
    product: str = ""
    vendor: str = ""
    bios: str = "Unavailable"
    kernel: str = ""
    supported_model: bool = False
    drivers: list[str] = field(default_factory=list)
    capabilities: dict[str, Capability] = field(default_factory=dict)
    gpus: list[dict] = field(default_factory=list)
    sensors: list[dict] = field(default_factory=list)

    def report(self):
        return asdict(self)


@dataclass
class Snapshot:
    metrics: dict[str, Metric] = field(default_factory=dict)
    power: dict = field(default_factory=dict)
    display: dict = field(default_factory=dict)
    controls: dict = field(default_factory=dict)
    utility: dict = field(default_factory=dict)
    timestamp: float = 0

    def get(self, key):
        return self.metrics.get(key, Metric(reason="Not sampled on this page"))
