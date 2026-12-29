from contextlib import closing
from hashlib import sha256
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

from ..manifest import BLOCK_SIZE, InvalidSnapshot, build_manifest
from ..schema import Profile
from .fixtures import VERSION, synthetic_snapshot


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.path = self.enterContext(synthetic_snapshot())
        self.ids = dict(source_id=uuid4(), snapshot_id=uuid4())

    def read(self, **kw):
        return build_manifest(self.path, **self.ids, **kw)

    def change(self, sql, args=()):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(sql, args)

    def errors(self, **kw):
        with self.assertRaises(InvalidSnapshot) as caught:
            self.read(**kw)
        return caught.exception.errors

    def test_repeat_and_types(self):
        before = self.path.read_bytes()
        manifest, warnings = self.read()
        self.assertEqual(warnings, [])
        self.assertEqual(self.read(expected=manifest), (manifest, []))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(manifest.snapshot.file_sha256, sha256(before).hexdigest())
        self.assertEqual(len(manifest.rows), 16)
        self.assertIn(("version_sequences", (1, "drawing", "pdf")), manifest.rows)
        self.assertIn(("retired_codes", ("012345", 7)), manifest.rows)
        key = ("categories", "01")
        self.change("UPDATE categories SET parent=NULL WHERE code='01'")
        self.assertEqual(self.errors(expected=manifest),
                         [("snapshot_mismatch",), ("rows_mismatch", key), ("nulls_mismatch", key)])

    def test_source_and_profile(self):
        first, _ = self.read()
        self.ids["source_id"] = uuid4()
        self.assertEqual(self.errors(expected=first), [("snapshot_mismatch",)])
        with synthetic_snapshot(Profile(False, False)) as path:
            old, _ = build_manifest(path, **self.ids)
            self.assertNotEqual(first.snapshot.schema_version, old.snapshot.schema_version)

    def test_stream_and_substitution(self):
        payload = VERSION * BLOCK_SIZE
        for table in ("versions", "attachments"):
            self.change(f"UPDATE {table} SET content=?, size=?", (payload, len(payload)))
        reads = []
        connect = sqlite3.connect

        class TrackedBlob:
            def __init__(self, blob):
                self.blob = blob

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.blob.close()

            def read(self, size):
                reads.append(size)
                return self.blob.read(size)

        class Connection(sqlite3.Connection):
            def blobopen(self, *args, **kwargs):
                return TrackedBlob(super().blobopen(*args, **kwargs))

        def tracked(*args, **kwargs):
            return connect(*args, factory=Connection, **kwargs)

        with patch("sqlite3.connect", tracked), patch(
            "legacy_import.reader.Snapshot.rows", side_effect=AssertionError
        ):
            manifest, _ = self.read()
        self.assertGreater(len(reads), 2)
        self.assertTrue(all(0 < n <= BLOCK_SIZE for n in reads))
        uid = self.ids["snapshot_id"]
        self.assertEqual(len(manifest.originals), 2)
        for table in ("versions", "attachments"):
            ref = manifest.originals[uid, table, 42]
            self.assertEqual((ref.size, ref.sha256), (len(payload), sha256(payload).hexdigest()))
        self.change("UPDATE versions SET content=?", (payload[:-1] + b"!",))
        errors = self.errors(expected=manifest)
        self.assertIn(("originals_mismatch", (uid, "versions", 42)), errors)
        self.assertIn(("rows_mismatch", ("versions", 42)), errors)
        self.assertEqual(len(errors), 3)

    def test_corrupt_relationships(self):
        cases = [
            ("UPDATE versions SET size=1", "size"),
            ("UPDATE attachments SET content='text'", "content_type"),
            ("UPDATE categories SET parent='09' WHERE code='012'", "missing_parent"),
            ("UPDATE project_groups SET parent_id=1", "cycle"),
            ("UPDATE folders SET parent_id=99", "missing_parent"),
            ("UPDATE projects SET group_id=99", "foreign_key"),
            ("UPDATE retired_codes SET serial=1", "retired"),
            ("UPDATE retired_codes SET category='999999'", "category"),
            ("UPDATE document_groups SET current_id=42 WHERE current_mode='none'", "current_version"),
            ("UPDATE versions SET extension='stl'", "current_version"),
            ("UPDATE version_sequences SET last_version=0", "sequence"),
        ]
        for sql, code in cases:
            with self.subTest(sql=sql), synthetic_snapshot() as path:
                self.path = path
                self.change(sql)
                self.assertIn(code, [e[0] for e in self.errors()])

    def test_folder_ownership(self):
        self.change("INSERT INTO projects VALUES (2,'Beta','','',NULL)")
        self.change("INSERT INTO folders VALUES (2,2,1,'Child')")
        self.change("UPDATE items SET folder_id=2")
        self.change("UPDATE attachments SET folder_id=2")
        self.assertEqual(self.errors(), [
            ("foreign_folder", ("folders", 2), ("folders", 1)),
            ("foreign_folder", ("items", 1), ("folders", 2)),
            ("foreign_folder", ("attachments", 42), ("folders", 2)),
        ])

    def test_warning_scopes_and_items(self):
        self.change("INSERT INTO folders VALUES (2,1,NULL,'папка')")
        self.change("INSERT INTO folders VALUES (3,1,1,'Папка')")
        self.change("INSERT INTO project_groups VALUES (2,NULL,'группа')")
        self.change("INSERT INTO items (id, project_id, name, kind, category, serial, created_at) "
                    "VALUES (2,1,'Пример','detail','012345',2,'')")
        self.change("INSERT INTO attachments SELECT 43,1,1,filename,extension,original_name,"
                    "author,description,uploaded_at,size,content FROM attachments")
        _, warnings = self.read()
        self.assertEqual(warnings, [
            ("similar_name", ("project_groups", 1), ("project_groups", 2)),
            ("similar_name", ("folders", 1), ("folders", 2)),
        ])

    def test_ascii_duplicates_despite_unique_index(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            # Simulate a backup produced with an incompatible NOCASE collation.
            db.create_collation("NOCASE", lambda a, b: (a > b) - (a < b))
            db.execute("INSERT INTO projects VALUES (2,'alpha','','',NULL)")
            db.execute("UPDATE folders SET name='Папка ABC'")
            db.execute("INSERT INTO folders VALUES (2,1,NULL,'Папка abc')")
        errors = self.errors()
        for table in ("folders", "projects"):
            self.assertIn(("duplicate_name", (table, 1), (table, 2)), errors)

    def test_missing_file(self):
        self.path = self.path.with_name("absent.sqlite")
        with self.assertRaises(FileNotFoundError):
            self.read()
        self.assertFalse(self.path.exists())
