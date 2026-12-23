"""Local installation and shared-state checks. Never include mail or raw session IDs."""
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys

from . import SCHEMA_VERSION, __version__, hooks
from .project import Problem, agent_name, git


def versions():
    return {"sidetalk": __version__, "schema": SCHEMA_VERSION, "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version}


def inspect_hook(project, client, database_id):
    root = hooks.settings_root(project, client)
    path = root / hooks.CONFIGS[client]
    result = {"state": "absent", "git_visible": False}
    if path.is_symlink() or path.parent.is_symlink():
        return dict(result, state="symlink")
    if not path.exists():
        return result
    result["git_visible"] = bool(git(root, "ls-files", "--cached", "--others",
                                     "--exclude-standard", "--", hooks.CONFIGS[client]))
    try:
        config = json.loads(path.read_bytes())
        groups = config.get("hooks", {})
        names = set()
        counts = []
        wrong_id = False
        missing = False
        exposed = False
        for event in hooks.EVENTS:
            count = 0
            for group in groups.get(event, []):
                for handler in group.get("hooks", []):
                    parts = hooks.command_parts(handler, client)
                    if parts:
                        count += 1
                        names.add(parts[3])
                        missing |= not all(Path(p).is_file() for p in parts[:2])
                        exposed |= hooks.inside_worktree(project, parts[:2])
                        wrong_id |= "--database-id" not in parts or parts[-1] != database_id
            counts.append(count)
    except (AttributeError, ValueError, TypeError, OSError):
        return dict(result, state="invalid")
    if max(counts) == 0:
        state = "absent"
    elif max(counts) > 1 or len(names) != 1:
        state = "duplicate"
    elif min(counts) == 0:
        state = "incomplete"
    elif not (project.root / hooks.CONFIGS[client]).parent.is_dir():
        state = "not loaded in this worktree, run install here"
    elif missing:
        state = "missing executable"
    elif exposed:
        state = "launcher inside project"
    elif wrong_id:
        state = "unbound or different database"
    else:
        state = "configured"
    return dict(result, state=state, names=sorted(names))


def diagnose(store, name, pair, expected, redact):
    if name:
        agent_name(name)
    result = versions()
    result.update(database_id=store.identity, project_id=store.project.key[:12],
                  database_bytes=store.path.stat().st_size,
                  integrity=store.db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                  and not store.db.execute("PRAGMA foreign_key_check").fetchone())
    result["storage"] = ("custom" if os.environ.get("SIDETALK_HOME")
                         else "temporary, the system may delete it. Set SIDETALK_HOME to keep it")
    result["repository_identity"] = ("path, inode and creation time" if store.project.has_creation_time else
                                     "path and inode only. State from a deleted repository could reappear")
    problems = []
    if not result["integrity"]:
        problems.append("Database integrity check failed")
    if expected and expected != store.identity:
        problems.append("Database ID differs from the expected ID")
    if not redact:
        result.update(agent=name, branch=store.project.branch(), worktree=str(store.project.root),
                      database=str(store.path), executable=str(Path(sys.argv[0]).resolve()))
    events = store.rows("SELECT agent,client,event,at FROM hook_events ORDER BY at DESC")
    result["last_hooks"] = [{k: v for k, v in e.items() if k != "agent" or not redact} for e in events]
    result["hooks"] = {}
    for client in hooks.CONFIGS:
        info = inspect_hook(store.project, client, store.identity)
        if info["state"] not in ("absent", "configured"):
            problems.append(f"{client} hooks need attention")
        if redact:
            info.pop("names", None)
        result["hooks"][client] = info
    if pair:
        if not name or agent_name(pair) == name:
            raise Problem("Pair two different names with --agent NAME --pair PEER.")
        if not problems:
            with store.transaction() as now:
                store.db.execute("DELETE FROM probes WHERE at<=?", (now - 300,))
                store.db.execute("INSERT OR REPLACE INTO probes VALUES(?,?,?)", (name, pair, now))
                seen = store.db.execute("SELECT 1 FROM probes WHERE agent=? AND peer=?",
                                        (pair, name)).fetchone()
                result["pair"] = "confirmed" if seen else "waiting for the other terminal"
    result["problems"] = problems
    return result
