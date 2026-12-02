import tarfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
name = "ideapad-control-center-0.1.0"
(root / "build").mkdir(exist_ok=True)
with tarfile.open(root / "build" / (name + ".tar.gz"), "w:gz") as archive:
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in ("build", ".git", ".agents", ".codex", ".aws", "__pycache__") for part in relative.parts):
            continue
        if path.is_file():
            archive.add(path, arcname=str(Path(name) / relative))
print(root / "build" / (name + ".tar.gz"))
