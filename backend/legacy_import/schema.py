"""Supported prototype DDL, frozen from server.py at ad3aa20."""

from contextlib import closing
from dataclasses import dataclass
from functools import cache
import re
import sqlite3


SCHEMA = '''
CREATE TABLE IF NOT EXISTS categories (
 code TEXT PRIMARY KEY, parent TEXT, level INTEGER NOT NULL, name TEXT NOT NULL,
 alternatives TEXT, status TEXT, source_lines TEXT
);
CREATE INDEX IF NOT EXISTS category_parent ON categories(parent, code);
CREATE TABLE IF NOT EXISTS project_groups (
 id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES project_groups(id), name TEXT NOT NULL COLLATE NOCASE
);
CREATE UNIQUE INDEX IF NOT EXISTS project_group_name ON project_groups(ifnull(parent_id,0),name);
CREATE TABLE IF NOT EXISTS projects (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, description TEXT NOT NULL,
 created_at TEXT NOT NULL, group_id INTEGER REFERENCES project_groups(id)
);
CREATE TABLE IF NOT EXISTS folders (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 parent_id INTEGER REFERENCES folders(id), name TEXT NOT NULL COLLATE NOCASE
);
CREATE UNIQUE INDEX IF NOT EXISTS folder_name ON folders(project_id, ifnull(parent_id, 0), name);
CREATE TABLE IF NOT EXISTS items (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 folder_id INTEGER REFERENCES folders(id), name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('detail','assembly','complex','kit')),
 category TEXT NOT NULL REFERENCES categories(code), serial INTEGER NOT NULL CHECK(serial > 0),
 execution TEXT NOT NULL DEFAULT '', material TEXT NOT NULL DEFAULT '', mark TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, UNIQUE(category, serial)
);
CREATE TABLE IF NOT EXISTS versions (
 id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id),
 doc_kind TEXT NOT NULL, extension TEXT NOT NULL, version INTEGER NOT NULL,
 original_name TEXT NOT NULL, filename TEXT NOT NULL, document_date TEXT NOT NULL,
 changes TEXT NOT NULL, author TEXT NOT NULL, uploaded_at TEXT NOT NULL,
 size INTEGER NOT NULL, content BLOB NOT NULL,
 UNIQUE(item_id, doc_kind, extension, version)
);
CREATE INDEX IF NOT EXISTS versions_item ON versions(item_id, doc_kind, extension, version);
CREATE TABLE IF NOT EXISTS version_sequences (
 item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
 doc_kind TEXT NOT NULL, extension TEXT NOT NULL, last_version INTEGER NOT NULL,
 PRIMARY KEY(item_id, doc_kind, extension)
);
CREATE TABLE IF NOT EXISTS retired_codes (
 category TEXT NOT NULL, serial INTEGER NOT NULL, name TEXT NOT NULL,
 designation TEXT NOT NULL, retired_at TEXT NOT NULL, PRIMARY KEY(category, serial)
);
CREATE TABLE IF NOT EXISTS document_groups (
 item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
 doc_kind TEXT NOT NULL, extension TEXT NOT NULL, custom_base TEXT NOT NULL DEFAULT '',
 current_mode TEXT NOT NULL DEFAULT 'auto' CHECK(current_mode IN ('auto','manual','none')),
 current_id INTEGER, PRIMARY KEY(item_id,doc_kind,extension)
);
CREATE TABLE IF NOT EXISTS attachments (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), folder_id INTEGER REFERENCES folders(id),
 filename TEXT NOT NULL, extension TEXT NOT NULL, original_name TEXT NOT NULL, author TEXT NOT NULL,
 description TEXT NOT NULL, uploaded_at TEXT NOT NULL, size INTEGER NOT NULL, content BLOB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS attachment_root_name ON attachments(project_id,filename COLLATE NOCASE) WHERE folder_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS attachment_folder_name ON attachments(project_id,folder_id,filename COLLATE NOCASE) WHERE folder_id IS NOT NULL;
'''

TABLES = tuple(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SCHEMA))


class UnknownSchema(ValueError):
    """The snapshot does not match an approved prototype schema."""


@dataclass(frozen=True)
class Profile:
    has_mark: bool = True
    has_group_id: bool = True

    def ddl(self):
        sql = SCHEMA
        if not self.has_mark:
            sql = sql.replace(" mark TEXT NOT NULL DEFAULT '',", "")
        if not self.has_group_id:
            sql = sql.replace(", group_id INTEGER REFERENCES project_groups(id)", "")
        return sql


def _signature(db):
    # Ignore SQL layout, preserving quoted values, constraints and index predicates.
    objects = db.execute(
        "SELECT type, name, sql FROM sqlite_schema "
        "WHERE name NOT GLOB 'sqlite_*' ORDER BY type, name"
    )
    return tuple(
        (kind, name, tuple(re.findall(r"'(?:''|[^'])*'|\w+|[^\s]", sql)))
        for kind, name, sql in objects
    )


@cache
def _known_schemas():
    signatures = {}
    for group_id in (True, False):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(Profile(False, group_id).ddl())
            signatures[_signature(db)] = Profile(False, group_id)
            # ALTER in the prototype appends mark after created_at.
            db.execute("ALTER TABLE items ADD COLUMN mark TEXT NOT NULL DEFAULT ''")
            signatures[_signature(db)] = Profile(True, group_id)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(Profile(True, group_id).ddl())
            signatures[_signature(db)] = Profile(True, group_id)
    return signatures


def detect_profile(db):
    profile = _known_schemas().get(_signature(db))
    if profile is None:
        raise UnknownSchema("Неизвестная схема SQLite")
    return profile
