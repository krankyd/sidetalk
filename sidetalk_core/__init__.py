"""Local coordination for Git worktrees."""
__version__ = "0.2.2"
SCHEMA_VERSION = 3

# Newest first. The package, CLI and generated release notes share this data.
RELEASES = (
    {
        "version": __version__,
        "status": "Released · 23 Dec 2026",
        "summary": "Keep deleted repositories' messages and claims out of new ones on Linux.",
        "notes": (
            "Security: on Linux, a new repository at a deleted one's path could inherit its messages and "
            "claims. Use the folder's creation time to tell them apart, as on macOS.",
            "Doctor reports when the system or filesystem cannot supply a creation time.",
            "Tested on macOS and on Rocky Linux 10 with XFS. Codex hooks, ext4 and Btrfs are untested on Linux.",
            "Support older Codex versions in scripts/live_check.py and stop a client's checks if it fails to run.",
        ),
        "upgrade": "macOS databases are unaffected. On Linux, Sidetalk asks once per repository: use init "
                   "--import-legacy to keep your messages and claims after verifying that they belong to it, "
                   "or init --fresh to start empty.",
    },
    {
        "version": "0.2.1",
        "status": "Released · 23 Dec 2026",
        "summary": "Harden hooks against project-controlled code and remove edit lockouts.",
        "notes": (
            "Security: scans no longer run Git clean or process filters configured by a repository.",
            "Security: refuse to install hooks when Sidetalk or its Python is inside a linked worktree. "
            "Doctor flags existing ones.",
            "A new client session can take over its own name after the lease expires, keeping its claims. "
            "Before expiry, the denial explains how to leave and join.",
            "Lost or replaced state now warns in default mode instead of blocking every edit. "
            "Strict mode still denies.",
            "Fix Codex hooks in linked worktrees. Codex reads the main checkout's hook file and needs a .codex "
            "folder in each worktree, so earlier installs there had no effect.",
            "Add scripts/live_check.py to test the hooks with real Claude Code and Codex sessions.",
            "Accept literal square brackets in paths, such as app/[id]/page.tsx.",
            "Default hooks allow edits outside the repository and its linked worktrees.",
            "Audit skips linked worktrees nested inside another checkout.",
            "Inbox reads are limited to 20 messages or about 40,000 characters, with unread mail first.",
            "Label peer text as untrusted, warn about unknown recipients and mark hook previews as unbound.",
            "Tested on macOS with Python 3.9 and 3.14. Linux is untested.",
            "Doctor reports temporary storage. SECURITY.md adds operating guidelines and known limits.",
        ),
        "upgrade": "Reinstall hooks from a launcher and Python outside every worktree. Delete any Sidetalk "
                   ".codex/hooks.json left in a linked worktree. The database schema "
                   "is unchanged. With filters disabled, a touched Git LFS file may appear changed in audit.",
    },
    {
        "version": "0.2.0",
        "status": "Not released · superseded by 0.2.1",
        "summary": "Pair terminals, follow open questions and review ownership changes.",
        "notes": (
            "Check hook configuration, runtime versions and shared state with doctor.",
            "Track unanswered questions on the dashboard and inspect individual messages with show.",
            "Review claims, handoffs and stale recovery with activity. Preview retention with prune.",
            "Separate repositories at reused paths and check both symlinks and their targets.",
            "Keep departed agents offline, bind native sessions and reject mismatched hook databases.",
            "Bound Git work inside hooks and retry inbox delivery after output failures.",
        ),
        "upgrade": "Stop 0.1 clients, choose fresh state or import a verified legacy database, "
                   "then reinstall and review project hooks. Schema 3 requires Sidetalk 0.2.",
    },
    {
        "version": "0.1.0",
        "status": "Initial build · 23 Dec 2026",
        "summary": "Local SQLite messaging and reservations across Git worktrees.",
        "notes": (
            "Introduced messages, questions, replies, acknowledgements and a live terminal dashboard.",
            "Added atomic reservations, handoffs, stale recovery, worktree audits and project hooks.",
        ),
        "upgrade": "The original store used the Git common directory path as its only project identifier.",
    },
)
