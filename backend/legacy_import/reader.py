"""Read a standalone, frozen SQLite backup without running the prototype."""

from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3

from .schema import TABLES, detect_profile


class Snapshot:
    def __init__(self, db):
        self.profile = detect_profile(db)
        self.connection = db

    def rows(self, table):
        """Stream named rows, including at most one original per result."""
        if table not in TABLES:
            raise ValueError(f"Unknown source table: {table}")
        extra = ""
        if table == "items" and not self.profile.has_mark:
            extra = ", '' AS mark"
        if table == "projects" and not self.profile.has_group_id:
            extra = ", NULL AS group_id"
        return self.connection.execute(f'SELECT *{extra} FROM "{table}"')


@contextmanager
def open_snapshot(path):
    source = Path(path).resolve(strict=True)
    if not source.is_file():
        raise ValueError("Ожидается файл снимка SQLite")
    for suffix in ("-wal", "-shm", "-journal"):
        if source.with_name(source.name + suffix).exists():
            raise ValueError("Требуется автономная копия SQLite без журналов")
    uri = source.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA query_only = ON")
        db.row_factory = sqlite3.Row
        yield Snapshot(db)
