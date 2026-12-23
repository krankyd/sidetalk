# Contributing to Sidetalk

Use Python 3.9 or newer and a recent Git. Run the standard-library test suite from this checkout.

```sh
python3 -m unittest discover -v
```

Tests create temporary Git repositories, linked worktrees and private SQLite files. They use isolated Git identities and exercise competing writers and readers, native command-hook payloads, stale recovery, checkout overlap and handoffs. They never start Claude Code or Codex. For a manual client check, follow the smoke test in the [README](README.md#delivery-and-edit-checks) in a disposable project.

## Design constraints

- Keep the runtime local and standard-library only. Work with the existing sandbox.
- Use the common Git directory for project identity and normalized repo-relative keys for claims. Keep Git subprocesses outside write transactions.
- Validate all members of an operation before changing ownership. Test rollback, races and a stale owner returning during recovery.
- Hook context must exclude peer-controlled text, filenames and tool output. Only send fixed guidance, configured names and numeric message IDs. Never send an allow decision.
- Keep generated project hooks opt-in. Preserve other handlers and configuration.
- Add a regression test for fixes. Include example CLI invocations and any schema or upgrade effects with a change.

## Build locally

```sh
python3 scripts/build_zipapp.py
dist/sidetalk --version
```

The executable archive contains the launcher, Python modules and MIT license. Run it from a separate Git project to check discovery. To build the wheel and source distribution with an installed build frontend, run `python3 -m build`. Packaging uses setuptools 77 or newer. Verify the wheel in a clean virtual environment before a release. Build outputs belong under `dist/` and stay out of Git.

The GitHub workflow runs on pull requests or manual dispatch. It tests Linux and macOS and performs no release or package upload.
