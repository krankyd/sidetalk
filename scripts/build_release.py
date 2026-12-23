"""Build and verify local release files without publishing or changing Git refs."""
from email.parser import BytesParser
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from zipfile import ZipFile

from check_release import ROOT, __version__, check
from build_zipapp import build


def anonymize(source):
    """Rewrite the source archive without the local account and group names."""
    clean = source.with_name(source.name + ".tmp")
    with tarfile.open(source) as old, tarfile.open(clean, "w:gz", format=tarfile.PAX_FORMAT) as new:
        for entry in old:
            entry.uid = entry.gid = 0
            entry.uname = entry.gname = ""
            new.addfile(entry, old.extractfile(entry) if entry.isfile() else None)
    clean.replace(source)


def verify(app, wheel, source):
    expected = {str(p.relative_to(ROOT)): p.read_bytes()
                for p in (ROOT / "sidetalk_core").glob("*.py")}
    license_data = (ROOT / "LICENSE").read_bytes()
    with ZipFile(app) as archive, ZipFile(wheel) as package, tarfile.open(source) as tar:
        metadata = f"sidetalk-{__version__}.dist-info"
        info = BytesParser().parsebytes(package.read(metadata + "/METADATA"))
        if info["Version"] != __version__ or info.get_all("Requires-Dist"):
            raise SystemExit("Unexpected wheel version or runtime dependencies.")
        prefix = f"sidetalk-{__version__}/"
        if any(e.uid or e.gid or e.uname or e.gname for e in tar):
            raise SystemExit("Source archive contains local account details.")
        if (archive.read("LICENSE") != license_data or
                package.read(metadata + "/licenses/LICENSE") != license_data or
                tar.extractfile(prefix + "LICENSE").read() != license_data):
            raise SystemExit("License mismatch.")
        for name, data in expected.items():
            if any(contents != data for contents in (
                    archive.read(name), package.read(name), tar.extractfile(prefix + name).read())):
                raise SystemExit(f"Module differs from source: {name}")
        for name in ("CHANGELOG.md", "README.md", "SECURITY.md"):
            if tar.extractfile(prefix + name).read() != (ROOT / name).read_bytes():
                raise SystemExit(f"Missing or outdated release document: {name}")
    version = subprocess.check_output([sys.executable, str(app), "--version"], text=True)
    if version.strip() != "sidetalk " + __version__:
        raise SystemExit("Executable version mismatch.")


def main():
    check()
    from setuptools import build_meta

    os.chdir(ROOT)
    build()
    dist = ROOT / "dist"
    with tempfile.TemporaryDirectory(dir=dist) as folder:
        stage = Path(folder)
        app = stage / f"sidetalk-{__version__}.pyz"
        shutil.copy2(dist / "sidetalk", app)
        # Build from the source archive, independent of any stale local build/lib.
        source = stage / build_meta.build_sdist(folder)
        anonymize(source)
        with tarfile.open(source) as tar:
            for entry in tar:
                if not entry.isfile():
                    continue
                rel = Path(entry.name)
                if rel.is_absolute() or ".." in rel.parts:
                    raise SystemExit("Unexpected archive path.")
                target = stage / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(entry).read())
        os.chdir(stage / f"sidetalk-{__version__}")
        try:
            wheel = stage / subprocess.check_output([
                sys.executable, "-c",
                "import setuptools.build_meta as b, sys; print(b.build_wheel(sys.argv[1]))",
                folder], text=True).splitlines()[-1]
        finally:
            os.chdir(ROOT)
        verify(app, wheel, source)
        files = [app, wheel, source]
        sums = stage / f"sidetalk-{__version__}-SHA256SUMS"
        sums.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                                for p in files), encoding="ascii")
        for path in files + [sums]:
            path.replace(dist / path.name)
            print(f"Verified dist/{path.name}")


if __name__ == "__main__":
    main()
