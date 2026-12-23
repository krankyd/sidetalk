"""Plain text for pipes and a redrawable terminal view. No peer-provided escape codes."""
import shutil
import sys
import time
import unicodedata


def safe(value):
    return "".join(c if c.isprintable() else "?" for c in str(value))


def age(seconds):
    seconds = max(0, seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h"


def receipt(message):
    return "acked" if message["acked"] is not None else "read" if message["read"] is not None else "new"


def summary(message):
    parent = f" to #{message['parent']}" if message["parent"] else ""
    when = time.strftime("%H:%M:%S", time.localtime(message["sent"]))
    return (f"#{message['id']}  {when}  {message['sender']} → {message['recipient']}  "
            f"{message['kind']}{parent} [{receipt(message)}]  {message['subject']}")


def mail_lines(messages):
    for m in messages:
        extra = f"  [{m['handoff']}]" if m["handoff"] else ""
        if m["answer"]:
            extra += f"  [answered #{m['answer']}]"
        yield summary(m) + extra
        for line in m["body"].splitlines():
            yield "  │ " + line.expandtabs(4)
        yield ""


def status_lines(state):
    now = state["now"]
    stamp = time.strftime("%H:%M:%S", time.localtime(now))
    yield f"SIDETALK   {stamp}    {len(state['agents'])} agents    {len(state['claims'])} reservations"
    yield ""
    yield "AGENTS     last seen   inbox   branch / worktree / task"
    for agent in state["agents"]:
        status = "offline" if agent["offline"] else "stale" if agent["stale"] else "active"
        task = f"  ·  {agent['task']}" if agent["task"] else ""
        yield (f"  {agent['name']} [{status}]  {age(now - agent['seen'])} ago   "
               f"{agent['unread']} new   {agent['branch']}  {agent['root']}{task}")
    if not state["agents"]:
        yield "  No sessions yet. Run sidetalk join NAME."
    yield ""
    yield "HANDOFFS"
    for offer in state["offers"]:
        yield f"  #{offer['id']}  {offer['sender']} → {offer['recipient']}  awaiting acceptance"
    if not state["offers"]:
        yield "  None pending"
    yield ""
    yield "RECENT MAIL"
    for message in state["recent"]:
        yield "  " + summary(message)
    if not state["recent"]:
        yield "  No messages"
    yield ""
    yield "RESERVATIONS"
    for claim in state["claims"]:
        flag = " [stale]" if claim["stale"] else ""
        offer = f" → #{claim['offer']}" if claim["offer"] else ""
        yield f"  {claim['owner']}{flag}{offer}  {claim['path']}"
    if not state["claims"]:
        yield "  No files reserved"


def audit_lines(report):
    for error in report["errors"]:
        yield f"Cannot verify  {error}"
    for change in report["changes"]:
        flags = ", ".join(change["flags"]) or "reserved"
        owner = change["owner"] or "-"
        yield f"{flags}  {change['path']}  owner={owner}  {' | '.join(change['roots'])}"
    if report["ok"]:
        yield "No reservation violations found."


def fit(line, width):
    cells = 0
    for i, char in enumerate(line):
        cells += 2 if unicodedata.east_asian_width(char) in "WF" else 1
        if cells > width:
            return line[:i]
    return line


def dashboard(store, interval):
    if not sys.stdout.isatty():
        raise ValueError("Live dashboard needs a terminal. Use dashboard --once for pipes.")
    try:
        print("\033[?1049h\033[?25l", end="")
        while True:
            width, height = shutil.get_terminal_size()
            lines = [fit(safe(line), width - 1) for line in status_lines(store.snapshot())]
            shown = max(1, height - 2)
            footer = "Ctrl-C to close"
            if len(lines) > shown:
                footer += f"   ·   {len(lines) - shown} hidden lines, use status for all"
            print("\033[H\033[J" + "\n".join(lines[:shown]) + "\n" + fit(footer, width - 1),
                  end="", flush=True)
            time.sleep(interval)
    finally:
        print("\033[?25h\033[?1049l", end="", flush=True)
