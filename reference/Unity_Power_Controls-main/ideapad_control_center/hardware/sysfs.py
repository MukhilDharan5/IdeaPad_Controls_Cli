"""Small, defensive sysfs reader. Does not read PCI config or NVIDIA ioctls."""
from pathlib import Path
import math


class Sysfs:
    def __init__(self, root="/sys"):
        self.root = Path(root)

    def path(self, relative):
        return self.root / relative.lstrip("/")

    def read(self, relative, default=None):
        try:
            return self.path(relative).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            return default

    def number(self, relative, scale=1):
        try:
            value = float(self.read(relative)) / scale
            return value if math.isfinite(value) else None
        except (TypeError, ValueError, OverflowError):
            return None

    def glob(self, pattern):
        return sorted(self.root.glob(pattern))

    def relative(self, path):
        return str(Path(path).relative_to(self.root))

    def suspended(self, path):
        """Check runtime PM before reading sensors under a PCI device."""
        resolved = Path(path).resolve()
        for parent in (resolved, *resolved.parents):
            if parent == self.root.parent:
                break
            status = parent / "power/runtime_status"
            try:
                if status.read_text().strip() in ("suspended", "suspending"):
                    return True
            except OSError:
                pass
        return False
