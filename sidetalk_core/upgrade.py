"""Move only a user-confirmed copy of an earlier, weakly keyed database into the new store."""
from contextlib import closing
import os
import sqlite3
import tempfile

from .project import Problem, private_home


def database_path(project, initialize=None):
    home = private_home()
    target = home / (project.key + ".sqlite3")
    legacy = home / (project.legacy_key + ".sqlite3")
    versions = (1, 2)
    inode = home / (project.inode_key + ".sqlite3")
    if inode != target and (inode.exists() or inode.is_symlink()):
        legacy, versions = inode, (3,)
    if target.is_symlink():
        raise Problem("Refusing a symlinked database.")
    if target.exists():
        if initialize:
            raise Problem("Already initialized. No data was replaced.")
        return target
    if initialize == "import":
        if legacy.is_symlink() or not legacy.is_file():
            raise Problem("No regular earlier database found for this repository.")
        with tempfile.TemporaryDirectory(dir=home) as folder:
            tmp = os.path.join(folder, "copy.sqlite3")
            with closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as src:
                if src.execute("PRAGMA user_version").fetchone()[0] not in versions:
                    raise Problem("Unexpected version in the earlier database.")
                with closing(sqlite3.connect(tmp)) as dest:
                    src.backup(dest)
                    if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise Problem("Legacy database failed its integrity check.")
            # Publish without replacing a concurrent initialization.
            os.link(tmp, target)
    elif legacy.exists() and initialize != "fresh":
        raise Problem("Found an earlier database at this path. It may belong to a deleted repository. Stop old clients. Use init --fresh or, "
                      "only after verifying it belongs to this repository, init --import-legacy.")
    return target
