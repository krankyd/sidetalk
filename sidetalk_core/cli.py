"""Sidetalk command-line interface."""
import argparse
from contextlib import closing
import json
import math
import os
import sqlite3
import subprocess
import sys
import time

from . import RELEASES, __version__, display, doctor, hooks
from .activity import batch
from .audit import audit
from .project import Conflict, Guidance, Problem, Project, agent_name
from .store import Store


def parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("-C", "--directory", help="run from this Git worktree or subdirectory")
    common.add_argument("--agent", help="session name (default: SIDETALK_AGENT)")
    common.add_argument("--json", action="store_true", help="machine-readable output")
    root = argparse.ArgumentParser(prog="sidetalk", parents=[common],
                                   description="Coordinate local agents across linked Git worktrees.")
    root.add_argument("--version", action="version", version=f"sidetalk {__version__}")
    commands = root.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, description):
        return commands.add_parser(name, parents=[common], help=description, description=description)

    version = command("version", "Show the app, database schema and runtime versions.")
    version.add_argument("--history", action="store_true", help="include bundled release notes")
    init = command("init", "Choose fresh state or import a verified earlier database.")
    choice = init.add_mutually_exclusive_group(required=True)
    choice.add_argument("--fresh", dest="initialize", action="store_const", const="fresh")
    choice.add_argument("--import-legacy", dest="initialize", action="store_const", const="import")
    health = command("doctor", "Check the local database, session and project hooks.")
    health.add_argument("--redact", action="store_true", help="omit paths, branches and agent names")
    health.add_argument("--pair", metavar="PEER", help="check shared state with a second terminal")
    health.add_argument("--expect-id", help="require the database ID printed by the other terminal")
    command("questions", "List unanswered questions. Use --agent to filter.")
    command("show", "Inspect one sent or received message without consuming it.").add_argument("id", type=int)
    log = command("activity", "Show ownership changes, newest first.")
    log.add_argument("--limit", type=int, default=50)
    log.add_argument("path", nargs="?")
    prune = command("prune", "Preview removal of completed, acknowledged conversations.")
    prune.add_argument("--days", required=True, type=int, help="minimum age in days")
    prune.add_argument("--apply", action="store_true", help="permanently remove the eligible threads")
    join = command("join", "Register a session and renew its reservations.")
    join.add_argument("name", nargs="?")
    join.add_argument("--task")
    join.add_argument("--new-session", action="store_true", help="retire an inactive, claim-free identity")
    join.add_argument("--ttl", type=int, help="stale after this many seconds of inactivity (default 1800)")
    command("heartbeat", "Renew presence and all reservations.")
    command("leave", "Mark this session offline, retaining reservations for review.")
    command("status", "Show sessions, reservations, handoffs and recent mail.")
    board = command("dashboard", "Watch this repository in the terminal.")
    board.add_argument("--once", action="store_true")
    board.add_argument("--interval", type=float, default=1, metavar="SECONDS")

    for verb in ("send", "ask", "reply"):
        mail = command(verb, {"send": "Send a message.", "ask": "Ask a question.",
                              "reply": "Reply to a received message."}[verb])
        mail.add_argument("--from", dest="sender", help="sender name in place of --agent")
        if verb == "reply":
            mail.add_argument("id", type=int)
        else:
            mail.add_argument("--to", required=True)
            mail.add_argument("--subject", default="Question" if verb == "ask" else "Message")
        mail.add_argument("body", nargs="?", help="omit to read from stdin")
    inbox = command("inbox", "Read new messages without acknowledging them.")
    inbox.add_argument("name", nargs="?")
    inbox.add_argument("--pending", action="store_true", help="include read but unacknowledged mail")
    mode = inbox.add_mutually_exclusive_group()
    mode.add_argument("--peek", action="store_true", help="leave unread")
    mode.add_argument("--watch", action="store_true", help="follow incoming mail until Ctrl-C")
    command("history", "Show sent and received messages.").add_argument("name", nargs="?")
    command("ack", "Acknowledge receipt.").add_argument("ids", nargs="+", type=int)
    wait = command("wait", "Wait for a reply to a sent message.")
    wait.add_argument("id", type=int)
    wait.add_argument("--timeout", type=float, default=60, metavar="SECONDS")
    wait.add_argument("--ack", action="store_true", help="wait for acknowledgement instead")

    for verb, description in [
        ("claim", "Reserve all listed files and resources atomically."),
        ("check", "Check availability without reserving."),
        ("release", "Release your reservations."),
        ("handoff", "Offer reservations to another session."),
        ("recover", "Take over stale reservations after checking Git."),
    ]:
        p = command(verb, description)
        p.add_argument("paths", nargs="*", help="exact files or named resources such as @issue:42")
        p.add_argument("--issue", help="also include @issue:NUMBER")
        if verb in ("release", "handoff"):
            p.add_argument("--all", action="store_true", help="include every reservation you hold")
        if verb == "handoff":
            p.add_argument("--to", required=True)
            p.add_argument("--note", default="")
        if verb == "recover":
            p.add_argument("--from", required=True, dest="owner")
            p.add_argument("--reviewed", action="store_true",
                           help="confirm review of unavailable, dirty or unmerged work")
        if verb == "check":
            p.add_argument("--required", action="store_true", help="also reject unclaimed paths")
    for verb in ("accept", "cancel", "decline"):
        command(verb, f"{verb.capitalize()} a pending handoff.").add_argument("id", type=int)
    command("audit", "Compare reservations with Git changes across all linked worktrees.")
    for verb in ("hooks", "hook"):
        p = command(verb, "Print native hook JSON or merge into project settings."
                    if verb == "hooks" else "Handle a native hook event on stdin.")
        p.add_argument("client", choices=hooks.CONFIGS)
        p.add_argument("--strict", action="store_true", help="require reservations for known edits")
        if verb == "hook":
            p.add_argument("--database-id", help=argparse.SUPPRESS)
        if verb == "hooks":
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--install", action="store_true", help="merge into project settings (Codex uses the main checkout)")
            mode.add_argument("--remove", action="store_true", help="remove matching groups only")
    return root


def output(args, data, lines=None):
    if args.json:
        print(json.dumps(data), flush=True)
        return
    if lines is None:
        lines = [f"{key}  {value}" for key, value in data.items() if value is not None]
    print("\n".join(display.safe(line) for line in lines), flush=True)


def report_more(count):
    if count:
        # Keep stdout as one JSON array for scripts.
        print(f"sidetalk: {count} more. Handle these, then run inbox again. With --pending, "
              "acknowledge handled messages first. With --peek, use show ID.", file=sys.stderr)


def watch(args, store, name, ttl):
    if args.pending:
        raise Problem("Use --watch for new mail or --pending for outstanding mail.")
    renew = time.monotonic() + ttl / 3
    while True:
        if time.monotonic() >= renew:
            store.touch(name)
            renew = time.monotonic() + ttl / 3
        if store.has_unread(name):
            store.deliver(name, lambda rows: output(args, rows, display.mail_lines(rows)))
        time.sleep(0.5)


def wait_for(args, store, name, ttl):
    if not math.isfinite(args.timeout) or args.timeout < 0:
        raise Problem("Use a non-negative timeout.")
    deadline = time.monotonic() + args.timeout
    renew = time.monotonic() + ttl / 3
    while True:
        answer = store.response(name, args.id, args.ack)
        if answer:
            output(args, answer, None if args.ack else display.mail_lines(answer))
            return 0
        if time.monotonic() >= deadline:
            output(args, {"timeout": args.id})
            return 4
        if time.monotonic() >= renew:
            store.touch(name)
            renew = time.monotonic() + ttl / 3
        time.sleep(min(0.5, max(0, deadline - time.monotonic())))


def reservation_paths(args, project):
    inputs = list(args.paths)
    if args.issue is not None:
        inputs.append("@issue:" + args.issue)
    if getattr(args, "all", False):
        if inputs:
            raise Problem("--all cannot be combined with paths or --issue.")
        paths = None
    elif inputs:
        paths = project.paths(inputs, follow=args.command in ("claim", "check"))
    else:
        raise Problem("Specify paths, a resource or --issue.")
    return paths


def reservations(args, store, name, paths):
    if args.command == "release":
        return store.release(name, paths)
    if args.command == "handoff":
        return store.handoff(name, args.to, paths, args.note)
    if args.command == "recover":
        return store.recover(name, agent_name(args.owner), paths, reviewed=args.reviewed)
    return store.check(name, paths, reserve=args.command == "claim", required=getattr(args, "required", False))


def run(args, store):
    verb = args.command
    if verb == "init":
        output(args, {"initialized": args.initialize, "database_id": store.identity})
        return 0
    if verb == "doctor":
        report = doctor.diagnose(store, args.agent, args.pair, args.expect_id, args.redact)
        output(args, report, display.diagnostic_lines(report))
        return 3 if report["problems"] else 0
    if verb == "questions":
        rows = store.questions(agent_name(args.agent) if args.agent else None)
        output(args, rows, display.question_lines(rows, int(store.clock())))
        return 0
    if verb == "activity":
        path = store.project.paths([args.path], follow=False)[0] if args.path else None
        rows = store.activity(args.limit, path)
        output(args, rows, display.activity_lines(rows))
        return 0
    if verb == "prune":
        output(args, store.prune(args.days, args.apply))
        return 0
    if verb in ("status", "dashboard"):
        if verb == "dashboard" and not args.once:
            if args.json or not math.isfinite(args.interval) or args.interval < 0.2:
                raise Problem("Use --once with --json. Live intervals must be at least 0.2 seconds.")
            display.dashboard(store, args.interval)
        else:
            state = store.snapshot()
            output(args, state, display.status_lines(state))
        return 0
    if verb == "audit":
        report = audit(store)
        output(args, report, display.audit_lines(report))
        return 0 if report["ok"] else 3

    name = getattr(args, "name", None) or getattr(args, "sender", None) or args.agent
    if not name:
        raise Problem("Set SIDETALK_AGENT or pass --agent NAME.")
    agent_name(name)
    if verb == "show":
        rows = store.message(name, args.id)
        output(args, rows, display.mail_lines(rows))
        return 0
    if verb == "leave":
        output(args, store.leave(name))
        return 0
    if verb == "history" or (verb == "inbox" and args.peek):
        messages = store.mail(name, peek=True, history=verb == "history",
                              pending=getattr(args, "pending", False))
        more = 0
        if verb == "inbox":
            messages, more = batch(messages)
        output(args, messages, display.mail_lines(messages) if messages else ["No messages."])
        report_more(more)
        return 0
    if verb in ("claim", "release", "check", "recover", "handoff"):
        paths = reservation_paths(args, store.project)
    presence = store.touch(name, task=getattr(args, "task", None), ttl=getattr(args, "ttl", None),
                           join=verb == "join", resume=verb == "heartbeat",
                           new_session=getattr(args, "new_session", False))
    if verb in ("heartbeat", "join"):
        result = presence
    elif verb == "inbox":
        if args.watch:
            return watch(args, store, name, presence["ttl"])
        sent = store.deliver(name, lambda rows: output(args, rows, display.mail_lines(rows)), args.pending)
        if sent:
            report_more(sent["remaining"])
        else:
            output(args, [], ["No messages."])
        return 0
    elif verb == "wait":
        return wait_for(args, store, name, presence["ttl"])
    elif verb in ("send", "ask", "reply"):
        body = args.body if args.body is not None else sys.stdin.read(20001)
        if verb == "reply":
            result = store.reply(name, args.id, body)
        else:
            result = store.send(name, args.to, args.subject, body, question=verb == "ask")
    elif verb == "ack":
        result = store.ack(name, args.ids)
    elif verb in ("accept", "cancel", "decline"):
        result = store.resolve(name, args.id, verb)
    else:
        result = reservations(args, store, name, paths)
    output(args, result)
    return 0


ERRORS = (Problem, ValueError, OSError, sqlite3.Error, subprocess.TimeoutExpired, RuntimeError)


def main(argv=None):
    args = parser().parse_args(argv)
    args.json = getattr(args, "json", False)
    args.agent = getattr(args, "agent", None)
    cwd = getattr(args, "directory", ".")
    try:
        if args.command == "version":
            info = doctor.versions()
            if args.history:
                info["releases"] = RELEASES
            output(args, info, display.version_lines(info))
            return 0
        if args.command in ("hook", "hooks"):
            name = args.agent or args.client
            if args.command == "hook":
                payload = json.load(sys.stdin)
                try:
                    response = hooks.handle(payload, name, args.strict, args.client, args.database_id)
                except ERRORS as exc:
                    pre = isinstance(payload, dict) and payload.get("hook_event_name") == "PreToolUse"
                    advice = str(exc) if isinstance(exc, Guidance) else None
                    if pre and (args.strict or isinstance(exc, Conflict)):
                        response = hooks.denial(advice or "Sidetalk could not verify ownership. "
                                                "Check sidetalk doctor and the session identity.")
                    else:
                        response = {"systemMessage": advice or "Sidetalk unavailable or offline. "
                                    "Check sidetalk doctor and the session name."}
                print(json.dumps(response))
            elif args.install or args.remove:
                output(args, hooks.configure(Project(cwd), args.client, name, args.strict, args.remove))
            else:
                print(json.dumps(hooks.definition(args.client, name, args.strict), indent=2))
                print("sidetalk: Preview only. Use --install, which binds hooks to this project's database.",
                      file=sys.stderr)
            return 0
        args.agent = args.agent or os.environ.get("SIDETALK_AGENT")
        with closing(Store(Project(cwd), initialize=getattr(args, "initialize", None))) as store:
            return run(args, store)
    except KeyboardInterrupt:
        return 130
    except ERRORS as exc:
        error = ("Sidetalk could not complete the redacted check. Inspect doctor locally."
                 if getattr(args, "redact", False) else display.safe(exc))
        print(json.dumps({"error": error}) if args.json else f"sidetalk: {error}", file=sys.stderr)
        return 3 if isinstance(exc, Conflict) else 2
