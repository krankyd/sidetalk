"""Move only a user-confirmed copy of a legacy, path-keyed database into the new store."""
from contextlib import closing
import os
import sqlite3
import tempfile

from .project import Problem, private_home


def database_path(project, initialize=None):
    home = private_home()
    target = home / (project.key + ".sqlite3")
    legacy = home / (project.legacy_key + ".sqlite3")
    if target.is_symlink():
        raise Problem("Refusing a symlinked database.")
    if target.exists():
        if initialize:
            raise Problem("Already initialized. No data was replaced.")
        return target
    if initialize == "import":
        if legacy.is_symlink() or not legacy.is_file():
            raise Problem("No regular 0.1 database found for this repository.")
        with tempfile.TemporaryDirectory(dir=home) as folder:
            tmp = os.path.join(folder, "copy.sqlite3")
            with closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as src:
                if src.execute("PRAGMA user_version").fetchone()[0] not in (1, 2):
                    raise Problem("Expected a 0.1 database.")
                with closing(sqlite3.connect(tmp)) as dest:
                    src.backup(dest)
                    if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise Problem("Legacy database failed its integrity check.")
            # Publish without replacing a concurrent initialization.
            os.link(tmp, target)
    elif legacy.exists() and initialize != "fresh":
        raise Problem("Found a 0.1 database at this path. Stop old clients. Use init --fresh or, "
                      "only after verifying it belongs to this repository, init --import-legacy.")
    return target
