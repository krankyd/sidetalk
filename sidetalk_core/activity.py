"""Conversation views, retention and reservation history for the local SQLite store."""
import uuid

from .project import Problem


BATCH_MESSAGES = 20
BATCH_CHARACTERS = 40000


def batch(rows):
    """Bound one inbox read, unread mail first. Always include at least one message."""
    chosen, size = [], 0
    for row in sorted(rows, key=lambda r: (r["read"] is not None, r["id"])):
        size += len(row["subject"]) + len(row["body"])
        if chosen and (len(chosen) == BATCH_MESSAGES or size > BATCH_CHARACTERS):
            break
        chosen.append(row)
    return sorted(chosen, key=lambda r: r["id"]), len(rows) - len(chosen)


def validate_id(value):
    if not 0 < value < 2**63:
        raise Problem("Expected a positive message ID.")
    return value


class Activity:
    def _record(self, now, action, actor, paths, *, peer=None, offer=None, reviewed=False):
        self.db.executemany(
            "INSERT INTO activity(at,action,actor,path,peer,offer,reviewed) VALUES(?,?,?,?,?,?,?)",
            ((now, action, actor, path, peer, offer, int(reviewed)) for path in paths))

    def activity(self, limit=50, path=None):
        if not 1 <= limit <= 1000:
            raise Problem("Use a history limit between 1 and 1000.")
        return self.rows("SELECT * FROM activity WHERE (? IS NULL OR path=?) ORDER BY id DESC LIMIT ?",
                         path, path, limit)

    def questions(self, name=None):
        return self.rows("""
            SELECT id, sender, recipient, subject, sent, read, acked, parent, kind
            FROM messages q WHERE kind='question'
            AND (? IS NULL OR sender=? OR recipient=?)
            AND NOT EXISTS (SELECT 1 FROM messages WHERE parent=q.id AND kind='reply')
            ORDER BY id""", name, name, name)

    def message(self, name, mid):
        rows = self.rows("""
            SELECT m.id,m.sender,m.recipient,m.kind,m.subject,m.body,m.sent,m.parent,
                m.noticed,m.read,m.acked,o.state AS handoff,
              (SELECT min(id) FROM messages WHERE parent=m.id AND kind='reply') AS answer
            FROM messages m LEFT JOIN offers o ON o.id=m.id
            WHERE m.id=? AND (m.sender=? OR m.recipient=?)""", validate_id(mid), name, name)
        if not rows:
            raise Problem("No matching message for this agent.")
        return rows

    def prune(self, days, apply=False):
        """A thread is retained in full if any part is recent, pending or unanswered."""
        if not 1 <= days <= 36500:
            raise Problem("Choose an age of 1 to 36500 days.")
        with self.transaction(write=apply) as now:
            cutoff = now - 86400 * days
            rows = self.rows("""
                SELECT m.id, m.parent, m.kind, m.sent, m.acked, o.state
                FROM messages m LEFT JOIN offers o ON m.id=o.id ORDER BY m.id""")
            roots = {}
            keep = set()
            answers = {r["parent"] for r in rows if r["kind"] == "reply"}
            for row in rows:
                mid = row["id"]
                # Parents are always older. Never delete a partial conversation.
                root = roots[mid] = roots[row["parent"]] if row["parent"] else mid
                if (row["sent"] >= cutoff or row["acked"] is None or row["acked"] >= cutoff
                        or row["state"] == "pending" or
                        (row["kind"] == "question" and mid not in answers)):
                    keep.add(root)
            eligible = [mid for mid, root in roots.items() if root not in keep]
            if apply:
                for mid in reversed(eligible):
                    self.db.execute("DELETE FROM offers WHERE id=?", (mid,))
                    self.db.execute("DELETE FROM messages WHERE id=?", (mid,))
            return {"applied": apply, "days": days, "messages": len(eligible),
                    "threads": len(set(roots.values()) - keep), "retained": len(rows) - len(eligible),
                    "database_bytes": self.path.stat().st_size}

    def deliver(self, name, render, pending=False):
        """Lease a batch briefly so slow pipes never hold a SQLite writer lock. Report what is left."""
        token = uuid.uuid4().hex
        with self.transaction() as now:
            rows = self._mail_rows(name, pending=pending, available_at=now)
            if not rows:
                return None
            rows, more = batch(rows)
            self.db.executemany("UPDATE messages SET delivery=?,delivery_until=? WHERE id=?",
                                ((token, now + 60, row["id"]) for row in rows))
        try:
            for row in rows:
                if row["read"] is None:
                    row["read"] = now
            render(rows)
        except BaseException:
            with self.transaction():
                self.db.execute("UPDATE messages SET delivery=NULL,delivery_until=NULL WHERE delivery=?",
                                (token,))
            raise
        with self.transaction() as read_at:
            self.db.execute("UPDATE messages SET read=coalesce(read,?),delivery=NULL,"
                            "delivery_until=NULL WHERE delivery=?", (read_at, token))
        return {"remaining": more}
