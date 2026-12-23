"""Repository-local state. Every read/modify/write operation holds one SQLite transaction."""
from contextlib import contextmanager
import sqlite3
import time
import uuid

from . import SCHEMA_VERSION
from .activity import Activity, validate_id
from .project import Conflict, Guidance, Problem, agent_name, clean, remaining
from .upgrade import database_path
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


class Store(Activity):
    def __init__(self, project, *, clock=time.time, timeout=5, initialize=None):
        self.project = project
        self.clock = clock
        self.path = database_path(project, initialize)
        self.db = sqlite3.connect(self.path, timeout=remaining(timeout), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version < SCHEMA_VERSION:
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
                    if version == 2:
                        self._upgrade_v3()
                        version = 3
            if version != SCHEMA_VERSION:
                raise Problem("Unsupported database version. Check your Sidetalk version.")
            self.identity = self.db.execute("SELECT database_id FROM metadata").fetchone()[0]
        except BaseException:
            self.db.close()
            raise

    def _upgrade_v3(self):
        statements = [
            "CREATE TABLE metadata(database_id TEXT PRIMARY KEY, last_id INTEGER NOT NULL)",
            "ALTER TABLE messages ADD COLUMN delivery TEXT",
            "ALTER TABLE messages ADD COLUMN delivery_until INTEGER",
            "ALTER TABLE agents ADD COLUMN session TEXT",
            """CREATE TABLE activity(id INTEGER PRIMARY KEY, at INTEGER NOT NULL,
               action TEXT NOT NULL, actor TEXT NOT NULL, path TEXT NOT NULL, peer TEXT,
               offer INTEGER, reviewed INTEGER NOT NULL)""",
            "CREATE INDEX activity_path ON activity(path,id)",
            """CREATE TABLE hook_events(agent TEXT, client TEXT, event TEXT, at INTEGER,
               PRIMARY KEY(agent,client,event))""",
            "CREATE TABLE installed(path TEXT PRIMARY KEY, digest TEXT NOT NULL)",
            """CREATE TABLE probes(agent TEXT, peer TEXT, at INTEGER,
               PRIMARY KEY(agent,peer))""",
        ]
        for statement in statements:
            self.db.execute(statement)
        self.db.execute("INSERT INTO metadata SELECT ?, coalesce(max(id),0) FROM messages",
                        (uuid.uuid4().hex,))
        self.db.execute("PRAGMA user_version=3")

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

    def touch(self, name, *, task=None, ttl=None, join=False, resume=False, new_session=False,
              session=None, event=None):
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
                moving = old["root"] != root
                if moving or new_session:
                    owns = self.db.execute("SELECT 1 FROM claims WHERE owner=?", (name,)).fetchone()
                    if owns or not join or not stale(old, now):
                        raise Conflict(f"{name} is active or has claims. Use a distinct agent name.")
                    self._retire_offers(name, now)
                    self.db.execute("DELETE FROM hook_events WHERE agent=?", (name,))
                    self.db.execute("DELETE FROM probes WHERE agent=? OR peer=?", (name, name))
                else:
                    if old["offline"] and not (join or resume):
                        raise Guidance("Agent is offline. To resume, run "
                                       f"sidetalk --agent {name} join in this worktree.")
                    if event and old["session"] and session != old["session"]:
                        if not stale(old, now):
                            raise Guidance(
                                f"Another session is using {name}. If it has ended, run sidetalk "
                                f"--agent {name} leave, then sidetalk --agent {name} join. "
                                "Its reservations are kept. Otherwise use a distinct name.")
                        # Same name and checkout after expiry. Old offers need a fresh review.
                        self._retire_offers(name, now)
                    elif join and stale(old, now):
                        # An explicit join lets the next native session bind to this name.
                        session = None
                    else:
                        session = session or old["session"]
                    if task is None:
                        task = old["task"]
                    if ttl is None:
                        ttl = old["ttl"]
            self.db.execute("""
                INSERT INTO agents(name,root,branch,task,seen,ttl,session) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET root=excluded.root, branch=excluded.branch,
                  task=excluded.task, seen=excluded.seen, ttl=excluded.ttl, offline=0,
                  session=excluded.session
                """, (name, root, branch, task or "", now, ttl or DEFAULT_TTL, session))
            if event:
                self.db.execute("INSERT OR REPLACE INTO hook_events VALUES(?,?,?,?)",
                                (name, *event, now))
        return {"agent": name, "root": root, "branch": branch, "ttl": ttl or DEFAULT_TTL}

    def _retire_offers(self, name, now):
        pending = self.rows("SELECT o.id,m.sender FROM offers o JOIN messages m ON o.id=m.id "
                            "WHERE recipient=? AND state='pending'", name)
        for row in pending:
            mid = row["id"]
            paths = [r[0] for r in self.db.execute("SELECT path FROM claims WHERE offer=?", (mid,))]
            self._record(now, "supersede", name, paths, peer=row["sender"], offer=mid)
            self.db.execute("UPDATE offers SET state='superseded' WHERE id=?", (mid,))
            self.db.execute("UPDATE claims SET offer=NULL WHERE offer=?", (mid,))
            self._post(name, row["sender"], "update", "Handoff superseded",
                       f"Session changed. Please review and re-offer handoff #{mid}.", now, mid)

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
        self.db.execute("UPDATE metadata SET last_id=last_id+1")
        cursor = self.db.execute("""
            INSERT INTO messages(id, sender, recipient, kind, subject, body, sent, parent)
            SELECT last_id,?,?,?,?,?,?,? FROM metadata
            """, (sender, recipient, kind, subject, clean(body, 20000), now, parent))
        return {"id": cursor.lastrowid, "kind": kind, "to": recipient, "parent": parent}

    def send(self, sender, recipient, subject, body, *, question=False):
        with self.transaction() as now:
            result = self._post(sender, recipient, "question" if question else "message",
                                subject, body, now)
            return self._check_recipient(result)

    def _check_recipient(self, result):
        """Mail may precede a peer's first join, so an unknown name is only a warning."""
        if not self.db.execute("SELECT 1 FROM agents WHERE name=?", (result["to"],)).fetchone():
            result["warning"] = f"No agent named {result['to']} has joined yet. Check the name."
        return result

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

    def _mail_rows(self, name, history=False, pending=False, available_at=None):
        if history:
            where, params = "(recipient=? OR sender=?)", (name, name)
        else:
            where, params = "recipient=? AND " + ("acked IS NULL" if pending else "read IS NULL"), (name,)
        if available_at is not None:
            where += " AND (delivery_until IS NULL OR delivery_until<=?)"
            params += (available_at,)
        return self.rows("""
            SELECT m.id, m.sender, m.recipient, m.kind, m.subject, m.body, m.sent, m.parent,
              m.noticed, m.read, m.acked, o.state AS handoff,
              (SELECT min(id) FROM messages WHERE parent=m.id AND kind='reply') AS answer
            FROM messages m LEFT JOIN offers o ON m.id=o.id WHERE """ + where + " ORDER BY m.id", *params)

    def mail(self, name, *, peek=False, history=False, pending=False):
        consume = not (peek or history)
        with self.transaction(write=consume) as now:
            rows = self._mail_rows(name, history, pending, now if consume else None)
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
        return self.rows("SELECT id,sender,recipient,kind,subject,body,sent,parent,noticed,read,acked,"
                         " NULL AS handoff, NULL AS answer FROM messages"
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
                self._record(now, "claim", name, [p for p in paths if p not in held])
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
        with self.transaction() as now:
            paths = self._owned(name, paths)
            self._record(now, "release", name, paths)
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
            self._record(now, "offer", name, paths, peer=recipient, offer=mid)
            self.db.execute("INSERT INTO offers(id) VALUES(?)", (mid,))
            self.db.executemany("UPDATE claims SET offer=? WHERE path=?", ((mid, p) for p in paths))
            return self._check_recipient(result)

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
            paths = [row[0] for row in self.db.execute("SELECT path FROM claims WHERE offer=?", (mid,))]
            self._record(now, action, name, paths, peer=recipient if name == sender else sender, offer=mid)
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
                bundle = [r[0] for r in self.db.execute("SELECT path FROM claims WHERE offer=?", (offer,))]
                self._record(now, "supersede", name, bundle, peer=owner, offer=offer)
                self.db.execute("UPDATE offers SET state='superseded' WHERE id=?", (offer,))
                self.db.execute("UPDATE claims SET offer=NULL WHERE offer=?", (offer,))
                recipient = self.db.execute("SELECT recipient FROM messages WHERE id=?", (offer,)).fetchone()[0]
                if recipient != name:
                    self._post(name, recipient, "update", "Handoff superseded",
                               f"Recovery superseded handoff #{offer}.", now, offer)
            branch = self._branch(name)
            self._record(now, "recover", name, paths, peer=owner, reviewed=reviewed)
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
                SELECT name,root,branch,task,seen,ttl,offline, (SELECT count(*) FROM messages WHERE recipient=a.name AND read IS NULL)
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
                    "recent": recent, "questions": self.questions()}
