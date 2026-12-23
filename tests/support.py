from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sidetalk_core.project import Project
from sidetalk_core.store import Store

CLI = str(Path(__file__).resolve().parents[1] / "sidetalk")


class Repository(unittest.TestCase):
    """Every test uses new linked worktrees, a private database and isolated Git settings."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sidetalk test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "db"
        self.left = self.root / "left"
        self.right = self.root / "right"
        self.clock = 1000
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "SIDETALK_HOME": str(self.home),
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Test", "GIT_COMMITTER_NAME": "Test",
               "GIT_AUTHOR_EMAIL": "test@example.invalid", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
        scope = patch.dict(os.environ, env, clear=True)
        scope.start()
        self.addCleanup(scope.stop)
        self.left.mkdir()
        self.git(self.left, "init", "-q", "--template=", "-b", "main")
        (self.left / "shared.txt").write_text("base\n")
        self.git(self.left, "add", "--", "shared.txt")
        self.git(self.left, "commit", "-qm", "base")
        self.git(self.left, "worktree", "add", "-qb", "side", str(self.right))

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, check=True, text=True,
                              capture_output=True).stdout

    def call(self, cwd, *args, code=0, stdin=None, raw=False):
        result = subprocess.run([sys.executable, CLI, *([] if raw else ["--json"]), *args],
                                cwd=cwd, input=stdin or "", text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        stream = result.stderr if code in (2, 3) and result.stderr else result.stdout
        return stream if raw else json.loads(stream)

    def event(self, cwd, client, event, *, strict=False, **data):
        payload = {"cwd": str(cwd), "hook_event_name": event, **data}
        return self.call(cwd, "hook", client, *(["--strict"] if strict else []), stdin=json.dumps(payload))

    def store(self, cwd):
        return closing(Store(Project(cwd), clock=lambda: self.clock))
