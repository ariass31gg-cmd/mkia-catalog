"""Synthetic source shared by the snapshot tests."""

from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from ..schema import Profile


STAMP = "2026-01-02T12:00:00+03:00"
VERSION = b"synthetic drawing"
ATTACHMENT = b"synthetic note"


def populate(db, profile):
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(profile.ddl())
    for level in range(1, 6):
        code = "012345"[:level + 1]
        db.execute(
            "INSERT INTO categories VALUES (?, ?, ?, ?, NULL, '', ?)",
            (code, code[:-1] if level > 1 else "", level, f"Раздел {level}", "001"),
        )
    db.execute("INSERT INTO project_groups VALUES (1, NULL, 'Группа')")
    db.execute(
        "INSERT INTO projects (id, name, description, created_at) VALUES (1, 'Alpha', '', ?)",
        (STAMP,),
    )
    if profile.has_group_id:
        db.execute("UPDATE projects SET group_id = 1")
    db.execute("INSERT INTO folders VALUES (1, 1, NULL, 'Папка')")
    db.execute(
        "INSERT INTO items (id, project_id, folder_id, name, kind, category, serial, created_at) "
        "VALUES (1, 1, 1, 'Пример', 'detail', '012345', 1, ?)",
        (STAMP,),
    )
    if profile.has_mark:
        db.execute("UPDATE items SET mark = 'М01'")
    db.execute(
        "INSERT INTO retired_codes VALUES ('012345', 7, 'Архив', 'МКИА.012345.007', ?)",
        (STAMP,),
    )
    db.execute("INSERT INTO version_sequences VALUES (1, 'drawing', 'pdf', 1)")
    db.execute("INSERT INTO version_sequences VALUES (1, 'model', 'stl', 7)")
    db.execute("INSERT INTO document_groups VALUES (1, 'drawing', 'pdf', 'Sheet', 'manual', 42)")
    db.execute("INSERT INTO document_groups VALUES (1, 'model', 'stl', '', 'none', NULL)")
    db.execute(
        "INSERT INTO versions VALUES (42, 1, 'drawing', 'pdf', 1, 'draft.pdf', "
        "'Sheet_v01.pdf', '2026-01-02', '', '', ?, ?, ?)",
        (STAMP, len(VERSION), VERSION),
    )
    db.execute(
        "INSERT INTO attachments VALUES (42, 1, NULL, 'note.txt', 'txt', 'note.txt', "
        "'', '', ?, ?, ?)",
        (STAMP, len(ATTACHMENT), ATTACHMENT),
    )


@contextmanager
def synthetic_snapshot(profile=Profile()):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "Снимок #1%.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            populate(db, profile)
        yield path
