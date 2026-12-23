"""Local coordination for Git worktrees."""
__version__ = "0.2.0"
SCHEMA_VERSION = 3

# Newest first. The package, CLI and generated release notes share this data.
RELEASES = (
    {
        "version": __version__,
        "status": "In preparation",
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
