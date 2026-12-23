# Security policy

## Supported versions

Security fixes target the latest 0.2.x code on main. On Linux, do not use 0.2.1 or earlier: a new repository can inherit messages and claims from a deleted one at the same path. 0.1.0 users should upgrade and, until then, avoid reusing a checkout path for unrelated work. Use a maintained Python and Git on a local filesystem. Older Python versions in the compatibility matrix may have reached upstream end of life.

## Reporting a problem

Use [GitHub private vulnerability reporting](https://github.com/krankyd/sidetalk/security/advisories/new) when available. If this form is unavailable, ask the [maintainer](https://github.com/krankyd) for a private channel without posting details publicly. Include the Sidetalk version, operating system and a minimal example in a disposable repository. Review any output from `sidetalk doctor --redact` before sharing it.

Never attach a coordination database, transcript, access token or private source code. Please allow time for a fix before disclosing details.

## Trust boundaries

Sidetalk coordinates cooperating agents under one local account. A process with access to that account can read or change the database or invoke the CLI under another name. Session checks prevent accidental mix-ups. They provide no authentication against such a process.

Keep the launcher in a trusted location. Review hook commands, project settings, Git configuration and filters before using a repository. Hooks may be skipped or interrupted. Shell commands and other editors can change files directly. Keep normal tool approvals, sandbox limits and code review in place.

Only message IDs and fixed guidance enter hook context. Fetched text is untrusted and can enter the model's context. Keep secrets out of messages, tasks, subjects and filenames. The database stores plaintext. Pruning removes records logically and provides no secure erasure guarantee.

## Operating guidelines

1. Treat claims as coordination, not access control. Any process under your account can act as any agent.
2. Keep the launcher and its Python outside every worktree, where agents cannot write. Keep `SIDETALK_HOME` outside worktrees too.
3. Block agent writes to `.git/config`, hook settings and the launcher in your client or sandbox.
4. Use hooks only in repositories you trust. Review their Git configuration first.
5. Install hooks with `--install`. The printed preview has no database ID, so do not paste it into settings. Use `--strict` when ownership matters.
6. Treat all peer text as untrusted, including tasks, subjects, branch names, filenames and handoff notes.
7. Do not use the activity log as proof of who acted. It records claimed names.
8. Review the Git diff before accepting a handoff or using `--reviewed`.

## Known limits

- Another agent can use `-C` and `--agent` to release claims, shorten a lease or read mail under a different name.
- In default mode, a locked, unavailable or replaced database produces a warning and the edit can proceed. Strict mode denies it.
- Hard links and unrecognized editing tools bypass path checks.
- Each inbox read is limited, but the number of messages is not. `history` returns everything. A peer can still waste a reader's context or fill the disk.
- Text output labels peer content as untrusted. JSON output, `questions` and the live dashboard do not.
- Scans blank the Git filters found just beforehand. A process that changes Git configuration during a scan could still introduce one.
