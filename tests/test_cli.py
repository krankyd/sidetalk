import json
import os
import select
import subprocess
import sys
from unittest.mock import patch

from sidetalk_core.audit import audit
from sidetalk_core.project import Problem, Project
from .support import CLI, Repository


class Worktrees(Repository):
    def test_subdirectories_unicode_case_and_symlinks(self):
        self.git(self.left, "config", "core.ignorecase", "true")
        nested = self.left / "Src"
        nested.mkdir()
        link = nested / "alias"
        link.symlink_to(self.left / "shared.txt")
        outside = nested / "outside"
        outside.symlink_to(self.root)
        local = Project(nested)
        self.assertEqual(local.key, Project(self.right).key)
        self.assertEqual(local.paths(["alias", "../shared.txt", "re\u0301sume\u0301.TXT"]),
                         ["shared.txt", "src/alias", "src/résumé.txt"])
        for bad in ("..", "../.git/config", "*.py", "../../outside", "outside/path",
                    "@invalid token", "line\nbreak", "../@issue:1"):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                local.paths([bad])
        self.git(self.left, "config", "core.ignorecase", "false")
        self.assertEqual(Project(nested).paths(["File", "file"]), ["Src/File", "Src/file"])

    def test_audit_detects_staged_rename_untracked_and_unstaged_overlap(self):
        self.git(self.left, "mv", "shared.txt", "new name.txt")
        (self.left / "extra").write_text("untracked")
        (self.right / "shared.txt").write_text("unstaged")
        with self.store(self.left) as db:
            db.touch("alice")
            db.check("alice", ["shared.txt"], reserve=True)
            report = audit(db)
            self.assertFalse(report["ok"])
            self.assertFalse(report["errors"])
            flags = {c["path"]: c["flags"] for c in report["changes"]}
            self.assertEqual(flags, {"new name.txt": ["unclaimed"], "extra": ["unclaimed"],
                                     "shared.txt": ["overlap", "other owner"]})
        self.assertFalse(self.call(self.right, "audit", code=3)["ok"])
        (self.right / "shared.txt").write_text("base\n")
        self.call(self.left, "claim", "--agent", "alice", "new name.txt", "extra")
        self.assertTrue(self.call(self.right, "audit")["ok"])

    def test_audit_keeps_checking_after_bad_paths(self):
        (self.left / "x\nfile").write_text("x")
        (self.left / "unclaimed").write_text("y")
        report = self.call(self.right, "audit", code=3)
        self.assertEqual(report["changes"][0]["path"], "unclaimed")
        self.assertTrue(report["errors"])

    def test_git_overrides_ignored_detached_and_unborn_heads(self):
        self.git(self.left, "switch", "--detach")
        with patch.dict(os.environ, GIT_DIR=str(self.left / ".git"), GIT_WORK_TREE=str(self.left)):
            self.assertEqual(Project(self.right).branch(), "side")
            self.assertEqual(Project(self.right).root, self.right)
        self.assertEqual(Project(self.left).branch(), self.git(self.left, "rev-parse", "--short", "HEAD").strip())
        other = self.root / "empty"
        self.git(self.root, "init", "-q", "--template=", "-b", "empty", str(other))
        self.assertEqual(Project(other).branch(), "empty")


class Commands(Repository):
    def test_message_round_trip_wait_ack_history(self):
        q = self.call(self.left, "ask", "--from", "claude", "--to", "codex",
                      "--subject", "IDs", stdin="What format?")
        self.assertEqual(q["kind"], "question")
        mid = str(q["id"])
        self.call(self.left, "wait", mid, "--agent", "claude", "--timeout", "0", code=4)
        self.assertIsNone(self.call(self.right, "inbox", "codex", "--peek")[0]["read"])
        self.assertEqual(self.call(self.right, "inbox", "codex")[0]["body"], "What format?")
        self.assertEqual(self.call(self.right, "inbox", "codex"), [])
        self.call(self.right, "reply", "--agent", "codex", mid, "UUID")
        answer = self.call(self.left, "--agent", "claude", "wait", mid, "--timeout", "0")
        self.assertEqual(answer[0]["body"], "UUID")
        self.call(self.left, "--agent", "claude", "wait", mid, "--ack", "--timeout", "0", code=4)
        self.assertEqual(len(self.call(self.right, "inbox", "codex", "--pending")), 1)
        self.call(self.right, "--agent", "codex", "ack", mid)
        self.assertEqual(self.call(self.left, "wait", mid, "--agent", "claude", "--ack")["acknowledged"], 1)
        history = self.call(self.left, "history", "claude")
        self.assertEqual(history[0]["answer"], history[1]["id"])
        self.assertEqual(self.call(self.right, "inbox", "codex", "--pending"), [])

    def test_live_follow_separate_process(self):
        with subprocess.Popen([sys.executable, CLI, "--json", "inbox", "bob", "--watch"],
                              cwd=self.right, text=True, stdout=subprocess.PIPE) as watcher:
            try:
                self.call(self.left, "send", "--from", "alice", "--to", "bob", "hello")
                self.assertTrue(select.select([watcher.stdout], [], [], 10)[0])
                self.assertEqual(json.loads(watcher.stdout.readline())[0]["body"], "hello")
            finally:
                watcher.terminate()
                watcher.wait(timeout=5)

    def test_atomic_issue_claim_handoff_and_release(self):
        with patch.dict(os.environ, SIDETALK_AGENT="alice"):
            joined = self.call(self.left, "join", "--task", "Docs", "--ttl", "60")
            self.assertEqual(joined["ttl"], 60)
            self.call(self.left, "claim", "docs", "--issue", "7")
            self.call(self.left, "check", "--required", "docs")
            self.call(self.right, "--agent", "bob", "claim", "unrelated", "--issue", "7", code=3)
            self.call(self.left, "release", "unrelated", "docs", code=3)
            offer = self.call(self.left, "handoff", "--all", "--to", "bob")
            snapshot = self.call(self.left, "dashboard", "--once")
            self.assertEqual(len(snapshot["claims"]), 2)
            self.assertEqual(snapshot["offers"][0]["id"], offer["id"])
            self.call(self.right, "--agent", "bob", "accept", str(offer["id"]))
            self.call(self.left, "check", "docs", code=3)
            self.call(self.right, "release", "--agent", "bob", "--all")
            self.assertFalse(self.call(self.left, "status")["claims"])

    def test_offline_recovery_and_no_automatic_steal(self):
        self.call(self.left, "claim", "--agent", "alice", "a")
        self.call(self.right, "--agent", "bob", "recover", "--from", "alice", "a", "--reviewed", code=3)
        self.call(self.left, "leave", "--agent", "alice")
        self.call(self.right, "--agent", "bob", "claim", "a", code=3)
        self.call(self.right, "--agent", "bob", "recover", "--from", "alice", "a")
        self.assertEqual(self.call(self.right, "status")["claims"][0]["owner"], "bob")

    def test_usage_errors_are_actionable(self):
        for args in [("join", "Bad"), ("join", "bob", "--ttl", "0"), ("claim", "x"),
                     ("--agent", "bob", "release"), ("--agent", "bob", "release", "x", "--all"),
                     ("--agent", "bob", "ack", "-1"), ("dashboard", "--interval", "nan")]:
            with self.subTest(args=args):
                self.assertTrue(self.call(self.left, *args, code=2)["error"])
        self.assertIn("git", self.call(self.root, "status", code=2)["error"].lower())

    def test_terminal_output_and_metadata_only_dashboard(self):
        self.call(self.left, "send", "--from", "alice", "--to", "bob",
                  "--subject", "Read\x1b[31m", "private body")
        status = self.call(self.left, "dashboard", "--once", raw=True)
        self.assertIn("alice", status)
        self.assertNotIn("private body", status)
        self.assertNotIn("\x1b", status)
        self.assertIn("private body", self.call(self.right, "inbox", "bob", raw=True))
