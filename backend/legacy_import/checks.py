"""Source relationships beyond SQLite's declared constraints."""

from collections import defaultdict
import re

from catalog.names import name_key

GROUP = ("item_id", "doc_kind", "extension")
SCOPES = {
    "project_groups": ("parent_id",),
    "projects": (),
    "folders": ("project_id", "parent_id"),
    "attachments": ("project_id", "folder_id"),
}


def _names(table, rows, errors, warnings):
    exact = defaultdict(list)
    folded = defaultdict(list)
    for pk, row in rows.items():
        scope = tuple(row[field] for field in SCOPES[table])
        name = row["filename" if table == "attachments" else "name"]
        key = name_key(name)
        matches = exact[scope, key]
        for other in matches:
            errors.append(("duplicate_name", (table, other), (table, pk)))
        matches.append(pk)
        bucket = folded[scope, name.casefold()]
        for other, previous in bucket:
            if key != previous:
                warnings.append(("similar_name", (table, other), (table, pk)))
        bucket.append((pk, key))


def _tree(table, rows, errors):
    done = set()
    for start in rows:
        path = {}
        node = start
        while node in rows and node not in done:
            if node in path:
                cycle = list(path)[path[node]:]
                errors.append(("cycle", *((table, pk) for pk in cycle)))
                break
            path[node] = len(path)
            row = rows[node]
            if table == "categories":
                parent = row["parent"] or None
                level = row["level"]
                if (not node or not re.fullmatch("[0-9]{2,6}", node)
                        or level != len(node) - 1
                        or parent != (None if level == 1 else node[:-1])):
                    errors.append(("category_path", (table, node)))
            else:
                parent = row["parent_id"]
            if parent is None:
                break
            if parent not in rows:
                errors.append(("missing_parent", (table, node), (table, parent)))
            node = parent
        done.update(path)


def _documents(data, errors):
    versions = data["versions"]
    sequences = data["version_sequences"]
    groups = data["document_groups"]
    maxima = {}
    membership = {}
    for pk, row in versions.items():
        group = tuple(row[field] for field in GROUP)
        membership[pk] = group
        maxima[group] = max(maxima.get(group, 0), row["version"])
        if row["version"] <= 0:
            errors.append(("version_number", ("versions", pk)))
    for group in dict.fromkeys((*groups, *sequences, *maxima)):
        if group not in sequences or sequences[group]["last_version"] < maxima.get(group, 0):
            errors.append(("sequence", ("version_sequences", group)))
        if group in groups:
            row = groups[group]
            current = row["current_id"]
            if row["current_mode"] == "manual":
                valid = membership.get(current) == group
            else:
                valid = current is None
            if not valid:
                errors.append(("current_version", ("document_groups", group), ("versions", current)))


def validate(data, errors, warnings):
    for table in SCOPES:
        _names(table, data[table], errors, warnings)
    for table in ("categories", "project_groups", "folders"):
        _tree(table, data[table], errors)
    for table in ("folders", "items", "attachments"):
        field = "parent_id" if table == "folders" else "folder_id"
        for pk, row in data[table].items():
            folder = data["folders"].get(row[field])
            if folder and folder["project_id"] != row["project_id"]:
                errors.append(("foreign_folder", (table, pk), ("folders", row[field])))
    for table in ("items", "retired_codes"):
        for pk, row in data[table].items():
            code = row["category"]
            pair = (code, row["serial"])
            if code not in data["categories"] or len(code) != 6:
                errors.append(("category", (table, pk), ("categories", code)))
            if row["serial"] <= 0:
                errors.append(("serial", (table, pk)))
            if table == "items" and pair in data["retired_codes"]:
                errors.append(("retired", (table, pk), ("retired_codes", pair)))
    _documents(data, errors)
