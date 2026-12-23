from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from threading import Barrier
from unittest.mock import patch

from sidetalk_core.project import Conflict, Problem, Project, private_home
from sidetalk_core.store import Store
from .support import Repository


class Messaging(Repository):
    def test_two_readers_one_delivery_and_durable_pending(self):
        with self.store(self.left) as sender:
            sender.touch("alice")
            sender.send("alice", "bob", "Review", "ready")
        gate = Barrier(2, timeout=10)

        def consume(_):
            with self.store(self.right) as reader:
                gate.wait()
                return reader.mail("bob")

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(map(len, pool.map(consume, range(2)))), [0, 1])
        with self.store(self.right) as receiver:
            self.assertEqual(receiver.mail("bob"), [])
            self.assertEqual(len(receiver.mail("bob", pending=True)), 1)

    def test_concurrent_first_open_writers_and_notification_dedup(self):
        gate = Barrier(8, timeout=15)
        project = Project(self.left)

        def send(i):
            gate.wait()
            with closing(Store(project)) as store:
                store.touch(f"user{i}")
                store.send(f"user{i}", "bob", "Hello", str(i))
                gate.wait()
                return store.notices("bob")[0]

        with ThreadPoolExecutor(max_workers=8) as pool:
            deliveries = list(pool.map(send, range(8)))
        self.assertEqual(sorted(mid for ids in deliveries for mid in ids), list(range(1, 9)))
        with self.store(self.right) as store:
            self.assertEqual(len(store.mail("bob", peek=True)), 8)

    def test_ack_batch_rolls_back_and_repeated_ack_is_idempotent(self):
        with self.store(self.left) as db:
            db.touch("alice")
            db.touch("bob")
            db.send("alice", "bob", "New", "body")
            db.send("alice", "carol", "New", "body")
            with self.assertRaises(Problem):
                db.ack("bob", [1, 2])
            self.assertIsNone(db.mail("bob", peek=True)[0]["acked"])
            db.ack("bob", [1])
            self.clock += 10
            db.ack("bob", [1])
            self.assertEqual(db.mail("bob", history=True)[0]["acked"], 1000)
            with self.assertRaises(Problem):
                db.reply("bob", 2, "not my question")

    def test_limits_and_control_characters(self):
        with self.store(self.left) as db:
            db.touch("alice")
            for body in (" ", "x" * 20001):
                with self.assertRaises(Problem):
                    db.send("alice", "bob", "hello", body)
            db.send("alice", "bob", "Hi\n\tthere", "\x1b[2JHello\x00\u202e!")
            message, = db.mail("bob")
            self.assertEqual((message["subject"], message["body"]), ("Hi there", "[2JHello!"))


class Reservations(Repository):
    def test_one_owner_in_100_races_no_partial_bundles(self):
        gate = Barrier(2, timeout=10)

        def compete(root):
            name = root.name
            with self.store(root) as db:
                db.touch(name)
                db.check(name, [name], reserve=True)
                wins = set()
                for i in range(100):
                    gate.wait()
                    try:
                        db.check(name, [f"{name}/{i}", f"shared/{i}"], reserve=True)
                        wins.add(i)
                    except Conflict:
                        pass
                return wins

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.map(compete, (self.left, self.right))
        self.assertFalse(a & b)
        self.assertEqual(a | b, set(range(100)))
        with self.store(self.left) as db:
            held = {c["path"]: c["owner"] for c in db.claims()}
            self.assertEqual(len(held), 202)
            for i in range(100):
                name = "left" if i in a else "right"
                self.assertEqual(held[f"shared/{i}"], name)
                self.assertEqual(held[f"{name}/{i}"], name)

    def test_rollback_on_interrupted_transaction(self):
        with self.store(self.left) as db:
            db.touch("alice")
            db.db.execute("BEGIN IMMEDIATE")
            db.db.execute("INSERT INTO claims(path,owner,since) VALUES('x','alice',0)")
        with self.store(self.right) as db:
            db.touch("bob")
            db.check("bob", ["x"], reserve=True)
            self.assertEqual(db.claims()[0]["owner"], "bob")

    def test_ttl_and_renewal_during_recovery(self):
        with self.store(self.left) as alice, self.store(self.right) as bob:
            alice.touch("alice", ttl=10)
            alice.check("alice", ["x"], reserve=True)
            bob.touch("bob")
            self.clock += 10
            self.assertTrue(bob.snapshot()["claims"][0]["stale"])
            with self.assertRaises(Conflict):
                bob.check("bob", ["x"], reserve=True)
            def concurrent_heartbeat(*_):
                alice.touch("alice")
                return []

            with patch("sidetalk_core.store.recovery_risks", side_effect=concurrent_heartbeat):
                with self.assertRaises(Conflict):
                    bob.recover("bob", "alice", ["x"], reviewed=True)
            self.assertEqual(bob.claims()[0]["owner"], "alice")
            self.clock += 10
            bob.recover("bob", "alice", ["x"])
            self.assertEqual(alice.claims()[0]["owner"], "bob")
            self.assertEqual(alice.mail("alice")[0]["kind"], "update")

    def test_unmerged_and_dirty_work_needs_explicit_review(self):
        with self.store(self.left) as db, self.store(self.right) as other:
            db.touch("alice")
            db.check("alice", ["shared.txt"], reserve=True)
            other.touch("bob")
            db.leave("alice")
            (self.left / "shared.txt").write_text("changed")
            with self.assertRaisesRegex(Conflict, "outstanding edits"):
                other.recover("bob", "alice", ["shared.txt"])
            self.git(self.left, "commit", "-qam", "new work")
            with self.assertRaisesRegex(Conflict, "unmerged"):
                other.recover("bob", "alice", ["shared.txt"])
            other.recover("bob", "alice", ["shared.txt"], reviewed=True)
            self.assertEqual((self.left / "shared.txt").read_text(), "changed")

    def test_missing_tree_and_mixed_recovery(self):
        with self.store(self.left) as db, self.store(self.right) as other:
            db.touch("alice")
            other.touch("bob")
            other.check("bob", ["file"], reserve=True)
            other.leave("bob")
            self.git(self.left, "worktree", "remove", str(self.right))
            with self.assertRaisesRegex(Conflict, "could not verify"):
                db.recover("alice", "bob", ["file"])
            with self.assertRaises(Conflict):
                db.recover("alice", "bob", ["file", "absent"], reviewed=True)
            self.assertEqual(db.claims()[0]["owner"], "bob")

    def test_branch_switch_and_heartbeat_do_not_hide_previous_work(self):
        with self.store(self.left) as db, self.store(self.right) as other:
            db.touch("alice")
            db.check("alice", ["shared.txt"], reserve=True)
            other.touch("bob")
            self.git(self.left, "switch", "-qc", "different")
            db.touch("alice")
            db.leave("alice")
            with self.assertRaisesRegex(Conflict, "branch changed"):
                other.recover("bob", "alice", ["shared.txt"])

    def test_agent_name_cannot_migrate_held_claims(self):
        with self.store(self.left) as a, self.store(self.right) as b:
            a.touch("owner")
            with self.assertRaises(Conflict):
                b.touch("owner", join=True)
            a.check("owner", ["file"], reserve=True)
            a.leave("owner")
            with self.assertRaises(Conflict):
                b.touch("owner", join=True)
            a.release("owner", None)
            b.touch("owner", join=True)
            self.assertEqual(b.snapshot()["agents"][0]["root"], str(self.right))

    def test_offer_is_exclusive_and_accept_is_atomic(self):
        with self.store(self.left) as db, self.store(self.right) as other:
            db.touch("alice")
            other.touch("bob")
            paths = ["a", "b", "@issue:1"]
            db.check("alice", paths, reserve=True)
            mid = db.handoff("alice", "bob", paths, "base abc")["id"]
            other.ack("bob", [mid])
            with self.assertRaises(Conflict):
                db.release("alice", ["a"])
            with self.assertRaises(Conflict):
                db.resolve("alice", mid, "accept")
            self.assertEqual({r["owner"] for r in db.claims()}, {"alice"})
            other.resolve("bob", mid, "accept")
            with self.assertRaises(Conflict):
                db.resolve("alice", mid, "cancel")
            self.assertEqual([c["owner"] for c in db.claims()], ["bob"] * 3)
            self.assertEqual(db.snapshot()["offers"], [])

    def test_decline_cancel_and_stale_takeover_invalidate_offers(self):
        with self.store(self.left) as db:
            db.touch("alice")
            db.touch("bob")
            db.touch("eve")
            db.check("alice", ["a", "b"], reserve=True)
            for who, action in [("alice", "cancel"), ("bob", "decline")]:
                mid = db.handoff("alice", "bob", None, "")["id"]
                db.resolve(who, mid, action)
                self.assertEqual({r["owner"] for r in db.claims()}, {"alice"})
            mid = db.handoff("alice", "bob", None, "")["id"]
            db.leave("alice")
            db.recover("eve", "alice", ["a"])
            with self.assertRaises(Conflict):
                db.resolve("bob", mid, "accept")
            self.assertEqual([r["offer"] for r in db.claims()], [None, None])

    def test_database_isolation_and_unknown_schema(self):
        with self.store(self.left) as db:
            db.touch("alice")
            db.db.execute("PRAGMA user_version=42")
        with self.assertRaisesRegex(Problem, "Unsupported"):
            Store(Project(self.left))
        third = self.root / "separate"
        self.git(self.root, "init", "-q", "--template=", str(third))
        with self.store(third) as db:
            self.assertEqual(db.snapshot()["agents"], [])
            self.assertEqual(db.path.parent.stat().st_mode & 0o777, 0o700)
        self.home.chmod(0o755)
        with self.assertRaises(Problem):
            private_home()
        with patch.dict(os.environ, SIDETALK_HOME="relative"):
            with self.assertRaises(Problem):
                private_home()
