"""Verify the local release metadata. --write refreshes only the generated documentation."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sidetalk_core import RELEASES, __version__

START = "<!-- releases:start -->"
END = "<!-- releases:end -->"


def release_table():
    lines = [START, "| Version | Status | Highlights |", "| --- | --- | --- |"]
    for entry in RELEASES[:3]:
        version = entry["version"]
        anchor = "v" + version.replace(".", "")
        lines.append(f"| [v{version}](CHANGELOG.md#{anchor}) | {entry['status']} | {entry['summary']} |")
    return "\n".join([*lines, END])


def changelog():
    lines = ["# Sidetalk release notes", "",
             "Run `sidetalk version --history` for these notes offline. "
             "See the [upgrade guide](README.md#updating-sidetalk) before switching versions.", ""]
    for entry in RELEASES:
        lines.extend([f"## v{entry['version']}", "", f"**{entry['status']}**", "", entry["summary"], ""])
        lines.extend("- " + line for line in entry["notes"])
        lines.extend(["", entry["upgrade"], ""])
    return "\n".join(lines)


def check(write=False, tag=None):
    if tag and tag != f"v{__version__}":
        raise SystemExit("Tag and package version differ.")
    versions = [entry["version"] for entry in RELEASES]
    if not all(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v) for v in versions):
        raise SystemExit("Expected major.minor.patch versions.")
    numbers = [tuple(map(int, v.split("."))) for v in versions]
    if versions[0] != __version__ or numbers != sorted(set(numbers), reverse=True):
        raise SystemExit("Release notes must be unique and newest first.")
    app = subprocess.check_output([sys.executable, str(ROOT / "sidetalk"), "--version"], text=True)
    if app.strip() != f"sidetalk {__version__}":
        raise SystemExit("The launcher version differs from the package.")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if readme.count(START) != 1 or readme.count(END) != 1 or readme.index(START) > readme.index(END):
        raise SystemExit("Expected one release table in README.md.")
    readme = readme.split(START)[0] + release_table() + readme.split(END)[1]
    readme = re.sub(r"(?m)^SIDETALK [0-9.]+ ", f"SIDETALK {__version__} ", readme)
    for name, content in (("README.md", readme), ("CHANGELOG.md", changelog())):
        path = ROOT / name
        if write:
            path.write_text(content, encoding="utf-8")
        elif not path.exists() or path.read_text(encoding="utf-8") != content:
            raise SystemExit(f"{name} needs a refresh. Run python3 scripts/check_release.py --write")
    print(f"Sidetalk {__version__} matches the launcher, README and changelog.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--tag")
    args = parser.parse_args()
    check(args.write, args.tag)
