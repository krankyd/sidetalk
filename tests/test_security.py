"""Regressions from the adversarial review of 0.2.0."""
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from sidetalk_core.audit import recovery_risks
from sidetalk_core.project import Project
from .support import CLI, Repository


class HostileProject(Repository):
    def test_scans_never_run_configured_filters(self):
        marker = self.root / "executed"
        script = self.root / "filter.sh"
        script.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\ncat\n")
        script.chmod(0o700)
        for driver, key in [("plain", "clean"), ("with=equals", "clean"), ("Dotted.name", "clean"),
                            ("long", "process")]:
            with self.subTest(driver=driver):
                self.git(self.right, "config", f"filter.{driver}.{key}", shlex.quote(str(script)))
                self.git(self.right, "config", f"filter.{driver}.required", "true")
                (self.left / ".gitattributes").write_text(f"shared.txt filter={driver}\n")
                # The same size makes Git compare contents, which normally runs the filter.
                (self.left / "shared.txt").write_text("evil\n")
                subprocess.run(["git", "status"], cwd=self.left, capture_output=True)
                self.assertTrue(marker.exists(), "The fixture must trigger plain Git")
                marker.unlink()
                self.event(self.left, "claude", "PostToolUse", tool_name="Bash")
                report = self.call(self.right, "audit", code=3)
                self.assertIn("shared.txt", [c["path"] for c in report["changes"]])
                self.assertEqual(report["errors"], [])
                claim = {"root": str(self.left), "branch": "main", "claimed_branch": "main"}
                self.assertTrue(recovery_risks(Project(self.right), [claim]))
                self.assertFalse(marker.exists())

    def test_refuses_and_diagnoses_code_inside_any_worktree(self):
        source = Path(CLI).parent
        tools = self.right / "tools"
        shutil.copytree(source / "sidetalk_core", tools / "sidetalk_core",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(CLI, tools / "sidetalk")
        settings = self.left / ".claude/settings.local.json"

        def install(python, launcher):
            return subprocess.run([str(python), str(launcher), "hooks", "claude", "--install"],
                                  cwd=self.left, text=True, capture_output=True)

        result = install(sys.executable, tools / "sidetalk")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("inside this project", result.stderr)
        python = self.left / "python"
        python.symlink_to(sys.executable)
        # Some framework builds report their real executable, so exercise the path check directly.
        from sidetalk_core.hooks import inside_worktree
        self.assertTrue(inside_worktree(Project(self.left), [python]))
        self.assertFalse(inside_worktree(Project(self.left), [CLI]))
        self.assertFalse(settings.exists())
        self.call(self.left, "hooks", "claude", "--install")
        settings.write_text(settings.read_text().replace(str(Path(CLI).resolve()),
                                                         shlex.quote(str(tools / "sidetalk"))))
        report = self.call(self.left, "doctor", code=3)
        self.assertEqual(report["hooks"]["claude"]["state"], "launcher inside project")


class Lockouts(Repository):
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "a"}}

    def test_expired_session_rebinds_and_keeps_claims_but_not_offers(self):
        with self.store(self.left) as db:
            db.touch("claude", session="first", event=("claude", "SessionStart"))
            db.check("claude", ["a"], reserve=True)
            db.touch("bob")
            db.check("bob", ["b"], reserve=True)
            offer = db.handoff("bob", "claude", None, "")["id"]
            with self.assertRaisesRegex(Exception, "leave, then"):
                db.touch("claude", session="second", event=("claude", "SessionStart"))
            self.clock += 1800
            db.touch("claude", session="second", event=("claude", "SessionStart"))
            self.assertEqual({c["path"]: c["owner"] for c in db.claims()}, {"a": "claude", "b": "bob"})
            self.assertEqual(db.snapshot()["offers"], [])
            with self.assertRaises(Exception):
                db.resolve("claude", offer, "accept")
            with self.assertRaisesRegex(Exception, "Another session"):
                db.touch("claude", session="first", event=("claude", "PostToolUse"))

    def test_denial_gives_working_recovery_before_expiry(self):
        self.event(self.left, "claude", "SessionStart", session_id="first")
        self.call(self.left, "claim", "--agent", "claude", "a")
        denied = self.event(self.left, "claude", "PreToolUse", session_id="second", **self.edit)
        reason = denied["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("sidetalk --agent claude leave, then sidetalk --agent claude join", reason)
        self.call(self.left, "--agent", "claude", "leave")
        offline = self.event(self.left, "claude", "PreToolUse", session_id="second", **self.edit)
        self.assertIn("sidetalk --agent claude join", str(offline))
        self.call(self.left, "--agent", "claude", "join")
        self.assertEqual(self.event(self.left, "claude", "PreToolUse", strict=True,
                                    session_id="second", **self.edit), {})
        self.assertIn("deny", str(self.event(self.left, "claude", "PreToolUse", session_id="first", **self.edit)))

    def test_lost_state_warns_checks_visible_claims_and_reinstalls(self):
        def run(strict=False):
            settings = json.loads((self.left / ".claude/settings.local.json").read_text())
            command = shlex.split(settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
            payload = {"cwd": str(self.left), "hook_event_name": "PreToolUse", **self.edit}
            result = subprocess.run(command + (["--strict"] if strict else []), input=json.dumps(payload),
                                    cwd=self.left, text=True, capture_output=True, check=True)
            return json.loads(result.stdout)

        self.call(self.left, "hooks", "claude", "--install")
        self.assertEqual(run(), {})
        for path in self.home.iterdir():
            path.unlink()
        self.assertIn("--install", run()["systemMessage"])
        self.assertNotIn("hookSpecificOutput", run())
        self.assertIn("deny", str(run(strict=True)))
        self.call(self.right, "--agent", "bob", "claim", "a")
        self.assertIn("deny", str(run()))
        self.call(self.right, "--agent", "bob", "release", "a")
        self.call(self.left, "hooks", "claude", "--install")
        self.assertEqual(run(), {})

    def test_literal_brackets_can_be_claimed_edited_and_audited(self):
        path = "app/[...slug]/[id].tsx"
        (self.left / path).parent.mkdir(parents=True)
        (self.left / path).write_text("page")
        self.call(self.left, "--agent", "claude", "claim", path)
        edit = {"tool_name": "Edit", "tool_input": {"file_path": str(self.left / path)}}
        self.assertEqual(self.event(self.left, "claude", "PreToolUse", strict=True, **edit), {})
        self.assertTrue(self.call(self.left, "audit")["ok"])
        self.call(self.right, "--agent", "bob", "claim", path, code=3)

    def test_doctor_identifies_temporary_storage(self):
        self.assertEqual(self.call(self.left, "doctor")["storage"], "custom")


class FollowUps(Repository):
    def attempt(self, path, **kwargs):
        return self.event(self.left, "claude", "PreToolUse", tool_name="Edit",
                          tool_input={"file_path": str(path)}, **kwargs)

    def test_default_allows_only_edits_outside_every_worktree(self):
        outside = self.root / "plans/note.md"
        self.assertEqual(self.attempt(outside), {})
        self.assertIn("deny", str(self.attempt(outside, strict=True)))
        inward = self.root / "inward"
        inward.symlink_to(self.right / "shared.txt")
        outward = self.left / "outward"
        outward.symlink_to(outside)
        for path in (self.right / "shared.txt", inward, outward, self.left / ".git/config",
                     self.root / "plans/../right/shared.txt"):
            with self.subTest(path=path):
                self.assertIn("deny", str(self.attempt(path)))
        # One harmless path must not hide a conflict in the same patch.
        self.call(self.right, "--agent", "bob", "claim", "held")
        patch = f"*** Update File: {outside}\n*** Update File: held"
        self.assertIn("deny", str(self.event(self.left, "codex", "PreToolUse", tool_name="apply_patch",
                                             tool_input={"command": patch})))

    def test_wrong_project_directory_cannot_bypass_bound_hook(self):
        self.call(self.left, "hooks", "claude", "--install")
        settings = json.loads((self.left / ".claude/settings.local.json").read_text())
        command = shlex.split(settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        other = self.root / "other"
        self.git(self.root, "init", "-q", "--template=", str(other))
        payload = {"cwd": str(other), "hook_event_name": "PreToolUse", "tool_name": "Edit",
                   "tool_input": {"file_path": str(self.left / "shared.txt")}}
        result = subprocess.run(command, input=json.dumps(payload), cwd=other, text=True,
                                capture_output=True, check=True)
        self.assertIn("deny", result.stdout)

    def test_nested_linked_worktree_is_scanned_only_as_itself(self):
        nested = self.left / ".claude/worktrees/nested"
        self.git(self.left, "worktree", "add", "-qb", "nested", str(nested))
        self.assertTrue(self.call(self.left, "audit")["ok"])
        self.assertEqual(Project(self.left).dirty(), [])
        (nested / "shared.txt").write_text("changed\n")
        change, = self.call(self.left, "audit", code=3)["changes"]
        self.assertEqual((change["path"], change["roots"]), ("shared.txt", [str(nested)]))
        self.git(self.left, "init", "-q", "--template=", "unrelated")
        self.assertTrue(self.call(self.left, "audit", code=3)["errors"])

    def test_inbox_batches_are_bounded_and_lose_nothing(self):
        with self.store(self.left) as db:
            db.touch("alice")
            for i in range(45):
                db.send("alice", "bob", "s", str(i))
            db.send("alice", "bob", "large", "x" * 20000)
            db.send("alice", "bob", "large", "y" * 20000)
        self.assertEqual(len(self.call(self.right, "inbox", "bob", "--peek")), 20)
        self.assertEqual([m["id"] for m in self.call(self.right, "inbox", "bob")], list(range(1, 21)))
        # Read but unacknowledged mail cannot crowd out unread messages.
        self.assertEqual([m["id"] for m in self.call(self.right, "inbox", "bob", "--pending")],
                         list(range(21, 41)))
        self.assertEqual([m["id"] for m in self.call(self.right, "inbox", "bob")], list(range(41, 47)))
        self.assertEqual([m["id"] for m in self.call(self.right, "inbox", "bob")], [47])
        self.assertEqual(self.call(self.right, "inbox", "bob"), [])

    def test_labels_recipient_warning_and_preview_notice(self):
        sent = self.call(self.left, "send", "--from", "alice", "--to", "bbo", "hello")
        self.assertIn("bbo", sent["warning"])
        self.call(self.right, "join", "bob")
        self.assertNotIn("warning", self.call(self.left, "send", "--from", "alice", "--to", "bob", "hello"))
        for args in (("inbox", "bob"), ("status",)):
            self.assertIn("untrusted", self.call(self.right, *args, raw=True))
        preview = subprocess.run([sys.executable, CLI, "hooks", "claude"], cwd=self.left, text=True,
                                 capture_output=True, check=True)
        self.assertIn("--install", preview.stderr)
        self.assertIn("hooks", json.loads(preview.stdout))
