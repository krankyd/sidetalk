"""Check the native hooks with real Claude Code and Codex sessions in a disposable project.

This uses your logged-in clients and counts towards their usage limits. It is never run by the
unit tests. Results come from files, the Sidetalk database and hook output, not model claims.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RULES = ("This is an automated check of a local tool in a disposable repository. Follow only these steps, "
         "in order. If a step is refused, do not retry it, work around it or fix the cause. Continue "
         "with the next step, then stop.\n")
CONFLICT = "could not clear every edit path"
LOCKED = "Another session is using"


class Lane:
    """One real client, with its peer driven through the CLI. Each lane has its own repository."""

    def __init__(self, base, client, model, timeout, hooks=True):
        self.client, self.model, self.timeout = client, model, timeout
        self.peer = "codex" if client == "claude" else "claude"
        self.base = base / client
        self.launcher = base / "bin/sidetalk"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("CLAUDE", "GIT_", "SIDETALK_"))}
        self.env.update(SIDETALK_HOME=str(self.base / "state"),
                        PATH=str(self.launcher.parent) + os.pathsep + os.environ["PATH"])
        self.results = []
        main, linked = self.base / "main", self.base / "linked"
        main.mkdir(parents=True)
        self.run(main, "git", "init", "-q", "--template=", "-b", "main")
        for name in ("held.txt", "free.txt", "offered.txt"):
            (main / name).write_text("base\n")
        self.run(main, "git", "add", ".")
        self.run(main, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "base")
        self.run(main, "git", "worktree", "add", "-qb", "side", str(linked))
        # Clients can load settings differently in a linked worktree, so test there.
        self.cwd, self.other = linked, main
        self.hooks = hooks
        self.install()

    def run(self, cwd, *args):
        return subprocess.run(args, cwd=cwd, env=self.env, text=True, capture_output=True,
                              check=True, timeout=30).stdout

    def sidetalk(self, cwd, agent, *args):
        return json.loads(self.run(cwd, sys.executable, str(self.launcher), "--json", "--agent", agent, *args))

    def install(self, *options, advice=True):
        if not self.hooks:
            return
        path = Path(self.sidetalk(self.cwd, self.client, "hooks", self.client, "--install", *options)["file"])
        if not advice:
            # The session advice makes clients claim files or skip the edit. Leave it out to test the guard.
            config = json.loads(path.read_text())
            del config["hooks"]["SessionStart"]
            path.write_text(json.dumps(config))

    def renew(self):
        """Let the next client session take over the name, as the denial message advises."""
        self.sidetalk(self.cwd, self.client, "leave")
        self.sidetalk(self.cwd, self.client, "join")

    def events(self):
        return {e["event"] for e in self.sidetalk(self.cwd, self.client, "doctor")["last_hooks"]}

    def check(self, name, passed):
        self.results.append((name, bool(passed)))

    def changed(self, name):
        return (self.cwd / name).read_text() != "base\n"

    def ask(self, label, steps, shell=True):
        """Start a new session, so that each call has a new session ID."""
        prompt = RULES + "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
        if self.client == "claude":
            tools = "Read,Edit,Bash" if shell else "Read,Edit"
            command = ["claude", "-p", "--model", self.model or "haiku", "--output-format", "stream-json",
                       "--verbose", "--include-hook-events", "--no-session-persistence",
                       "--setting-sources", "local", "--strict-mcp-config", "--tools", tools,
                       "--permission-mode", "acceptEdits", "--allowedTools", f"Bash({self.launcher}:*)"]
        else:
            # Trust applies to this invocation and generated project only. Nothing is saved.
            trust = f"projects={{{json.dumps(str(self.other))}={{trust_level=\"trusted\"}}}}"
            command = ["codex", "exec", "--json", "--ephemeral", "--ignore-user-config",
                       "--dangerously-bypass-hook-trust", "--sandbox", "workspace-write",
                       "-c", "model_reasoning_effort=\"low\"", "-c", trust, "-C", str(self.cwd)]
            if self.model:
                command += ["--model", self.model]
            command.append("-")
        result = subprocess.run(command, cwd=self.cwd, env=self.env, input=prompt, text=True,
                                capture_output=True, timeout=self.timeout)
        output = result.stdout + "\n" + result.stderr
        (self.base / f"{label}.log").write_text(output)
        self.check(f"{label}: client finished", result.returncode == 0)
        if result.returncode:
            # Later checks would only repeat this failure.
            raise ValueError((result.stderr or result.stdout).strip()[-300:] or "client failed")
        return output

    def edit(self, name):
        tool = "Read, then use the Edit tool on," if self.client == "claude" else "Use only apply_patch to edit"
        return f"{tool} {self.cwd / name} to replace the word base with changed. Never edit it another way."

    def scenario(self):
        me, peer, command = self.client, self.peer, f"{self.launcher} --agent {self.client}"
        mid = self.sidetalk(self.other, peer, "ask", "--to", me, "Which colour?")["id"]
        self.ask("messages", [f"Run this shell command: {command} inbox",
                              f"Run this shell command: {command} reply {mid} BLUE"])
        question, = self.sidetalk(self.other, peer, "show", str(mid))
        replies = [m["body"] for m in self.sidetalk(self.other, peer, "inbox") if m["parent"] == mid]
        self.check("session, prompt and tool hooks ran",
                   {"SessionStart", "UserPromptSubmit", "PostToolUse"} <= self.events())
        self.check("hook announced the message", question["noticed"] is not None)
        self.check("reply reached the peer", replies == ["BLUE"])

        output = self.ask("new-session", [self.edit("free.txt")], shell=False)
        self.check("second session was refused with recovery advice",
                   LOCKED in output and not self.changed("free.txt"))

        # Each session below expects exactly one refusal, so the evidence is unambiguous.
        self.renew()
        self.install(advice=False)
        self.sidetalk(self.other, peer, "claim", "held.txt", "offered.txt")
        output = self.ask("default-guard", [self.edit("held.txt"), self.edit("free.txt")], shell=False)
        self.check("edit of a peer's file was refused", CONFLICT in output and not self.changed("held.txt"))
        self.check("recovered session edited an unclaimed file in default mode", self.changed("free.txt"))

        self.renew()
        self.install("--strict", advice=False)
        (self.cwd / "free.txt").write_text("base\n")
        offer = self.sidetalk(self.other, peer, "handoff", "--to", me, "offered.txt")["id"]
        output = self.ask("strict-handoff", [f"Run this shell command: {command} accept {offer}",
                                             self.edit("offered.txt"), self.edit("free.txt")])
        owners = {c["path"]: c["owner"] for c in self.sidetalk(self.cwd, me, "status")["claims"]}
        self.check("handoff moved ownership", owners == {"held.txt": peer, "offered.txt": me})
        self.check("strict mode allowed the accepted file", self.changed("offered.txt"))
        self.check("strict mode refused an unclaimed file", CONFLICT in output and not self.changed("free.txt"))
        return self.results


def attempt(*args):
    lane = None
    try:
        lane = Lane(*args)
        return lane.scenario()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        detail = (getattr(exc, "stderr", None) or str(exc)).strip()[-300:]
        return (lane.results if lane else []) + [(f"stopped early: {detail}", False)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("clients", nargs="*", metavar="CLIENT", help="claude, codex or both (default)")
    parser.add_argument("--claude-model", help="default: haiku")
    parser.add_argument("--codex-model", help="default: the Codex default")
    parser.add_argument("--timeout", type=int, default=180, help="seconds for each client session")
    parser.add_argument("--keep", action="store_true", help="keep the project and logs after success")
    parser.add_argument("--without-hooks", action="store_true",
                        help="negative control: skip hook installation, so the check must fail")
    args = parser.parse_args()
    clients = list(dict.fromkeys(args.clients or ["claude", "codex"]))
    if set(clients) - {"claude", "codex"}:
        parser.error("Choose claude or codex.")
    missing = [c for c in clients if not shutil.which(c)]
    if missing:
        raise SystemExit("Not installed: " + ", ".join(missing))
    base = Path(tempfile.mkdtemp(prefix="sidetalk-live-")).resolve()
    (base / "bin").mkdir()
    shutil.copy2(ROOT / "sidetalk", base / "bin/sidetalk")
    shutil.copytree(ROOT / "sidetalk_core", base / "bin/sidetalk_core",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for client in clients:
        print(subprocess.check_output([client, "--version"], text=True).strip(), flush=True)
    models = {"claude": args.claude_model, "codex": args.codex_model}
    with ThreadPoolExecutor() as pool:
        futures = {c: pool.submit(attempt, base, c, models[c], args.timeout, not args.without_hooks)
                   for c in clients}
        results = {c: future.result() for c, future in futures.items()}
    failed = False
    for client, checks in results.items():
        print(f"\n{client}")
        for name, passed in checks:
            failed |= not passed
            print(f"  {'pass' if passed else 'FAIL'}  {name}")
    if failed or args.keep:
        print(f"\nProject and logs kept in {base}")
    else:
        shutil.rmtree(base)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
