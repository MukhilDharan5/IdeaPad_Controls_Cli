"""Build on a native temporary filesystem; retain packages and logs in build/."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent.parent
subprocess.run([sys.executable, str(root / "tools/dist.py")], check=True)
destination = root / "build/packages"
destination.mkdir(parents=True, exist_ok=True)
log_path = root / "build/rpm-build.log"
with tempfile.TemporaryDirectory(prefix="ideapad-rpm-") as directory:
    top = Path(directory)
    for name in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
        (top / name).mkdir()
    shutil.copyfile(root / "build/ideapad-control-center-0.1.0.tar.gz", top / "SOURCES/ideapad-control-center-0.1.0.tar.gz")
    with log_path.open("w") as log:
        result = subprocess.run(["rpmbuild", "-ba", "--define", f"_topdir {top}",
                                 "--define", f"_tmppath {top}", str(root / "packaging/ideapad-control-center.spec")],
                                stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        print(log_path.read_text()[-10000:], file=sys.stderr)
        raise SystemExit(result.returncode)
    for source in [*top.glob("RPMS/**/*.rpm"), *top.glob("SRPMS/*.rpm")]:
        path = destination / source.name
        shutil.copyfile(source, path)
        print(path)
print("Build log:", log_path)
