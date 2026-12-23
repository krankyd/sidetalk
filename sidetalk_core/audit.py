"""Read-only comparisons with actual Git files. Git calls run outside SQLite transactions."""
from collections import defaultdict
from pathlib import Path
from subprocess import TimeoutExpired

from .project import Problem, Project, git, remaining


def peer(project, root):
    if root == project.root:
        return project
    other = Project(root)
    if other.root != root or other.common != project.common:
        raise Problem("No longer a worktree of this repository.")
    return other


def recovery_risks(project, claims):
    old = claims[0]
    risks = []
    try:
        other = peer(project, Path(old["root"]))
        current = other.branch()
        if any(current != claim["claimed_branch"] for claim in claims):
            risks.append("owner branch changed")
        if other.dirty():
            risks.append(f"outstanding edits in {other.root}")
        previous = git(other.root, "rev-parse", "--verify", "HEAD")
        if git(project.root, "rev-list", "-1", previous, "--not", "HEAD"):
            risks.append(f"unmerged commits on {old['branch']}")
    except (Problem, OSError, TimeoutExpired):
        risks.append(f"could not verify checkout and commits at {old['root']}")
    return risks


def audit(store, *, local_agent=None):
    """A shared checkout tells us where a change happened, not who made it."""
    project = store.project
    roots = [project.root] if local_agent else list(project.worktrees())
    dirty = defaultdict(set)
    errors = []
    for root in roots:
        try:
            checkout = peer(project, root)
            for value in checkout.dirty():
                remaining(10)
                try:
                    for key in checkout.paths([str(root / value)], resources=False):
                        dirty[key].add(str(root))
                except (Problem, OSError, RuntimeError) as exc:
                    errors.append(f"{root}: {exc}")
        except (Problem, OSError, TimeoutExpired) as exc:
            errors.append(f"{root}: {exc}")
    held = {c["path"]: c for c in store.claims()}
    changes = []
    for path, locations in sorted(dirty.items()):
        claim = held.get(path)
        flags = []
        if len(locations) > 1:
            flags.append("overlap")
        if not claim:
            flags.append("unclaimed")
        elif (locations != {claim["root"]} or
              (local_agent and claim["owner"] != local_agent)):
            flags.append("other owner")
        changes.append({"path": path, "roots": sorted(locations), "flags": flags,
                        "owner": claim["owner"] if claim else None})
    return {"changes": changes, "errors": errors,
            "ok": not errors and not any(c["flags"] for c in changes)}
