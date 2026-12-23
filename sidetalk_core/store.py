"""Repository-local state. Every read/modify/write operation holds one SQLite transaction."""
from contextlib import contextmanager
import sqlite3
import time

from .project import Conflict, Problem, agent_name, clean, private_home
from .audit import recovery_risks

DEFAULT_TTL = 1800
SCHEMA = """
CREATE TABLE agents (
    name TEXT PRIMARY KEY, root TEXT NOT NULL, branch TEXT NOT NULL,
    task TEXT NOT NULL DEFAULT '', seen INTEGER NOT NULL, ttl INTEGER NOT NULL,
    offline INTEGER NOT NULL DEFAULT 0, warning TEXT
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY, sender TEXT NOT NULL REFERENCES agents(name),
    recipient TEXT NOT NULL, kind TEXT NOT NULL, subject TEXT NOT NULL,
    body TEXT NOT NULL, sent INTEGER NOT NULL, parent INTEGER REFERENCES messages(id),
    noticed INTEGER, read INTEGER, acked INTEGER
);
CREATE INDEX inbox ON messages(recipient, id);
CREATE INDEX answers ON messages(parent);
CREATE TABLE offers (
    id INTEGER PRIMARY KEY REFERENCES messages(id), state TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE claims (
    path TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES agents(name),
    since INTEGER NOT NULL, offer INTEGER REFERENCES offers(id)
);
"""


def stale(agent, now):
    return bool(agent["offline"] or agent["seen"] + agent["ttl"] <= now)


def validate_id(value):
    if not 0 < value < 2**63:
        raise Problem("Expected a positive message ID.")
    return value


class Store:
    def __init__(self, project, *, clock=time.time, timeout=5):
        self.project = project
        self.clock = clock
        self.path = private_home() / (project.key + ".sqlite3")
        if self.path.is_symlink():
            raise Problem("Refusing a symlinked database.")
        self.db = sqlite3.connect(self.path, timeout=timeout, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version < 2:
                with self.transaction():
                    # A concurrent first invocation may already have initialized the file.
                    version = self.db.execute("PRAGMA user_version").fetchone()[0]
                    if version == 0:
                        for statement in SCHEMA.strip().rstrip(";").split(";"):
                            self.db.execute(statement)
                        version = 1
                    if version == 1:
                        # A heartbeat after switching branches must not hide unmerged work.
                        self.db.execute("ALTER TABLE claims ADD COLUMN claimed_branch TEXT")
                        self.db.execute("UPDATE claims SET claimed_branch="
                                        "(SELECT branch FROM agents WHERE name=owner)")
                        self.db.execute("PRAGMA user_version=2")
                        version = 2
            if version != 2:
                raise Problem("Unsupported database version. Check your Sidetalk version.")
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self, write=True):
        self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield int(self.clock())
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def rows(self, sql, *args):
        return [dict(row) for row in self.db.execute(sql, args)]

    def touch(self, name, *, task=None, ttl=None, join=False):
        """Bind a name to a checkout. An expired lease never silently moves its files."""
        agent_name(name)
        root = str(self.project.root)
        branch = self.project.branch()
        if task is not None:
            task = " ".join(clean(task, 240).split())
        if ttl is not None and not 1 <= ttl <= 604800:
            raise Problem("TTL must be between 1 and 604800 seconds.")
        with self.transaction() as now:
            old = self.db.execute("SELECT * FROM agents WHERE name=?", (name,)).fetchone()
            if old:
                if old["root"] != root:
                    owns = self.db.execute("SELECT 1 FROM claims WHERE owner=?", (name,)).fetchone()
                    if owns or not join or not stale(old, now):
                        raise Conflict(f"{name} belongs to {old['root']}. Use a distinct agent name.")
                if task is None:
                    task = old["task"]
                if ttl is None:
                    ttl = old["ttl"]
            self.db.execute("""
                INSERT INTO agents(name, root, branch, task, seen, ttl) VALUES(?,?,?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET root=excluded.root, branch=excluded.branch,
                  task=excluded.task, seen=excluded.seen, ttl=excluded.ttl, offline=0
                """, (name, root, branch, task or "", now, ttl or DEFAULT_TTL))
        return {"agent": name, "root": root, "branch": branch, "ttl": ttl or DEFAULT_TTL}

    def leave(self, name):
        with self.transaction():
            changed = self.db.execute("UPDATE agents SET offline=1 WHERE name=? AND root=?",
                                      (name, str(self.project.root)))
            if not changed.rowcount:
                raise Problem("This agent has not joined this checkout.")
        return {"offline": name}

    def _post(self, sender, recipient, kind, subject, body, now, parent=None):
        if agent_name(recipient) == sender:
            raise Problem("Choose a different recipient.")
        subject = " ".join(clean(subject, 200).split())
        cursor = self.db.execute("""
            INSERT INTO messages(sender, recipient, kind, subject, body, sent, parent)
            VALUES(?,?,?,?,?,?,?)
            """, (sender, recipient, kind, subject, clean(body, 20000), now, parent))
        return {"id": cursor.lastrowid, "kind": kind, "to": recipient, "parent": parent}

    def send(self, sender, recipient, subject, body, *, question=False):
        with self.transaction() as now:
            return self._post(sender, recipient, "question" if question else "message",
                              subject, body, now)

    def _received(self, name, message_id):
        row = self.db.execute("SELECT * FROM messages WHERE id=? AND recipient=?",
                              (validate_id(message_id), name)).fetchone()
        if not row:
            raise Problem(f"No message #{message_id} addressed to {name}.")
        return row

    def reply(self, name, message_id, body):
        with self.transaction() as now:
            row = self._received(name, message_id)
            result = self._post(name, row["sender"], "reply", row["subject"], body, now, message_id)
            self.db.execute("UPDATE messages SET read=coalesce(read,?) WHERE id=?", (now, message_id))
            return result

    def ack(self, name, ids):
        with self.transaction() as now:
            for mid in ids:
                self._received(name, mid)
                self.db.execute("UPDATE messages SET read=coalesce(read,?), acked=coalesce(acked,?)"
                                " WHERE id=?", (now, now, mid))
        return {"acknowledged": ids}

    def mail(self, name, *, peek=False, history=False, pending=False):
        consume = not (peek or history)
        with self.transaction(write=consume) as now:
            if history:
                where, params = "(recipient=? OR sender=?)", (name, name)
            else:
                where, params = "recipient=? AND " + ("acked IS NULL" if pending else "read IS NULL"), (name,)
            rows = self.rows("""
                SELECT m.*, o.state AS handoff,
                  (SELECT min(id) FROM messages WHERE parent=m.id AND kind='reply') AS answer
                FROM messages m LEFT JOIN offers o ON m.id=o.id WHERE """ + where + " ORDER BY m.id", *params)
            if consume:
                self.db.executemany("UPDATE messages SET read=? WHERE id=? AND read IS NULL",
                                    ((now, row["id"]) for row in rows))
                for row in rows:
                    if row["read"] is None:
                        row["read"] = now
        return rows

    def notices(self, name, warning=None):
        """Reserve only notification IDs. Neither reading nor acknowledging is implicit."""
        with self.transaction() as now:
            ids = [row[0] for row in self.db.execute(
                "SELECT id FROM messages WHERE recipient=? AND noticed IS NULL AND read IS NULL"
                " ORDER BY id LIMIT 20", (name,))]
            self.db.executemany("UPDATE messages SET noticed=? WHERE id=?", ((now, i) for i in ids))
            warn = False
            if warning is not None:
                warn = self.db.execute("UPDATE agents SET warning=? WHERE name=? AND warning IS NOT ?",
                                       (warning, name, warning)).rowcount > 0
        return ids, bool(warning and warn)

    def has_unread(self, name):
        return self.db.execute("SELECT 1 FROM messages WHERE recipient=? AND read IS NULL",
                               (name,)).fetchone() is not None

    def response(self, sender, mid, ack):
        original = self.db.execute("SELECT acked FROM messages WHERE id=? AND sender=?",
                                   (validate_id(mid), sender)).fetchone()
        if not original:
            raise Problem("Expected a message sent by this agent.")
        if ack:
            return {"acknowledged": mid} if original["acked"] is not None else None
        return self.rows("SELECT *, NULL AS handoff, NULL AS answer FROM messages"
                         " WHERE parent=? AND kind='reply' ORDER BY id", mid)

    def claims(self):
        return self.rows("""
            SELECT path,owner,since,offer,root,branch,claimed_branch,seen,ttl,offline
            FROM claims JOIN agents ON owner=name ORDER BY path
            """)

    def _branch(self, name):
        row = self.db.execute("SELECT branch FROM agents WHERE name=? AND root=? AND offline=0",
                              (name, str(self.project.root))).fetchone()
        if not row:
            raise Conflict("Session changed. Join this checkout again.")
        return row["branch"]

    def check(self, name, paths, *, reserve=False, required=False):
        with self.transaction(write=reserve) as now:
            held = {row["path"]: row for row in self.claims()}
            errors = []
            for path in paths:
                claim = held.get(path)
                if claim and claim["owner"] != name:
                    flag = " (stale, review before recovery)" if stale(claim, now) else ""
                    errors.append(f"{path} held by {claim['owner']}{flag}")
                elif not claim and required:
                    errors.append(f"{path} unclaimed")
            if errors:
                raise Conflict(", ".join(errors))
            if reserve:
                branch = self._branch(name)
                self.db.executemany("INSERT INTO claims(path, owner, since, claimed_branch)"
                                    " VALUES(?,?,?,?) ON CONFLICT(path) DO NOTHING",
                                    ((p, name, now, branch) for p in paths))
        return {"claimed" if reserve else "clear": paths}

    def _owned(self, name, paths):
        owned = {r["path"]: r["offer"] for r in self.rows(
            "SELECT path,offer FROM claims WHERE owner=?", name)}
        if paths is None:
            paths = list(owned)
        for path in paths:
            if path not in owned:
                raise Conflict(f"{name} does not own {path}.")
            if owned[path] is not None:
                raise Conflict(f"Cancel handoff #{owned[path]} before changing {path}.")
        return paths

    def release(self, name, paths):
        with self.transaction():
            paths = self._owned(name, paths)
            self.db.executemany("DELETE FROM claims WHERE path=?", ((p,) for p in paths))
        return {"released": paths}

    def handoff(self, name, recipient, paths, note):
        with self.transaction() as now:
            paths = self._owned(name, paths)
            if not paths:
                raise Problem("No claims to hand off.")
            body = "\n".join(paths) + ("\n\n" + note if note else "")
            result = self._post(name, recipient, "handoff", "Reservation handoff", body, now)
            mid = result["id"]
            self.db.execute("INSERT INTO offers(id) VALUES(?)", (mid,))
            self.db.executemany("UPDATE claims SET offer=? WHERE path=?", ((mid, p) for p in paths))
        return result

    def resolve(self, name, mid, action):
        state = {"accept": "accepted", "decline": "declined", "cancel": "cancelled"}[action]
        with self.transaction() as now:
            offer = self.db.execute("""
                SELECT m.*,o.state FROM offers o JOIN messages m ON m.id=o.id WHERE o.id=?
                """, (validate_id(mid),)).fetchone()
            if not offer or offer["state"] != "pending":
                raise Conflict(f"No pending handoff #{mid}.")
            sender, recipient = offer["sender"], offer["recipient"]
            if name != (sender if action == "cancel" else recipient):
                raise Conflict("This agent cannot resolve that handoff.")
            owner = recipient if action == "accept" else sender
            if action == "accept":
                self.db.execute("UPDATE claims SET offer=NULL, owner=?, since=?, claimed_branch=?"
                                " WHERE offer=?", (owner, now, self._branch(owner), mid))
            else:
                self.db.execute("UPDATE claims SET offer=NULL WHERE offer=?", (mid,))
            self.db.execute("UPDATE offers SET state=? WHERE id=?", (state, mid))
            self.db.execute("UPDATE messages SET read=coalesce(read,?) WHERE id=?", (now, mid))
            self._post(name, recipient if action == "cancel" else sender, "update",
                       "Handoff " + state, f"Handoff #{mid} {state}.", now, mid)
        return {"handoff": mid, "state": state, "owner": owner}

    def recover(self, name, owner, paths, *, reviewed=False):
        if name == owner:
            raise Problem("Use heartbeat to renew your own claims.")
        with self.transaction(write=False) as now:
            previous = self._stale_owner(owner, paths, now)
        # Never run Git with a database write lock held. Recheck the snapshot on return.
        risks = recovery_risks(self.project, previous)
        if risks and not reviewed:
            raise Conflict("Review before recovery: " + ", ".join(risks) +
                           ". After checking the work, repeat with --reviewed.")
        with self.transaction() as now:
            current = self._stale_owner(owner, paths, now)
            if current != previous:
                raise Conflict("Ownership changed during review. Check status again.")
            for offer in {row["offer"] for row in current if row["offer"] is not None}:
                self.db.execute("UPDATE offers SET state='superseded' WHERE id=?", (offer,))
                self.db.execute("UPDATE claims SET offer=NULL WHERE offer=?", (offer,))
                recipient = self.db.execute("SELECT recipient FROM messages WHERE id=?", (offer,)).fetchone()[0]
                if recipient != name:
                    self._post(name, recipient, "update", "Handoff superseded",
                               f"Recovery superseded handoff #{offer}.", now, offer)
            branch = self._branch(name)
            self.db.executemany("UPDATE claims SET owner=?,since=?,claimed_branch=? WHERE path=?",
                                ((name, now, branch, p) for p in paths))
            self._post(name, owner, "update", "Stale reservations recovered", "\n".join(paths), now)
        return {"recovered": paths, "from": owner, "risks": risks}

    def _stale_owner(self, owner, paths, now):
        wanted = set(paths)
        rows = [c for c in self.claims() if c["path"] in wanted]
        if len(rows) != len(wanted) or any(c["owner"] != owner or not stale(c, now) for c in rows):
            raise Conflict(f"All requested paths must still be held by stale agent {owner}.")
        return rows

    def snapshot(self):
        with self.transaction(write=False) as now:
            agents = self.rows("""
                SELECT a.*, (SELECT count(*) FROM messages WHERE recipient=a.name AND read IS NULL)
                    AS unread FROM agents a ORDER BY name
                """)
            claims = self.claims()
            for row in agents + claims:
                row["stale"] = stale(row, now)
            offers = self.rows("SELECT m.id,sender,recipient FROM offers o JOIN messages m"
                               " ON m.id=o.id WHERE state='pending' ORDER BY m.id")
            recent = self.rows("SELECT id,sender,recipient,kind,subject,sent,read,acked,parent"
                               " FROM messages ORDER BY id DESC LIMIT 10")
            return {"now": now, "agents": agents, "claims": claims, "offers": offers,
                    "recent": recent}
