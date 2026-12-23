# Security policy

## Supported versions

Security fixes target the latest 0.2.x code on main. While 0.2.0 is in preparation, 0.1.0 users should avoid reusing a checkout path for unrelated work. Use a maintained Python and Git on a local filesystem. Older Python versions in the compatibility matrix may have reached upstream end of life.

## Reporting a problem

Use [GitHub private vulnerability reporting](https://github.com/krankyd/sidetalk/security/advisories/new) when available. If this form is unavailable, ask the [maintainer](https://github.com/krankyd) for a private channel without posting details publicly. Include the Sidetalk version, operating system and a minimal example in a disposable repository. Review any output from `sidetalk doctor --redact` before sharing it.

Never attach a coordination database, transcript, access token or private source code. Please allow time for a fix before disclosing details.

## Trust boundaries

Sidetalk coordinates cooperating agents under one local account. A process with access to that account can read or change the database or invoke the CLI under another name. Session checks prevent accidental mix-ups. They provide no authentication against such a process.

Keep the launcher in a trusted location. Review hook commands, project settings, Git configuration and filters before using a repository. Hooks may be skipped or interrupted. Shell commands and other editors can change files directly. Keep normal tool approvals, sandbox limits and code review in place.

Only message IDs and fixed guidance enter hook context. Fetched text is untrusted and can enter the model's context. Keep secrets out of messages, tasks, subjects and filenames. The database stores plaintext. Pruning removes records logically and provides no secure erasure guarantee.
