import ast
from contextlib import closing
import hashlib
from itertools import product
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ..reader import open_snapshot
from ..schema import Profile, SCHEMA, TABLES, UnknownSchema
from .fixtures import ATTACHMENT, VERSION, synthetic_snapshot


GROUPS = {(1, "drawing", "pdf"), (1, "model", "stl")}
GROUP_KEY = ("item_id", "doc_kind", "extension")
EXPECTED = {
    "categories": (("code",), {(code,) for code in ("01", "012", "0123", "01234", "012345")}),
    "project_groups": (("id",), {(1,)}),
    "projects": (("id",), {(1,)}),
    "folders": (("id",), {(1,)}),
    "items": (("id",), {(1,)}),
    "retired_codes": (("category", "serial"), {("012345", 7)}),
    "document_groups": (GROUP_KEY, GROUPS),
    "version_sequences": (GROUP_KEY, GROUPS),
    "versions": (("id",), {(42,)}),
    "attachments": (("id",), {(42,)}),
}


def state(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        schema = db.execute("SELECT * FROM sqlite_schema ORDER BY name").fetchall()
        counts = {
            table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in EXPECTED if any(row[1] == table for row in schema)
        }
        return hashlib.sha256(path.read_bytes()).digest(), schema, counts, set(path.parent.iterdir())


class SnapshotTests(unittest.TestCase):
    def test_prototype_ddl(self):
        source = Path(__file__).resolve().parents[3] / "server.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        ddl = next(
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "SCHEMA"
        )
        self.assertEqual(SCHEMA, ddl)
        self.assertCountEqual(TABLES, EXPECTED)

    def test_profiles(self):
        for mark, group in product((True, False), repeat=2):
            profile = Profile(mark, group)
            with self.subTest(profile=profile), synthetic_snapshot(profile) as path:
                before = state(path)
                with open_snapshot(path) as snapshot:
                    self.assertEqual(snapshot.profile, profile)
                    data = {table: list(snapshot.rows(table)) for table in TABLES}
                    for table, (fields, expected) in EXPECTED.items():
                        keys = [tuple(row[f] for f in fields) for row in data[table]]
                        self.assertCountEqual(keys, expected, table)
                    item = data["items"][0]
                    self.assertEqual(item["category"], "012345")
                    self.assertEqual(item["mark"], "М01" if mark else "")
                    self.assertEqual(data["projects"][0]["group_id"], 1 if group else None)
                    counters = {r["doc_kind"]: r["last_version"] for r in data["version_sequences"]}
                    self.assertEqual(counters["model"], 7)
                    self.assertEqual(data["versions"][0]["doc_kind"], "drawing")
                    for table, content in (("versions", VERSION), ("attachments", ATTACHMENT)):
                        row = data[table][0]
                        self.assertEqual(row["size"], len(content))
                        self.assertEqual(row["content"], content)
                self.assertEqual(state(path), before)

    def test_upgraded_schema(self):
        with synthetic_snapshot(Profile(False, False)) as path:
            with closing(sqlite3.connect(path)) as db:
                db.execute("ALTER TABLE items ADD COLUMN mark TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE projects ADD COLUMN group_id INTEGER REFERENCES project_groups(id)")
            before = state(path)
            with open_snapshot(path) as snapshot:
                self.assertEqual(snapshot.profile, Profile())
                self.assertEqual(next(snapshot.rows("items"))["mark"], "")
            self.assertEqual(state(path), before)

    def test_read_only(self):
        with synthetic_snapshot() as path:
            before = state(path)
            with open_snapshot(path) as snapshot:
                with self.assertRaises(ValueError):
                    snapshot.rows("sqlite_schema")
                db = snapshot.rows("projects").connection
                db.execute("PRAGMA query_only = OFF")
                with self.assertRaises(sqlite3.OperationalError) as error:
                    db.execute("DELETE FROM attachments")
                self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY)
            self.assertEqual(state(path), before)

    def test_missing(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing.sqlite"
            with self.assertRaises(FileNotFoundError), open_snapshot(path):
                self.fail("Opened missing database")
            self.assertFalse(path.exists())

    def test_unknown_before_reading(self):
        for sql in (
            "ALTER TABLE items ADD COLUMN extra TEXT",
            "ALTER TABLE projects RENAME COLUMN group_id TO other",
            "DROP INDEX folder_name",
            "DROP TABLE document_groups",
            "CREATE TABLE unexpected (id INTEGER)",
        ):
            with self.subTest(sql=sql), synthetic_snapshot() as path:
                with closing(sqlite3.connect(path)) as db:
                    db.execute(sql)
                before = state(path)
                with self.assertRaises(UnknownSchema), open_snapshot(path):
                    self.fail("Accepted unknown schema")
                self.assertEqual(state(path), before)

    def test_wrong_column_type(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "wrong.sqlite"
            with closing(sqlite3.connect(path)) as db:
                db.executescript(SCHEMA.replace("serial INTEGER", "serial TEXT"))
            before = state(path)
            with self.assertRaises(UnknownSchema), open_snapshot(path):
                self.fail("Accepted changed column types")
            self.assertEqual(state(path), before)

    def test_sidecars(self):
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix), synthetic_snapshot() as path:
                Path(str(path) + suffix).touch()
                with self.assertRaisesRegex(ValueError, "автономная"), open_snapshot(path):
                    self.fail("Accepted non-standalone snapshot")
