# Contributing to Sidetalk

Use Python 3.9 or newer and a recent Git. Run the standard-library test suite from this checkout.

```sh
python3 -m unittest discover -v
```

Tests create temporary Git repositories, linked worktrees and private SQLite files. They use isolated Git identities and exercise competing writers and readers, native command-hook payloads, stale recovery, checkout overlap and handoffs. They never start Claude Code or Codex. For a check with the real clients, see below.

## Check the real clients

```sh
python3 scripts/live_check.py
```

This starts your logged-in Claude Code and Codex in a temporary project, with each client in a linked worktree. It checks message notices, replies, a refused edit, a new session, a handoff and strict mode. The guard steps leave out Sidetalk's session-start advice, because clients follow it and never attempt the edit that must be refused. The check counts towards your usage limits and takes a minute or two. Name one client to test it alone. A failure keeps the project and logs for review. `--without-hooks` is a negative control and must fail.

Codex runs with its hook trust review bypassed and the temporary project trusted for that run only, so any other enabled Codex hooks on your account also run without review. The check does not cover the interactive trust prompts, `/clear` or an idle terminal. Check those by hand with the steps in the [README](README.md#delivery-and-edit-checks).

## Design constraints

- Keep the runtime local and standard-library only. Work with the existing sandbox.
- Use the common Git directory for project identity and normalized repo-relative keys for claims. Keep Git subprocesses outside write transactions.
- Validate all members of an operation before changing ownership. Test rollback, races and a stale owner returning during recovery.
- Hook context must exclude peer-controlled text, filenames and tool output. Only send fixed guidance, configured names and numeric message IDs. Never send an allow decision.
- Never run repository-configured programs during a scan. Hooks may execute outside the client sandbox.
- Keep generated project hooks opt-in. Preserve other handlers and configuration.
- Add a regression test for fixes. Include example CLI invocations and any schema or upgrade effects with a change.

## Build locally

```sh
python3 scripts/build_zipapp.py
dist/sidetalk --version
```

The executable archive contains the launcher, Python modules and MIT license. Run it from a separate Git project to check discovery. For a full build, install setuptools 77 or newer in your local build environment. Runtime installation has no third-party dependencies.

## Preparing a version

Use semantic versioning. Increment the patch number for compatible fixes, the minor number for new features, and the major number for breaking changes after 1.0. During 0.x development, describe any incompatibilities and required migration in the release notes.

1. Update `__version__` in `sidetalk_core/__init__.py` and prepend the new entry to `RELEASES`. Set the previous entry’s version to its literal value. Keep `In preparation` until the release date is agreed.
2. Run `python3 scripts/check_release.py --write` to refresh the README and changelog. Review the result and the upgrade instructions. The CLI, dashboard and package metadata use the same version.
3. Run the commands below from a clean, reviewed checkout. Set the intended tag to match the version. The check only compares strings and never creates a Git tag.

```sh
python3 scripts/check_release.py --tag v0.2.2
python3 -m unittest discover -v
python3 scripts/build_release.py
(cd dist && shasum -a 256 -c sidetalk-0.2.2-SHA256SUMS)
```

The build produces a versioned executable Python archive, source distribution, wheel and checksums. It compares package contents with the sources, license and version. Check the wheel in a clean virtual environment and the standalone executable in another worktree. Rehearse upgrades with a copy of the previous version’s data. Review the package manifest, run `scripts/live_check.py` and repeat the tests on macOS before publishing. Repeat them on Linux when a change affects files, identity or hooks, and keep the README's list of tested systems current.

All checks run locally. This project does not use GitHub Actions, so run the commands above before merging a pull request. Test with the oldest supported Python, 3.9, as well as a current version. The scripts never publish releases, upload packages, install global hooks or change repository visibility. Keep build outputs under `dist/` out of Git.
