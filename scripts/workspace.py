"""Publish only complete databases, without replacing existing work."""
import sqlite3
import cleanup
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def create(folder, initializer, args):
    cleanup.mkdir(folder)
    destination = folder / 'audit.sqlite3'
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f'Workspace already exists: {destination}')
    with TemporaryDirectory(dir=folder) as stage:
        path = Path(stage) / 'audit.sqlite3'
        path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(path)) as db, db:
            result = initializer(db, args)
        destination.hardlink_to(path)
    cleanup.register(destination, 'database')
    return result
