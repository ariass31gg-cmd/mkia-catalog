"""Reproducible fingerprints of a frozen SQLite backup. No target database."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from uuid import UUID

from .checks import GROUP, validate
from .reader import open_snapshot
from .schema import TABLES

BLOCK_SIZE = 64 * 1024
KEYS = {
    "categories": ("code",),
    "retired_codes": ("category", "serial"),
    "version_sequences": GROUP,
    "document_groups": GROUP,
}


@dataclass(frozen=True)
class SourceSnapshot:
    source_id: UUID
    snapshot_id: UUID
    file_sha256: str
    schema_version: str
    transform_version: str = "1"


@dataclass(frozen=True)
class SourceOriginal:
    size: int
    sha256: str


@dataclass(frozen=True)
class Manifest:
    snapshot: SourceSnapshot
    rows: dict[tuple, str]
    nulls: dict[tuple, tuple[str, ...]]
    originals: dict[tuple[UUID, str, int], SourceOriginal]


class InvalidSnapshot(ValueError):
    def __init__(self, errors, warnings):
        self.errors = errors
        self.warnings = warnings
        super().__init__(f"Ошибок снимка: {len(errors)}")


def _file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _original(db, table, row, errors):
    key = (table, row["id"])
    if row.pop("_type") != "blob":
        errors.append(("content_type", key))
        return None
    length = row.pop("_length")
    digest = hashlib.sha256()
    size = 0
    with db.blobopen(table, "content", row["id"], readonly=True) as blob:
        while chunk := blob.read(BLOCK_SIZE):
            size += len(chunk)
            digest.update(chunk)
    if not size == length == row["size"]:
        errors.append(("size", key))
    return SourceOriginal(size, digest.hexdigest())


def _read_table(db, table, manifest, errors):
    columns = {r["name"]: r["type"] for r in db.execute(f'PRAGMA table_info("{table}")')}
    has_blob = columns.pop("content", None) is not None
    fields = ", ".join(f'"{name}"' for name in columns)
    if has_blob:
        fields += ", typeof(content) AS _type, length(content) AS _length"
    keys = KEYS.get(table, ("id",))
    records = {}
    for result in db.execute(f'SELECT {fields} FROM "{table}" ORDER BY rowid'):
        row = dict(result)
        pk = tuple(row[name] for name in keys)
        if len(pk) == 1:
            pk = pk[0]
        key = (table, pk)
        for name, kind in columns.items():
            value = row[name]
            expected = int if kind == "INTEGER" else str
            if value is not None and not isinstance(value, expected):
                raise InvalidSnapshot([("column_type", key, name)], [])
            if isinstance(value, str) and "\x00" in value:
                errors.append(("nul_character", key, name))
        if has_blob:
            original = _original(db, table, row, errors)
            if original:
                manifest.originals[manifest.snapshot.snapshot_id, table, pk] = original
                row["content"] = {"sha256": original.sha256}
        # JSON preserves integers, strings, empty strings and null separately.
        data = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        manifest.rows[key] = hashlib.sha256(data.encode()).hexdigest()
        manifest.nulls[key] = tuple(sorted(k for k, v in row.items() if v is None))
        records[pk] = row
    return records


def build_manifest(path, *, source_id, snapshot_id, expected=None):
    """Return (manifest, warnings). An expected manifest pins the exact backup."""
    if not isinstance(source_id, UUID) or not isinstance(snapshot_id, UUID):
        raise ValueError("Нужны идентификатор источника и UUID снимка")
    path = Path(path).resolve(strict=True)
    errors = []
    warnings = []
    with open_snapshot(path) as snapshot:
        db = snapshot.connection
        profile = snapshot.profile
        schema = f"1-mark{int(profile.has_mark)}-group{int(profile.has_group_id)}"
        info = SourceSnapshot(source_id, snapshot_id, _file_hash(path), schema)
        manifest = Manifest(info, {}, {}, {})
        if [r[0] for r in db.execute("PRAGMA integrity_check")] != ["ok"]:
            errors.append(("integrity",))
        records = {t: _read_table(db, t, manifest, errors) for t in TABLES}
        for table, rowid, parent, index in db.execute("PRAGMA foreign_key_check"):
            # Composite keys need the actual source values, not the hidden rowid.
            fields = ", ".join(KEYS.get(table, ("id",)))
            values = db.execute(f'SELECT {fields} FROM "{table}" WHERE rowid=?', (rowid,)).fetchone()
            pk = values[0] if len(values) == 1 else tuple(values)
            errors.append(("foreign_key", (table, pk), parent, index))
        validate(records, errors, warnings)
        if _file_hash(path) != info.file_sha256:
            errors.append(("changed_during_read",))
    if expected is not None:
        if expected.snapshot != info:
            errors.append(("snapshot_mismatch",))
        for kind in ("rows", "nulls", "originals"):
            before, after = getattr(expected, kind), getattr(manifest, kind)
            for key in dict.fromkeys((*before, *after)):
                if before.get(key) != after.get(key):
                    errors.append((kind + "_mismatch", key))
    if errors:
        raise InvalidSnapshot(errors, warnings)
    return manifest, warnings
