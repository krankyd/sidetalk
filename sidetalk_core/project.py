"""Git discovery and canonical names shared between linked worktrees."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import unicodedata


class Problem(Exception):
    """An actionable CLI error."""


class Conflict(Problem):
    """An ownership conflict. The caller may work on unrelated files."""


def agent_name(value):
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", value):
        raise Problem("Use a lower-case name starting with a letter (up to 40 characters).")
    return value


def clean(text, limit=8000):
    text = "".join(c for c in text if c.isprintable() or c in "\n\t").strip()
    if not text or len(text) > limit:
        raise Problem(f"Enter between 1 and {limit} printable characters.")
    return text


def git(cwd, *args, optional=False):
    # Ignore inherited repository overrides, especially when auditing a peer.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    result = subprocess.run(
        ["git", "-C", str(cwd), "-c", "core.fsmonitor=false", *args],
        capture_output=True, env=env, timeout=10
    )
    if result.returncode:
        if optional and result.returncode == 1:
            return ""
        raise Problem(os.fsdecode(result.stderr).strip() or "Git command failed.")
    return os.fsdecode(result.stdout).removesuffix("\n")


def private_home():
    home = Path(os.environ.get("SIDETALK_HOME") or f"/tmp/sidetalk-{os.getuid()}")
    if not home.is_absolute():
        raise Problem("SIDETALK_HOME must be absolute.")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = home.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Problem(f"Choose a private SIDETALK_HOME owned by you with mode 0700 ({home}).")
    return home.resolve()


class Project:
    def __init__(self, cwd):
        self.cwd = Path(cwd).resolve()
        info = git(self.cwd, "rev-parse", "--path-format=absolute",
                   "--show-toplevel", "--git-common-dir").splitlines()
        if len(info) != 2:
            raise Problem("Use a Git worktree without line breaks in its path.")
        self.root, self.common = (Path(item).resolve() for item in info)
        self.key = hashlib.sha256(os.fsencode(self.common)).hexdigest()
        self.ignorecase = git(self.root, "config", "--bool", "core.ignorecase",
                              optional=True) == "true"

    def branch(self):
        branch = git(self.root, "symbolic-ref", "-q", "--short", "HEAD", optional=True)
        return branch or git(self.root, "rev-parse", "--short", "HEAD")

    def paths(self, values, *, resources=True):
        """Exact paths only. Do not mistake a directory claim for subtree coverage."""
        result = set()
        for value in values:
            if not value or not value.isprintable():
                raise Problem("Paths must be printable and non-empty.")
            if resources and value.startswith("@"):
                if not re.fullmatch(r"@[a-z0-9][a-z0-9._:/-]{0,119}", value):
                    raise Problem("Use a resource such as @issue:42 or @api:recorder.")
                result.add(value)
                continue
            if any(p.casefold() == ".git" for p in Path(value).parts):
                raise Problem("Git metadata cannot be reserved.")
            path = (self.cwd / value).resolve()
            try:
                rel = path.relative_to(self.root)
            except ValueError:
                raise Problem(f"Outside this worktree: {value}") from None
            if (not rel.parts or any(p.casefold() == ".git" for p in rel.parts)
                    or not str(rel).isprintable() or path.is_dir()
                    or str(rel).startswith("@") or any(c in str(rel) for c in "*?[")):
                raise Problem(f"Use an exact file path without globs or a leading @: {value}")
            key = unicodedata.normalize("NFC", rel.as_posix())
            result.add(key.casefold() if self.ignorecase else key)
        return sorted(result)

    def worktrees(self):
        data = git(self.root, "worktree", "list", "--porcelain", "-z")
        for record in data.split("\0\0"):
            fields = record.split("\0")
            if record and "bare" not in fields:
                yield Path(fields[0].removeprefix("worktree ")).resolve()

    def dirty(self):
        # --no-renames reports both sides of a move. -z handles spaces and quoting.
        data = git(self.root, "status", "--porcelain=v1", "-z", "--no-renames",
                   "--untracked-files=all", "--ignore-submodules=all")
        return [entry[3:] for entry in data.split("\0") if entry]
