"""Git discovery and canonical names shared between linked worktrees."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import time
import unicodedata


class Problem(Exception):
    """An actionable CLI error."""


class Conflict(Problem):
    """An ownership conflict. The caller may work on unrelated files."""


class Guidance(Conflict):
    """Fixed recovery advice, safe for hook output. Never include peer text or paths."""


def agent_name(value):
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", value):
        raise Problem("Use a lower-case name starting with a letter (up to 40 characters).")
    return value


def clean(text, limit=8000):
    text = "".join(c for c in text if c.isprintable() or c in "\n\t").strip()
    if not text or len(text) > limit:
        raise Problem(f"Enter between 1 and {limit} printable characters.")
    return text


_deadline = ContextVar("hook_deadline", default=None)


@contextmanager
def budget(seconds):
    end = time.monotonic() + seconds
    existing = _deadline.get()
    token = _deadline.set(min(existing, end) if existing is not None else end)
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining(maximum):
    end = _deadline.get()
    if end is None:
        return maximum
    left = end - time.monotonic()
    if left <= 0:
        raise Problem("Hook deadline exceeded.")
    return min(maximum, left)


def git(cwd, *args, optional=False, config=()):
    # Ignore inherited repository overrides, especially when auditing a peer.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k == "GIT_CONFIG_NOSYSTEM"}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    if config:
        # Unlike -c, these variables are unambiguous when a key contains an equals sign.
        env["GIT_CONFIG_COUNT"] = str(len(config))
        for i, (key, value) in enumerate(config):
            env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    result = subprocess.run(
        ["git", "-C", str(cwd), "-c", "core.fsmonitor=false", *args],
        capture_output=True, env=env, timeout=remaining(10)
    )
    if result.returncode:
        if optional and result.returncode == 1:
            return ""
        raise Problem(os.fsdecode(result.stderr).strip() or "Git command failed.")
    return os.fsdecode(result.stdout).removesuffix("\n")


def parse_statx(data):
    """Return the creation time in nanoseconds, or None if the filesystem did not supply one."""
    mask, = struct.unpack_from("=I", data, 0)
    seconds, nanoseconds = struct.unpack_from("=qI", data, 80)
    return seconds * 10**9 + nanoseconds if mask & 0x800 else None


def creation_time(path, info):
    """Python omits the creation time on Linux, where a new folder can reuse a deleted one's inode."""
    if sys.platform != "linux":
        # Use the same timestamp precision with all supported Python interpreters.
        return getattr(info, "st_birthtime", None)
    try:
        import ctypes
        statx = ctypes.CDLL(None, use_errno=True).statx
        data = ctypes.create_string_buffer(256)
        # AT_FDCWD, default flags, STATX_BTIME
        if statx(ctypes.c_int(-100), ctypes.c_char_p(os.fsencode(path)), ctypes.c_int(0),
                 ctypes.c_uint(0x800), data):
            return None
        return parse_statx(data.raw)
    except (ImportError, AttributeError, OSError):
        return None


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
        self.legacy_key = hashlib.sha256(os.fsencode(self.common)).hexdigest()
        info = self.common.stat()
        birth = creation_time(self.common, info)
        identity = (self.legacy_key, info.st_dev, info.st_ino)
        self.key = hashlib.sha256(repr((*identity, birth)).encode()).hexdigest()
        # Sidetalk 0.2.0 and 0.2.1 used this key on Linux, without a creation time.
        self.inode_key = hashlib.sha256(repr((*identity, None)).encode()).hexdigest()
        self.has_creation_time = birth is not None
        self.ignorecase = git(self.root, "config", "--bool", "core.ignorecase",
                              optional=True) == "true"

    def branch(self):
        branch = git(self.root, "symbolic-ref", "-q", "--short", "HEAD", optional=True)
        return branch or git(self.root, "rev-parse", "--short", "HEAD")

    def paths(self, values, *, resources=True, follow=True):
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
            original = self.cwd / value
            logical = Path(os.path.abspath(original))
            # macOS often supplies /tmp while Git reports /private/tmp. Resolve
            # only the prefix up to the actual root, preserving in-tree link names.
            if not logical.is_relative_to(self.root):
                for parent in logical.parents:
                    if parent.resolve() == self.root:
                        logical = self.root / logical.relative_to(parent)
                        break
            paths = [logical]
            if follow:
                try:
                    resolved = original.resolve()
                except (OSError, RuntimeError) as exc:
                    raise Problem(f"Unable to resolve {value}") from exc
                if resolved.is_symlink() or resolved.is_dir():
                    raise Problem(f"Use an exact file path: {value}")
                if resolved != logical:
                    paths.append(resolved)
            # A tracked symlink and the file it points to are distinct Git entries.
            # The logical key remains usable after a rename, deletion or retarget.
            for path in paths:
                try:
                    rel = path.relative_to(self.root)
                except ValueError:
                    raise Problem(f"Outside this worktree: {value}") from None
                if (not rel.parts or any(p.casefold() == ".git" for p in rel.parts)
                        or not str(rel).isprintable() or str(rel).startswith("@")
                        or any(c in str(rel) for c in "*?")):
                    raise Problem(f"Use an exact file path without *, ? or a leading @: {value}")
                key = unicodedata.normalize("NFC", rel.as_posix())
                result.add(key.casefold() if self.ignorecase else key)
        return sorted(result)

    def worktrees(self):
        data = git(self.root, "worktree", "list", "--porcelain", "-z")
        for record in data.split("\0\0"):
            fields = record.split("\0")
            if record and "bare" not in fields:
                yield Path(fields[0].removeprefix("worktree ")).resolve()

    def _filter_overrides(self):
        """Git status may run configured filters. Blank them so a scan never executes one."""
        names = git(self.root, "config", "-z", "--name-only", "--get-regexp", r"^filter\.",
                    optional=True).split("\0")
        drivers = {name.rpartition(".")[0] for name in names if name}
        return [(f"{driver}.{key}", value) for driver in sorted(drivers)
                for key, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))]

    def dirty(self):
        # --no-renames reports both sides of a move. -z handles spaces and quoting.
        data = git(self.root, "status", "--porcelain=v1", "-z", "--no-renames",
                   "--untracked-files=all", "--ignore-submodules=all",
                   config=self._filter_overrides())
        paths = [entry[3:] for entry in data.split("\0") if entry]
        if any(path.endswith("/") for path in paths):
            # A linked worktree inside this one is a separate checkout, scanned on its own.
            trees = set(self.worktrees())
            paths = [p for p in paths if not (p.endswith("/") and (self.root / p).resolve() in trees)]
        return paths
