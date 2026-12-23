"""Build a self-contained Python executable from this checkout without installing anything."""
from pathlib import Path
import shutil
import tempfile
import zipapp

ROOT = Path(__file__).resolve().parents[1]


def build():
    target = ROOT / "dist" / "sidetalk"
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        archive = Path(folder) / "sidetalk"
        source = Path(folder) / "src"
        package = source / "sidetalk_core"
        package.mkdir(parents=True)
        for module in (ROOT / "sidetalk_core").glob("*.py"):
            shutil.copyfile(module, package / module.name)
        shutil.copyfile(ROOT / "sidetalk", source / "__main__.py")
        shutil.copyfile(ROOT / "LICENSE", source / "LICENSE")
        zipapp.create_archive(source, target=archive, interpreter="/usr/bin/env python3")
        archive.replace(target)
    print(target)


if __name__ == "__main__":
    build()
