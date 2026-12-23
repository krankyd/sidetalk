# Sidetalk release notes

Run `sidetalk version --history` for these notes offline. See the [upgrade guide](README.md#updating-sidetalk) before switching versions.

## v0.2.0

**In preparation**

Pair terminals, follow open questions and review ownership changes.

- Check hook configuration, runtime versions and shared state with doctor.
- Track unanswered questions on the dashboard and inspect individual messages with show.
- Review claims, handoffs and stale recovery with activity. Preview retention with prune.
- Separate repositories at reused paths and check both symlinks and their targets.
- Keep departed agents offline, bind native sessions and reject mismatched hook databases.
- Bound Git work inside hooks and retry inbox delivery after output failures.

Stop 0.1 clients, choose fresh state or import a verified legacy database, then reinstall and review project hooks. Schema 3 requires Sidetalk 0.2.

## v0.1.0

**Initial build · 23 Dec 2026**

Local SQLite messaging and reservations across Git worktrees.

- Introduced messages, questions, replies, acknowledgements and a live terminal dashboard.
- Added atomic reservations, handoffs, stale recovery, worktree audits and project hooks.

The original store used the Git common directory path as its only project identifier.
