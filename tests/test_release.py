from contextlib import closing
import json
import os
import shlex
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from sidetalk_core import SCHEMA_VERSION, __version__, hooks
from sidetalk_core.project import Project, budget, creation_time, git, parse_statx
from sidetalk_core.store import SCHEMA
from .support import Repository


class Features(Repository):
    def test_versions_outside_git_and_redacted_pair_check(self):
        self.assertEqual(self.call(self.root, "--version", raw=True).strip(), "sidetalk " + __version__)
        self.assertEqual(self.call(self.root, "version")["schema"], SCHEMA_VERSION)
        notes = self.call(self.root, "version", "--history")["releases"]
        self.assertEqual(notes[0]["version"], __version__)
        self.assertIn("0.1.0", [r["version"] for r in notes])
        a = self.call(self.left, "--agent", "alice", "doctor", "--pair", "bob")
        self.assertTrue(a["integrity"])
        self.assertIn("waiting", a["pair"])
        b = self.call(self.right, "doctor", "--agent", "bob", "--pair", "alice",
                      "--redact", "--expect-id", a["database_id"])
        self.assertEqual(b["pair"], "confirmed")
        self.assertNotIn(str(self.root), json.dumps(b))
        self.assertNotIn("bob", json.dumps(b))
        with patch.dict(os.environ, SIDETALK_HOME=str(self.root / "another")):
            mismatch = self.call(self.right, "doctor", "--expect-id", a["database_id"], code=3)
            self.assertNotEqual(mismatch["database_id"], a["database_id"])
            self.assertTrue(mismatch["problems"])

    def test_questions_are_independent_of_read_and_ack(self):
        self.call(self.left, "ask", "--from", "alice", "--to", "bob", "private body")
        shown = self.call(self.right, "--agent", "bob", "show", "1")
        self.assertEqual(shown[0]["body"], "private body")
        self.assertIsNone(self.call(self.right, "inbox", "bob", "--peek")[0]["read"])
        self.call(self.right, "show", "1", "--agent", "eve", code=2)
        self.call(self.right, "ack", "--agent", "bob", "1")
        self.assertEqual(self.call(self.right, "questions", "--agent", "eve"), [])
        q, = self.call(self.left, "questions")
        self.assertIsNotNone(q["acked"])
        self.assertNotIn("body", q)
        self.assertEqual(self.call(self.left, "dashboard", "--once")["questions"], [q])
        self.call(self.right, "reply", "--from", "bob", "1", "Yes")
        self.assertEqual(self.call(self.left, "questions"), [])

    def test_history_records_only_committed_changes_and_no_bodies(self):
        a, b = self.left, self.right
        self.call(a, "--agent", "alice", "claim", "a", "b")
        self.call(a, "--agent", "alice", "claim", "a")
        self.call(b, "--agent", "bob", "claim", "a", "c", code=3)
        self.call(a, "--agent", "alice", "handoff", "--to", "bob", "--note", "secret", "a")
        self.call(b, "--agent", "bob", "accept", "1")
        self.call(a, "--agent", "alice", "leave")
        self.call(b, "--agent", "bob", "recover", "--from", "alice", "--reviewed", "b")
        self.call(b, "--agent", "bob", "release", "--all")
        rows = self.call(b, "activity")
        self.assertNotIn("secret", str(rows))
        self.assertEqual(len(rows), 7)
        self.assertEqual([r["action"] for r in self.call(a, "activity", "a")],
                         ["release", "accept", "offer", "claim"])
        self.assertEqual(self.call(a, "activity", "c"), [])
        self.assertTrue(next(r["reviewed"] for r in rows if r["action"] == "recover"))

    def test_prune_protects_unanswered_pending_and_recent_threads(self):
        with self.store(self.left) as db:
            db.touch("alice")
            db.touch("bob")
            db.send("alice", "bob", "q", "unanswered", question=True)
            db.send("alice", "bob", "q", "answered", question=True)
            db.reply("bob", 2, "yes")
            db.check("alice", ["reserved"], reserve=True)
            db.handoff("alice", "bob", None, "pending")
            db.send("alice", "bob", "old", "keep with recent reply")
            db.send("alice", "bob", "old", "no receipt")
            db.ack("bob", [1, 2, 4, 5])
            db.ack("alice", [3])
            self.clock += 90 * 86400
            db.reply("bob", 5, "recent")
            db.ack("alice", [7])
            self.assertEqual(db.prune(30)["messages"], 2)
            self.assertEqual(len(db.mail("alice", history=True)), 7)
            self.assertEqual(db.prune(30, apply=True)["threads"], 1)
            self.assertEqual([m["id"] for m in db.mail("alice", history=True)], [1, 4, 5, 6, 7])
            self.assertEqual(db.snapshot()["offers"][0]["id"], 4)
            self.assertEqual(db.claims()[0]["owner"], "alice")
            self.assertFalse(db.rows("PRAGMA foreign_key_check"))

    def test_prune_cli_preview_apply_never_reuses_message_ids(self):
        with self.store(self.left) as db:
            db.touch("alice")
            db.touch("bob")
            db.send("alice", "bob", "title", "old")
            db.ack("bob", [1])
        self.assertFalse(self.call(self.left, "prune", "--days", "30")["applied"])
        self.assertEqual(len(self.call(self.left, "history", "bob")), 1)
        result = self.call(self.left, "prune", "--days", "30", "--apply")
        self.assertEqual(result["messages"], 1)
        self.assertEqual(self.call(self.left, "history", "bob"), [])
        self.assertEqual(self.call(self.left, "send", "--from", "alice", "--to", "bob", "next")["id"], 2)
        self.call(self.left, "prune", "--days", "0", code=2)

    def test_delivery_retries_and_does_not_lock_during_output(self):
        with self.store(self.left) as a, self.store(self.right) as b:
            a.touch("alice")
            a.send("alice", "bob", "subject", "body")

            def broken_output(rows):
                self.assertFalse(b.deliver("bob", self.fail))
                b.touch("bob")
                raise BrokenPipeError()

            with self.assertRaises(BrokenPipeError):
                a.deliver("bob", broken_output)
            self.assertIsNone(b.mail("bob", peek=True)[0]["read"])
            self.assertTrue(b.deliver("bob", lambda rows: self.assertEqual(rows[0]["id"], 1)))
            self.assertFalse(a.has_unread("bob"))


class Isolation(Repository):
    def test_replaced_repository_gets_no_previous_mail_or_claims(self):
        folder = self.root / "reused"
        self.git(self.root, "init", "-q", "--template=", str(folder))
        self.call(folder, "send", "--from", "alice", "--to", "bob", "old")
        self.call(folder, "claim", "--agent", "alice", "old.txt")
        original = self.call(folder, "doctor")["database_id"]
        folder.rename(self.root / "original")
        self.git(self.root, "init", "-q", "--template=", str(folder))
        self.assertNotEqual(self.call(folder, "doctor")["database_id"], original)
        self.assertEqual(self.call(folder, "status")["claims"], [])
        self.assertEqual(self.call(folder, "inbox", "bob", "--peek"), [])

    def test_creation_time_separates_reused_inodes(self):
        with patch("sidetalk_core.project.creation_time", side_effect=[1, 1, 2, None]):
            first, same, replaced, unknown = (Project(self.left) for _ in range(4))
        self.assertEqual(first.key, same.key)
        self.assertEqual(len({first.key, replaced.key, unknown.key}), 3)
        self.assertEqual(unknown.key, unknown.inode_key)
        self.assertEqual(first.inode_key, replaced.inode_key)
        self.assertFalse(unknown.has_creation_time)

    def test_statx_layout(self):
        data = bytearray(256)
        self.assertIsNone(parse_statx(bytes(data)))
        struct.pack_into("=I", data, 0, 0x800)
        struct.pack_into("=qI", data, 80, 12, 34)
        self.assertEqual(parse_statx(bytes(data)), 12 * 10**9 + 34)

    @unittest.skipUnless(sys.platform == "linux", "Linux only")
    def test_linux_creation_time_matches_stat_command(self):
        folder = Project(self.left).common
        expected = subprocess.run(["stat", "-c", "%W", str(folder)], capture_output=True, text=True).stdout.strip()
        if expected in ("", "0", "-"):
            self.skipTest("No creation time on this filesystem")
        self.assertEqual(creation_time(folder, folder.stat()) // 10**9, int(expected))

    def test_deleted_repository_state_never_reappears(self):
        folder = self.root / "deleted"
        for i in range(6):
            self.git(self.root, "init", "-q", "--template=", str(folder))
            if not Project(folder).has_creation_time:
                self.skipTest("No creation time on this filesystem")
            self.assertEqual(self.call(folder, "status")["claims"], [])
            self.assertEqual(self.call(folder, "history", "bob"), [])
            self.call(folder, "send", "--from", "alice", "--to", "bob", "old")
            self.call(folder, "claim", "--agent", "alice", "old.txt")
            shutil.rmtree(folder)
            # Varying allocations in between makes inode reuse likely on XFS.
            for n in range(i % 3):
                (self.root / f"gap-{i}-{n}").mkdir()

    def test_inode_keyed_database_needs_a_choice_and_keeps_its_id(self):
        with patch("sidetalk_core.project.creation_time", return_value=None):
            with self.store(self.left) as old:
                old.touch("alice")
                old.check("alice", ["kept.txt"], reserve=True)
                identity, path = old.identity, old.path
        original = path.read_bytes()
        self.assertIn("deleted repository", self.call(self.left, "status", code=2)["error"])
        self.call(self.left, "init", "--import-legacy")
        self.assertEqual(self.call(self.right, "status")["claims"][0]["path"], "kept.txt")
        self.assertEqual(self.call(self.right, "doctor")["database_id"], identity)
        self.assertEqual(path.read_bytes(), original)

    def test_inode_keyed_database_can_be_left_behind(self):
        with patch("sidetalk_core.project.creation_time", return_value=None):
            with self.store(self.left) as old:
                old.touch("alice")
        self.call(self.left, "init", "--fresh")
        self.assertEqual(self.call(self.right, "status")["agents"], [])

    def legacy(self):
        self.home.mkdir(mode=0o700)
        path = self.home / (Project(self.left).legacy_key + ".sqlite3")
        with closing(sqlite3.connect(path)) as old:
            old.executescript(SCHEMA)
            old.execute("PRAGMA user_version=1")
            old.execute("INSERT INTO agents(name,root,branch,seen,ttl) VALUES('alice',?,'main',0,60)",
                        (str(self.left),))
            old.execute("INSERT INTO claims(path,owner,since) VALUES('old.txt','alice',0)")
            old.execute("INSERT INTO messages(sender,recipient,kind,subject,body,sent)"
                        " VALUES('alice','bob','message','legacy','original',0)")
            old.commit()
        return path

    def test_legacy_requires_explicit_import_and_preserves_source(self):
        path = self.legacy()
        original = path.read_bytes()
        self.assertIn("--import-legacy", self.call(self.left, "status", code=2)["error"])
        self.call(self.left, "init", "--import-legacy")
        self.assertEqual(self.call(self.right, "status")["claims"][0]["claimed_branch"], "main")
        self.assertEqual(self.call(self.right, "inbox", "bob")[0]["body"], "original")
        self.assertEqual(self.call(self.left, "send", "--from", "alice", "--to", "bob", "new")["id"], 2)
        self.call(self.left, "init", "--fresh", code=2)
        self.assertEqual(path.read_bytes(), original)

    def test_fresh_does_not_import_legacy(self):
        path = self.legacy()
        original = path.read_bytes()
        self.call(self.right, "init", "--fresh")
        self.assertEqual(self.call(self.left, "history", "bob"), [])
        self.assertEqual(path.read_bytes(), original)

    def test_symlink_type_change_cannot_hide_other_worktree_conflict(self):
        self.call(self.left, "claim", "--agent", "alice", "shared.txt")
        alias = self.right / "shared.txt"
        alias.unlink()
        alias.symlink_to("target")
        (self.right / "target").write_text("contents")
        self.call(self.right, "claim", "--agent", "bob", "shared.txt", code=3)
        self.call(self.right, "claim", "--agent", "bob", "target")
        report = self.call(self.right, "audit", code=3)
        flags = {c["path"]: c["flags"] for c in report["changes"]}
        self.assertIn("other owner", flags["shared.txt"])
        self.assertEqual(flags["target"], [])
        denial = self.event(self.right, "codex", "PreToolUse", tool_name="apply_patch",
                            tool_input={"command": "*** Delete File: shared.txt"})
        self.assertIn("deny", str(denial))

    def test_alias_to_worktree_preserves_inner_link_and_target(self):
        alias = self.root / "workspace"
        alias.symlink_to(self.left, target_is_directory=True)
        (self.left / "link").symlink_to("shared.txt")
        project = Project(self.left)
        self.assertEqual(project.paths([str(alias / "link")]), ["link", "shared.txt"])
        self.assertEqual(project.paths([str(alias / "link")], follow=False), ["link"])

    def test_alias_release_after_retarget_and_parent_aliases(self):
        alias = self.left / "link"
        alias.symlink_to("shared.txt")
        result = self.call(self.left, "claim", "--agent", "alice", "link")
        self.assertEqual(result["claimed"], ["link", "shared.txt"])
        alias.unlink()
        alias.symlink_to(self.root / "outside")
        self.call(self.left, "release", "--agent", "alice", "link")
        self.assertEqual(self.call(self.left, "status")["claims"][0]["path"], "shared.txt")
        (self.left / "src").mkdir()
        (self.left / "redirect").symlink_to("src")
        result = self.call(self.left, "claim", "--agent", "alice", "redirect/item")
        self.assertEqual(result["claimed"], ["redirect/item", "src/item"])


class HookLifecycle(Repository):
    def test_offline_sticks_session_collision_and_explicit_reset(self):
        a = self.left
        self.event(a, "claude", "SessionStart", session_id="first")
        self.call(a, "claim", "--agent", "claude", "a")
        edit = dict(tool_name="Edit", tool_input={"file_path": "a"})
        self.assertEqual(self.event(a, "claude", "PreToolUse", session_id="first", **edit), {})
        self.assertIn("deny", str(self.event(a, "claude", "PreToolUse", session_id="second", **edit)))
        self.call(a, "leave", "--agent", "claude")
        self.event(a, "claude", "PostToolUse", session_id="first", tool_name="Bash")
        self.assertTrue(self.call(a, "status")["agents"][0]["offline"])
        self.call(a, "join", "claude", "--new-session", code=3)
        self.call(a, "heartbeat", "--agent", "claude")
        self.call(a, "release", "--agent", "claude", "--all")
        self.call(a, "leave", "--agent", "claude")
        self.call(a, "join", "claude", "--new-session")
        self.assertIn("hookSpecificOutput", self.event(a, "claude", "SessionStart", session_id="second"))
        self.assertNotIn("second", str(self.call(a, "doctor")))

    def test_moving_recipient_supersedes_old_offer(self):
        self.call(self.left, "join", "alice")
        self.call(self.left, "claim", "--agent", "bob", "x")
        self.call(self.left, "handoff", "--agent", "bob", "--to", "alice", "--all")
        self.call(self.left, "leave", "--agent", "alice")
        self.call(self.right, "join", "alice")
        self.call(self.right, "accept", "--agent", "alice", "1", code=3)
        self.assertEqual(self.call(self.right, "status")["offers"], [])
        self.assertEqual(self.call(self.left, "activity")[0]["action"], "supersede")

    def test_install_upgrade_bound_database_and_clean_removal(self):
        path = self.left / ".claude/settings.local.json"
        self.call(self.left, "hooks", "claude", "--install")
        self.call(self.left, "hooks", "claude", "--strict", "--install")
        config = json.loads(path.read_text())["hooks"]
        self.assertTrue(all(len(groups) == 1 for groups in config.values()))
        handler = config["PreToolUse"][0]["hooks"][0]
        self.assertEqual(handler["onFailure"], "block")
        self.assertEqual(self.call(self.left, "doctor")["hooks"]["claude"]["state"], "configured")
        data = {"hook_event_name": "PreToolUse", "tool_name": "Edit", "session_id": "a",
                "cwd": str(self.left), "tool_input": {"file_path": "x"}}
        with patch.dict(os.environ, SIDETALK_HOME=str(self.root / "split")):
            self.call(self.left, "claim", "--agent", "claude", "x")
            response = subprocess.run(shlex.split(handler["command"]), input=json.dumps(data), text=True,
                                      cwd=self.left, check=True, capture_output=True)
            self.assertIn("deny", response.stdout)
            self.assertIn("SIDETALK_HOME differs", response.stdout)
            self.call(self.left, "doctor", code=3)
        self.call(self.left, "hooks", "claude", "--remove")
        self.assertFalse(path.exists())

    def test_duplicate_diagnostics_and_edited_settings_preserved(self):
        self.call(self.left, "hooks", "codex", "--install")
        path = self.left / ".codex/hooks.json"
        data = json.loads(path.read_text())
        data["other"] = 1
        data["hooks"]["PostToolUse"] *= 2
        path.write_text(json.dumps(data))
        state = self.call(self.left, "doctor", code=3)
        self.assertEqual(state["hooks"]["codex"]["state"], "duplicate")
        self.call(self.left, "hooks", "codex", "--remove")
        self.assertEqual(json.loads(path.read_text())["other"], 1)

    def test_scan_timeout_does_not_swallow_mail(self):
        self.call(self.left, "send", "--from", "alice", "--to", "codex", "private text")
        event = {"cwd": str(self.right), "hook_event_name": "PostToolUse", "tool_name": "Bash"}
        with patch("sidetalk_core.hooks.audit", side_effect=subprocess.TimeoutExpired("git", 1)):
            output = hooks.handle(event, "codex")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("#1", output)
        self.assertIn("audit", output)
        self.assertNotIn("private text", output)

    def test_hook_budget_and_contention(self):
        with patch("sidetalk_core.project.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = b"ok"
            with budget(0.3):
                git(self.left, "status")
            self.assertLessEqual(run.call_args.kwargs["timeout"], 0.3)
        with self.store(self.left) as db, db.transaction():
            start = time.monotonic()
            response = self.event(self.left, "claude", "PreToolUse", strict=True,
                                  tool_name="Write", tool_input={"file_path": "item"})
            self.assertIn("deny", str(response))
            self.assertLess(time.monotonic() - start, 4)
