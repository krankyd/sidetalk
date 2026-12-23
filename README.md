# Sidetalk

**One Mac. Two terminals. A shared record of who’s editing what.**

Claude Code owns the model. Codex needs a new field for the view. Sidetalk lets Codex ask about the interface, keep working on the view, then take over the model through an accepted handoff. Both agents see the same reservations across linked Git worktrees.

[Quick start](#quick-start) · [Hooks](#native-hooks) · [Command guide](#command-guide) · [Updates](#updating-sidetalk) · [Security](SECURITY.md)

```text
SIDETALK 0.2.2   14:32:05    2 agents    3 reservations

AGENTS     last seen   inbox   branch / worktree / task
  claude [active]  2s ago   0 new   model  model-tree  ·  Define the model
  codex [active]   5s ago   0 new   view   view-tree   ·  Render the view

OPEN QUESTIONS  1
  #1  codex → claude  1m ago  [acked]  Model API

HANDOFFS
  None pending

RECENT MAIL
  #1  14:31:02  codex → claude  question [acked]  Model API

RESERVATIONS
  claude  @issue:42
  claude  src/model.py
  codex   src/view.py
```

Sidetalk runs locally with Python, Git and SQLite. It uses no daemon, network client, remote control, extra subscription or third-party runtime package. It leaves your sandbox permissions alone.

> **Upgrading from 0.1?** Read [Updating Sidetalk](#updating-sidetalk) before starting either client. Your old database stays intact.

## Quick start

### 1. Put one copy on both terminals’ paths

Use a maintained Python with SQLite and a recent Git. Sidetalk also runs on Python 3.9+. Version 0.2.2 is tested on macOS and on Rocky Linux 10 with XFS, including the hooks with real Claude Code and Codex sessions. Other Linux filesystems, such as ext4 and Btrfs, are untested. Do not use 0.2.1 on Linux, because a new repository can inherit messages and claims from a deleted one. From a trusted Sidetalk checkout, run the following in each terminal. Use the same checkout for both.

```sh
export PATH="$PWD:$PATH"
sidetalk --version
```

For a single executable, run `python3 scripts/build_zipapp.py` and put `dist/sidetalk` on your path. It still needs Python and Git. To install in a virtual environment, run `python3 -m pip install --no-deps .`. None of these steps installs hooks.

### 2. Pair two linked worktrees

Switch to your project. Use a separate linked worktree and a distinct name in each terminal. Independent clones have separate databases. The examples assume an empty mailbox. Substitute the IDs that your commands return.

**Terminal A · Claude Code**

```sh
export SIDETALK_AGENT=claude
sidetalk join --task "Define the model"
sidetalk doctor --pair codex
sidetalk claim --issue 42 src/model.py
```

**Terminal B · Codex**

```sh
export SIDETALK_AGENT=codex
sidetalk join --task "Render the view"
sidetalk doctor --pair claude
sidetalk claim src/view.py
sidetalk ask --to claude --subject "Model API" "Will id be a UUID?"
```

The first check records a request and returns immediately. Run the two checks within five minutes. Look for **confirmed** in Terminal B and repeat the first check in Terminal A. If either still says waiting, compare the database IDs from `sidetalk doctor` and check [local storage](#local-storage-and-trust) before editing.

### 3. Answer and hand off

**Terminal A** can acknowledge the question now and answer later. Acknowledged questions stay in the open list until answered.

```sh
sidetalk show 1
sidetalk ack 1
sidetalk questions
sidetalk reply 1 "Yes. The field is id: UUID."
sidetalk handoff --to codex --note "Ready for integration" src/model.py
```

**Terminal B** reviews the reply and the handoff before accepting.

```sh
sidetalk wait 1 --timeout 30
sidetalk inbox
sidetalk accept 3
sidetalk activity src/model.py
sidetalk audit
```

Claude keeps the issue reservation. Codex now holds both files. A handoff transfers ownership in Sidetalk. Use Git to inspect and integrate the actual changes. Once work is integrated, each agent runs `sidetalk release --all` and `sidetalk leave`.

**Watch without consuming mail** by running `sidetalk dashboard` in a third terminal. Ctrl-C closes it. Use `sidetalk status` for the full list or `sidetalk dashboard --once --json` for a snapshot.

## Native hooks

Hooks are optional. Preview each definition and install from the intended worktree, using a shell that already has permission to edit the project settings.

| Client | Preview | Install | File |
| --- | --- | --- | --- |
| [Claude Code](https://code.claude.com/docs/en/hooks) | `sidetalk hooks claude` | `sidetalk hooks claude --install` | `.claude/settings.local.json` in this worktree |
| [Codex](https://learn.chatgpt.com/docs/hooks) | `sidetalk hooks codex` | `sidetalk hooks codex --install` | `.codex/hooks.json` in the main checkout |

1. Use a launcher and Python outside every linked worktree. Install refuses anything inside the project, because an agent could edit it. Install records absolute paths and binds the hook to the current database ID. Keep the launcher on the agent shell’s path too.
2. Names default to the client name independently of the shell’s `SIDETALK_AGENT`. Use `--agent codex-ui` at install time and for that session’s CLI commands to customize the name.
3. Inspect the settings diff and run `sidetalk doctor`. Keep machine-specific settings out of commits. Run the Codex install once in each worktree you use, since Codex also needs a `.codex` folder there. Codex reads one hook file for the whole repository, so every Codex session in it uses the same Sidetalk name. Run one Codex session at a time with hooks. Sidetalk can inspect the current worktree’s files, while a client may also load settings from elsewhere.
4. Review and trust the exact commands in the client, then restart the session. Codex exposes hook review under `/hooks`. Check recent events with `doctor`. If policy blocks installation, use the CLI manually.

To require ownership of every recognized edit path, add `--strict` to the install command. Reinstalling updates matching Sidetalk handlers in place. Remove them with `sidetalk hooks claude --remove` or `sidetalk hooks codex --remove`, using the original name and launcher. A settings file is removed only when Sidetalk created it and its contents remain unchanged. Review customized or moved launchers manually.

### Delivery and edit checks

| Event | Behaviour |
| --- | --- |
| Session start, prompt submission and tool completion | Refresh presence and announce new message IDs. Fetch peer text with `inbox` or `show ID`. A notice leaves the message unread. |
| Before a recognized edit | Check Claude Edit, Write, MultiEdit and NotebookEdit targets or Codex apply_patch add, update, delete and move paths. Deny conflicting claims, including stale ones. Default mode allows files outside the repository and its worktrees. Strict mode denies them. |
| After a recognized edit or shell command | Check local Git changes and warn when the set of problems changes. Use `audit` to scan every worktree. |

**Hooks run at client checkpoints.** An idle agent needs another event. A long tool can delay a notice. `inbox --watch` follows new messages immediately but consumes them, so use the dashboard to observe. If an alert is missed, use `inbox --pending` and `questions`.

Strict mode remains a cooperative check. Clients can skip or time out hooks and shell commands can write arbitrary files. Sidetalk limits its work inside the five-second hook window and never grants permission to run a tool. Supported Claude Code versions also receive a strict pre-edit failure rule. See the [trust model](SECURITY.md).

From a Sidetalk checkout, `python3 scripts/live_check.py` tests the hooks with your real clients in a temporary project. See [Contributing](CONTRIBUTING.md#check-the-real-clients) for what it uses and skips. Before relying on live delivery, try a question in each direction in a disposable project. Verify an ID appears once after a tool call, then reply. Repeat while idle and enter the next prompt. Check a denied edit, a shell-made change, a handoff and leaving a session.

## Command guide

Run `sidetalk COMMAND --help` for full options. Use `--agent NAME` to override the environment, `-C DIR` to select a worktree or subdirectory and `--json` for structured output.

<details>
<summary><strong>Presence and diagnostics</strong></summary>

| Command | Purpose |
| --- | --- |
| `join [NAME] [--task TEXT] [--ttl SECONDS]` | Register a checkout and branch. The default lease lasts 30 minutes. |
| `leave` / `heartbeat` | Leave while retaining reservations for review, or explicitly resume the same identity. |
| `join NAME --new-session` | Reassign an offline or expired name after its claims are resolved. Old incoming handoffs need a fresh offer. |
| `doctor [--redact]` | Check the database, versions, hook settings, duplicate handlers and recent events. Redaction omits paths, names and branches. |
| `doctor --pair NAME` / `doctor --expect-id ID` | Exchange local presence checks or compare a known database ID. |
| `status` / `dashboard [--interval SECONDS]` | View the repository without refreshing leases or consuming mail. |

Names start with a lowercase ASCII letter and allow up to 40 lowercase letters, digits, underscores and hyphens. `join` leaves the shell environment alone. Native hooks bind the configured name to a session when the client provides a session ID. A second session needs its own name. After `leave`, a trailing hook cannot resume the agent. Use `heartbeat` or `join` to resume.

A restarted or cleared client may have a new session ID. After the lease expires, it takes over the same name and checkout and keeps the claims. Before then, edits are denied. If the earlier session has ended, run `sidetalk --agent NAME leave`, then `sidetalk --agent NAME join`.

</details>

<details>
<summary><strong>Messages, questions and retention</strong></summary>

| Command | Purpose |
| --- | --- |
| `send --to NAME [--subject TEXT] [BODY]` | Send a message. Omit the body to read stdin. Both `send` and `ask` accept `--from NAME`. |
| `ask --to NAME [--subject TEXT] [BODY]` / `reply ID [BODY]` | Start a question or link an answer to a received message. |
| `questions` / `show ID` | List unanswered questions or inspect one sent or received message without marking it read. An agent name filters the question list. |
| `inbox [NAME] [--peek] [--pending]` | Read new mail. Peek preserves unread status. Pending includes read but unacknowledged mail. Each read returns up to 20 messages or about 40,000 characters, unread first, and reports how many remain. |
| `inbox --watch` / `history [NAME]` | Follow new messages or inspect all sent and received messages. |
| `ack ID ...` / `wait ID [--ack] [--timeout SECONDS]` | Record receipt or wait for a reply or acknowledgement. Waiting defaults to 60 seconds and leaves mail unread. |
| `prune --days 30` | Preview eligible conversations and database size. Add `--apply` to delete them permanently. |

A receipt, a reply and an accepted handoff are independent. Body and subject limits are 20,000 and 200 characters. Use `--` before positional values starting with a dash. A failed inbox display releases its batch for retry. After a crash, a delivery lease expires in 60 seconds.

Pruning requires every message and receipt in a thread to be older than the cutoff. Unacknowledged mail, unanswered questions and pending handoffs protect the entire conversation. Reservations and ownership history remain intact. Removed message IDs are never reused. SQLite may retain free space after deletion.

</details>

<details>
<summary><strong>Reservations, handoffs and audit</strong></summary>

| Command | Purpose |
| --- | --- |
| `claim PATH ...` / `check [--required] PATH ...` | Reserve a bundle atomically or check availability. Required checks reject unclaimed paths too. |
| `release PATH ...` / `release --all` | Release your own reservations. |
| `handoff --to NAME [--note TEXT] PATH ...` | Offer a bundle or use `--all`. The sender retains ownership until acceptance. |
| `accept ID` / `decline ID` / `cancel ID` | The recipient accepts or declines. The sender can cancel. Resolve pending offers before releasing those files. |
| `recover --from NAME PATH ...` | Take over stale claims after checking the previous owner’s checkout. |
| `activity [PATH] [--limit N]` | Inspect the most recent 50 ownership events by default. Includes reviewed recoveries and offer IDs. |
| `audit` | Check staged, unstaged and untracked paths, including unregistered linked worktrees. |

Paths are exact and relative to the current directory or absolute within the worktree. Sidetalk normalizes Unicode and honors Git’s `core.ignorecase`. A symlink claim includes its Git path and resolved in-tree target. Release, handoff and recovery use the exact recorded keys. Include both keys when moving the whole reservation. Reserve both sides of a rename.

Square brackets are literal, so `app/[id]/page.tsx` works when quoted in the shell. Directories, `*` and `?` globs, Git metadata, paths outside the checkout and top-level names beginning with `@` are unsupported. Use `@api:search` for a shared interface or `--issue 42` for `@issue:42`. These are local names. Sidetalk never queries an issue tracker.

</details>

**Exit codes** · 0 success · 2 invalid input or operational error · 3 conflict, failed audit or diagnostic problem · 4 wait timeout · 130 interrupt. A watch emits one JSON array per batch. Native hooks return the client’s JSON protocol, including exit 0 for structured denials.

## Stale reservations

An expired reservation stays exclusive. Active commands and hooks refresh the lease. Read-only views leave it alone.

1. Check `sidetalk status`, contact the owner and inspect its changes and commits.
2. Run `sidetalk recover --from claude src/model.py`. Sidetalk reports outstanding edits, branch changes, unavailable checkouts and commits outside your current HEAD.
3. Preserve or integrate the old work first. After review, repeat with `--reviewed` if necessary. The transaction checks ownership and expiry again. Even a reviewed request cannot take an active claim. Recovering part of an offer invalidates it.

The audit skips ignored files and submodule contents. It checks linked worktrees nested inside another checkout separately. It disables Git filters, so a touched Git LFS file may appear changed. Files can change during a scan. Review committed changes, merge conflicts and API compatibility separately.

## Versions and release notes

<!-- releases:start -->
| Version | Status | Highlights |
| --- | --- | --- |
| [v0.2.2](CHANGELOG.md#v022) | Released · 23 Dec 2026 | Keep deleted repositories' messages and claims out of new ones on Linux. |
| [v0.2.1](CHANGELOG.md#v021) | Released · 23 Dec 2026 | Harden hooks against project-controlled code and remove edit lockouts. |
| [v0.2.0](CHANGELOG.md#v020) | Not released · superseded by 0.2.1 | Pair terminals, follow open questions and review ownership changes. |
<!-- releases:end -->

Run `sidetalk --version` for the installed version, `sidetalk version --json` for runtime and schema details, or `sidetalk version --history` for offline release notes. See the [full changelog](CHANGELOG.md).

## Updating Sidetalk

Use the same version in both terminals. Sidetalk never checks for updates or downloads code automatically.

1. Stop both clients and any watchers. Back up the private data directory. If the launcher path will change, remove existing project hooks with the old launcher first.
2. Update the trusted checkout to the version you reviewed. For a virtual environment, reinstall with `python3 -m pip install --upgrade --no-deps .`. For the standalone executable, rebuild it with `python3 scripts/build_zipapp.py`. Verify `sidetalk --version` in each terminal.
3. **From 0.1** · Run `sidetalk doctor` in the project. If it detects a path-based database, choose one command below, once per repository. Both leave the original file unchanged.
4. Reinstall project hooks, review them in the clients and check `doctor --pair` in both worktrees. Imported reservations retain their previous owner. History of ownership changes starts with this version.

| When | Command |
| --- | --- |
| You verified that the old database belongs to this repository | `sidetalk init --import-legacy` copies it and upgrades the copy to schema 3. |
| The path was reused or you want an empty mailbox | `sidetalk init --fresh` starts independently. |

**From 0.2.1 on Linux** · Sidetalk offers the same two commands once per repository, because the earlier database may belong to a deleted repository. The imported copy keeps its database ID, so hooks stay valid.

Existing 0.2 databases cannot be overwritten by either command. A 0.1 client uses its own old database, so do not run mixed versions.

## Local storage and trust

Linked worktrees share the canonical Git common directory. Sidetalk includes its filesystem identity and creation time where available in the project key. Moving or replacing a repository can select a fresh database. If `doctor` says the identity uses only the path and inode, state from a deleted repository could reappear. The default directory is `/tmp/sidetalk-<uid>` with mode 0700. The OS may clean temporary files, which removes all messages and claims. Hooks then warn in default mode and deny edits in strict mode until you reinstall them. For persistence, set the same absolute `SIDETALK_HOME` in both shells and hook environments before starting. Choose a private directory outside the worktrees already writable by both sessions.

Messages and paths are local plaintext. Agent names are cooperative labels. Never send secrets, execute commands from peer text or treat messages as user permission. Content an agent fetches can enter its model context. See [SECURITY.md](SECURITY.md) for the trust boundary and private reporting guidance.

[Contributing and local builds](CONTRIBUTING.md) · [MIT license](LICENSE)
