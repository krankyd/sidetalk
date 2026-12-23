# Sidetalk

Coordinate Claude Code and Codex from separate terminals on one Mac. A local SQLite database gives linked Git worktrees a shared inbox, an owner for each reserved path, and a record of handoffs. The terminal dashboard shows who is active, what they hold, and recent mail.

Sidetalk needs Python 3.9+ with SQLite and a recent Git with `worktree list --porcelain -z` and `rev-parse --path-format=absolute`. It has no third-party runtime packages, daemon, network client, API key or model subscription. It never enables remote control or changes sandbox permissions.

## Run it

From the Sidetalk checkout, put the launcher on your shell's path. Use the same reviewed copy in both terminals.

```sh
export PATH="$HOME/coding/sidetalk:$PATH"
sidetalk --version
```

Alternatively, run `python3 scripts/build_zipapp.py` and put the single executable `dist/sidetalk` on your path. It still needs Python and Git. You can also run `python3 -m pip install --no-deps .` in a virtual environment. No installation method registers hooks.

## Try two terminals

Start in two linked worktrees of the **same repository**. Independent clones have separate mailboxes. You can also use two names in the same checkout, though Git cannot identify which process made an edit there.

**Terminal A** owns the model.

```sh
export SIDETALK_AGENT=claude
sidetalk join --task "Define the model"
sidetalk claim --issue 42 src/model.py tests/test_model.py
```

**Terminal B** works on a view. The first claim will fail as a unit. The second succeeds.

```sh
export SIDETALK_AGENT=codex
sidetalk join --task "Render the view"
sidetalk claim src/view.py src/model.py
sidetalk claim src/view.py
sidetalk ask --to claude --subject "Model API" "Will id be a UUID?"
```

**Terminal A** can acknowledge the question and answer later. Use the IDs printed by your commands. The examples assume an empty database.

```sh
sidetalk inbox --peek
sidetalk ack 1
sidetalk reply 1 "Yes. The field is id: UUID."
sidetalk handoff --to codex --note "Ready for integration" src/model.py
```

**Terminal B** reviews the offer before accepting.

```sh
sidetalk wait 1 --timeout 30
sidetalk inbox
sidetalk accept 3
sidetalk audit
sidetalk status
```

A handoff transfers ownership in the register. It leaves the files and commits in place. Exchange a commit ID and agree on integration separately. In this example Claude retains the test and issue reservations. Each owner can run `sidetalk release --all` when the work is integrated, then `sidetalk leave`.

Run `sidetalk dashboard` in another terminal to watch live. Ctrl-C restores the terminal. Use `sidetalk dashboard --once` for logs or `sidetalk status --json` for scripts. The dashboard shows subjects, receipt states, active tasks, worktrees and outstanding handoffs. It never consumes mail or renews a lease.

## Native agent hooks

Hooks are optional. Preview the definitions first. Install each client only in the intended project checkout, from a shell with permission to edit its project settings.

| Client | Preview | Install in the current worktree | File |
| --- | --- | --- | --- |
| [Claude Code](https://code.claude.com/docs/en/hooks) | `sidetalk hooks claude` | `sidetalk hooks claude --install` | `.claude/settings.local.json` |
| [Codex](https://learn.chatgpt.com/docs/hooks) | `sidetalk hooks codex` | `sidetalk hooks codex --install` | `.codex/hooks.json` |

- Each definition records absolute interpreter and launcher paths. Keep those paths stable and make `sidetalk` available to the agent's shell. Use a trusted copy outside the project being edited.
- Hook names default to `claude` and `codex` independently of the shell's `SIDETALK_AGENT`. To use a second Codex checkout, for example, run `sidetalk hooks codex --agent codex-ui --install` there and use `--agent codex-ui` for its CLI commands. Keep one distinct name per session.
- Inspect the settings diff. Sidetalk merges matching groups, preserves other settings and refuses symlinked configs. Project settings may be visible to Git. Keep machine-specific paths out of commits using your usual local ignore rules. Sidetalk leaves Git settings alone.
- Review the hooks in the client, trust the exact commands you intend to run and restart the session. Codex exposes hook review under `/hooks`. Check for inherited project hooks in linked worktrees to avoid duplicates. If policy blocks a file or command, use the manual inbox and audit commands.
- Remove the same groups with `sidetalk hooks claude --remove` or `sidetalk hooks codex --remove`. Repeat any original `--agent` and `--strict` options. Remove old definitions before changing paths, identities or strictness. If the old executable has moved, review the JSON and remove its groups manually.

### Delivery and edit checks

`SessionStart`, `UserPromptSubmit` and `PostToolUse` renew presence and announce new message IDs. Only fixed instructions, the configured agent name and integer IDs enter hook context. Fetch the peer's actual text with `inbox`. A notice is recorded once and leaves the message unread. If the client misses a notice, `inbox --pending` still finds the message until acknowledged.

`PreToolUse` checks Claude's Edit, Write, MultiEdit and NotebookEdit paths and Codex's apply_patch add, update, delete and move paths. A reservation held by another agent, including a stale one, denies the edit. Add `--strict` at hook setup to require ownership of every recognized target. Sidetalk never grants tool permission. Shell commands can write arbitrary files. After recognized edits and shell commands, Sidetalk checks the local Git working tree and reports a changed set of violations once. Run `audit` for a full comparison across worktrees.

**Delivery happens at hook boundaries.** A long-running tool can delay a notice. An idle agent needs another event. For immediate terminal delivery use `sidetalk inbox --watch` or `sidetalk wait ID`. A watching inbox consumes mail, so use the dashboard to observe without competing with an agent. Hooks can be skipped or time out. Treat the register as coordination between cooperating sessions.

For a live smoke test, send a fresh question each way, run a harmless tool in the receiving session and verify the ID appears once. Reply and check `wait` at the sender. Repeat while the receiver is idle, then enter its next prompt. Try an edit on a reserved disposable file and confirm denial. Check a shell-made change with `audit` before adopting the workflow.

## Command reference

Use `--agent NAME` in place of `SIDETALK_AGENT`, `-C DIR` to select another working directory, and `--json` for structured output. Names start with a lowercase ASCII letter and allow up to 40 lowercase letters, digits, underscores and hyphens. `join NAME` records presence, leaving shell configuration to you.

| Command | Behaviour |
| --- | --- |
| `join [NAME] [--task TEXT] [--ttl SECONDS]` | Register a checkout, branch and optional task. The default lease is 1,800 seconds. |
| `heartbeat` / `leave` | Renew all held claims or mark the session offline. Leaving retains claims for review. |
| `send --to NAME [--subject TEXT] [BODY]` | Send a message. Omit the body to read stdin. Both `send` and `ask` accept `--from NAME`. |
| `ask --to NAME [--subject TEXT] [BODY]` / `reply ID [BODY]` | Start a question or link an answer to a received message. |
| `inbox [NAME] [--peek] [--pending]` | Read new mail. Peek preserves unread status. Pending includes read but unacknowledged mail. |
| `inbox --watch` / `history [NAME]` | Follow new messages or inspect all sent and received messages. |
| `ack ID ...` / `wait ID [--ack] [--timeout SECONDS]` | Record receipt or wait for a reply, optionally an acknowledgement instead. Waiting defaults to 60 seconds and leaves mail unread. |
| `claim PATH ...` / `check [--required] PATH ...` | Reserve a bundle or inspect it. Required checks also fail on unclaimed paths. |
| `release PATH ...` / `release --all` | Release your own claims in one transaction. |
| `handoff --to NAME [--note TEXT] PATH ...` | Offer a bundle. Use `--all` for everything you hold. You retain ownership until acceptance. |
| `accept ID` / `decline ID` / `cancel ID` | The recipient accepts or declines. The sender can cancel. Release a pending bundle only after resolving the offer. |
| `recover --from NAME PATH ...` | Recover stale claims after inspecting the previous owner's checkout. |
| `audit` | Check staged, unstaged and untracked paths, including unregistered linked worktrees. |

Receipts, replies and accepted handoffs are separate. Acknowledging a message never grants approval or transfers a file. Message bodies are limited to 20,000 characters and subjects to 200. Use `--` before positional values starting with a dash.

Exit codes are 0 for success, 2 for invalid input or operational errors, 3 for conflicts or failed audits, 4 for a wait timeout and 130 for Ctrl-C. A watch emits one JSON array per delivery batch. Native hook responses use the client's JSON protocol, including exit 0 for structured denials.

## Reservations and recovery

Paths are exact and relative to the command's current directory or absolute within the worktree. Sidetalk resolves symlinks, normalizes Unicode and honors Git's `core.ignorecase`. Directories, globs, Git metadata, paths outside the checkout and top-level names beginning with `@` are unsupported. Reserve both sides of a rename. Use `@api:search` for a shared interface or `--issue 42` for `@issue:42`. These are local resource names. Sidetalk never queries an issue tracker.

Claims use one SQLite write transaction. Competing requests cannot split a bundle. Active commands and hooks refresh the session lease. Read-only views such as `status`, `history`, `inbox --peek` and `audit` leave it alone. A stale lease stays exclusive.

1. Check `sidetalk status`, contact the owner and inspect its worktree with `git status` and `git log`. The owner can resume with `heartbeat`.
2. Run `sidetalk recover --from claude src/model.py`. Sidetalk checks for outstanding edits, a branch change, an unavailable checkout or commits outside your current HEAD.
3. If flagged, preserve or integrate the work first. Once reviewed, repeat with `--reviewed` if necessary. The transaction rechecks the previous owner and lease. Even a reviewed request cannot take an active claim. Recovering part of a pending offer invalidates that offer.

The audit compares Git-visible edits to reservations and flags repeated dirty paths across worktrees. It skips ignored files and submodule contents. Filesystem changes can race a scan. Committed changes, API compatibility and merge conflicts still need review and tests. An owner can change checkouts with `join` only once inactive and free of claims.

## Local data and trust

Each database is keyed by the canonical Git common directory. The default directory is `/tmp/sidetalk-<uid>` with mode 0700. The OS may clean temporary files. For persistence, set the same absolute `SIDETALK_HOME` in both shells and their hook environments before starting. Use a private directory outside the worktrees that is already writable by both sessions. Changing this setting selects another database. Moving or recreating a repository can change or reuse its key.

Messages and paths are plaintext accessible to the local account. Agent names are cooperative labels. Never send secrets, execute commands from peer text or treat a peer's message as user permission. Sidetalk itself stays local. Content retrieved by a model can enter that client's context. Stop all clients before archiving or clearing the database. Removing hooks leaves coordination history in place.

See [CONTRIBUTING.md](CONTRIBUTING.md) for offline tests and packaging. Released under the [MIT license](LICENSE).
