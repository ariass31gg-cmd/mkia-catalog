"""Одиночное удаление и пакетные операции локального HTTP API."""

from tests import fixtures
from tests.support import CatalogTestCase


class OperationCase(CatalogTestCase):
    def setUp(self):
        super().setUp()
        self.downloads = {}

    def state(self):
        data = self.client.request("GET", "/api/state").json()
        tree = {}
        for kind in ("project-groups", "projects", "folders", "items", "attachments"):
            for row in data[kind.replace("-", "_")]:
                key = (kind, row["id"])
                self.assertNotIn(key, tree)
                tree[key] = row
        return tree

    def snapshot(self):
        tree = self.state()
        for (kind, item_id), row in list(tree.items()):
            if kind != "items":
                continue
            card = self.client.request("GET", f"/api/items/{item_id}").json()
            for field in ("id", "project_id", "project_name", "folder_id", "designation"):
                self.assertEqual(card["item"][field], row[field], field)
            self.assertEqual(row["version_count"], len(card["versions"]))
            row["groups"] = card["groups"]
            row["sequences"] = card["sequences"]
            for version in card["versions"]:
                key = ("files", version["id"])
                self.assertNotIn(key, tree)
                self.assertEqual(version["item_id"], item_id)
                tree[key] = version
        return tree

    def assert_tree(self, expected):
        self.assertEqual(self.snapshot(), expected)
        for key, content in self.downloads.items():
            kind, node_id = key
            route = "download" if kind == "files" else "attachment-download"
            path = f"/api/{route}/{node_id}"
            if key in expected:
                self.assertTrue(self.client.request("GET", path).body == content, path)
            else:
                self.assertTrue(self.client.request("GET", path, expected=404).json()["error"])

    def assert_deleted(self, before, removed):
        for kind, node_id in removed:
            row = before.pop((kind, node_id))
            path = f"/api/delete-impact/{kind}/{node_id}"
            self.assertTrue(self.client.request("GET", path, expected=404).json()["error"])
            if kind == "items":
                self.client.request("GET", f"/api/items/{node_id}", expected=404)
                query = {"category": row["category"], "serial": row["serial"]}
                result = self.client.request("GET", "/api/suggest", query=query).json()
                self.assertIs(result["available"], False)
                existing = result["existing"]
                self.assertIs(existing["retired"], True)
                self.assertIsNone(existing["id"])
                for field in ("category", "serial", "name", "designation"):
                    self.assertEqual(existing[field], row[field], field)
            if kind == "files" and ("items", row["item_id"]) not in removed:
                before["items", row["item_id"]]["version_count"] -= 1
        self.assert_tree(before)

    def reject(self, method, path, body, status, before):
        response = self.client.request(method, path, json=body, expected=status)
        error = response.json()["error"]
        self.assertTrue(error)
        self.assert_tree(before)
        return error

    def create(self, kind, payload):
        result = self.client.request("POST", f"/api/{kind}", json=payload).json()
        node_id = result["id"]
        row = self.state()[kind, node_id]
        fields = payload.copy()
        if kind == "folders":
            fields["parent_id"] = fields.pop("folder_id")
        for field, value in fields.items():
            self.assertEqual(row[field], value, field)
        return node_id

    def folder(self, project, name, parent=None):
        return self.create("folders", fixtures.folder_payload(project, name, folder_id=parent))

    def item(self, project, folder, name):
        payload = fixtures.item_payload(project, name, folder_id=folder)
        item = self.client.request("POST", "/api/items", json=payload).json()
        card = self.client.request("GET", f"/api/items/{item['id']}").json()
        self.assertEqual(card["item"], item)
        row = self.state()["items", item["id"]]
        self.assertEqual((row["project_id"], row["folder_id"], row["name"]), (project, folder, name))
        self.assertEqual(row["designation"], item["designation"])
        return item["id"]

    def version(self, item, variant, number=1):
        content = fixtures.pdf_bytes(variant)
        result = self.client.request(
            "POST", f"/api/items/{item}/versions", fields=fixtures.version_payload(number),
            file=("sample.pdf", content),
        ).json()
        key = ("files", result["id"])
        row = self.snapshot()[key]
        self.assertEqual((row["item_id"], row["version"]), (item, number))
        self.assertEqual(row["filename"], result["filename"])
        self.assertTrue(self.client.request("GET", f"/api/download/{result['id']}").body == content)
        self.downloads[key] = content
        return result["id"]

    def attachment(self, project, folder, variant):
        content = fixtures.attachment_bytes(variant)
        fields = fixtures.attachment_payload(project, f"Записка {variant}", folder_id=folder)
        result = self.client.request(
            "POST", "/api/attachments", fields=fields, file=("note.txt", content)
        ).json()
        key = ("attachments", result["id"])
        self.assertEqual(self.state()[key], result)
        self.assertEqual((result["project_id"], result["folder_id"]), (project, folder))
        path = f"/api/attachment-download/{result['id']}"
        self.assertTrue(self.client.request("GET", path).body == content, path)
        self.downloads[key] = content
        return result["id"]


class DeleteTests(OperationCase):
    def setUp(self):
        super().setUp()
        self.group = self.create("project-groups", fixtures.project_group_payload())
        self.nested = self.create(
            "project-groups", fixtures.project_group_payload("Макеты", parent_id=self.group)
        )
        self.project = self.create("projects", fixtures.project_payload(group_id=self.nested))
        self.root = self.folder(self.project, "Сборка")
        self.child = self.folder(self.project, "Детали", self.root)
        self.part = self.item(self.project, self.child, "Вставка")
        self.pdf = self.version(self.part, 1)
        self.note = self.attachment(self.project, self.child, 1)
        self.contents = {
            ("folders", self.root), ("folders", self.child), ("items", self.part),
            ("files", self.pdf), ("attachments", self.note),
        }

        other = self.create("project-groups", fixtures.project_group_payload("Соседи"))
        project = self.create("projects", fixtures.project_payload("Проект Б", group_id=other))
        folder = self.folder(project, "Сборка")
        self.version(self.item(project, folder, "Опора"), 2)
        self.attachment(project, folder, 2)

    def impact(self, kind, node_id, row, counts):
        name = row["filename"] if kind in ("files", "attachments") else row["name"]
        impact = self.client.request("GET", f"/api/delete-impact/{kind}/{node_id}").json()
        self.assertEqual(impact, {"name": name, **counts})
        return impact

    def preview(self, kind, node_id, **counts):
        before = self.snapshot()
        impact = self.impact(kind, node_id, before[kind, node_id], counts)
        expected = {key: impact[key] for key in counts}
        self.reject("DELETE", f"/api/{kind}/{node_id}", {"expected": expected}, 400, before)
        return expected

    def delete(self, kind, node_id, stale, counts, removed):
        before = self.snapshot()
        path = f"/api/{kind}/{node_id}"
        self.reject("DELETE", path, {"confirm": True, "expected": stale}, 409, before)
        fresh = self.impact(kind, node_id, before[kind, node_id], counts)
        body = {"confirm": True, "expected": {key: fresh[key] for key in counts}}
        result = self.client.request("DELETE", path, json=body).json()
        self.assertEqual(result, {"deleted": fresh})
        self.assert_deleted(before, removed)

    def test_delete_project_group(self):
        old = self.preview(
            "project-groups", self.group, folders=4, items=1, files=2,
            projects=1, project_groups=2, project_folders=2,
        )
        extra = self.create("projects", fixtures.project_payload("Проект В", group_id=self.group))
        removed = self.contents | {
            ("project-groups", self.group), ("project-groups", self.nested),
            ("projects", self.project), ("projects", extra),
        }
        self.delete("project-groups", self.group, old, dict(old, projects=2), removed)

    def test_delete_project(self):
        old = self.preview("projects", self.project, folders=2, items=1, files=2)
        extra = self.folder(self.project, "Эскизы")
        removed = self.contents | {("projects", self.project), ("folders", extra)}
        self.delete("projects", self.project, old, dict(old, folders=3), removed)

    def test_delete_folder(self):
        self.folder(self.project, "Соседняя папка")
        old = self.preview("folders", self.root, folders=2, items=1, files=2)
        extra = self.item(self.project, self.root, "Крышка")
        removed = self.contents | {("items", extra)}
        self.delete("folders", self.root, old, dict(old, items=2), removed)

    def test_delete_item(self):
        old = self.preview("items", self.part, folders=0, items=1, files=1)
        second = self.version(self.part, 3, number=2)
        removed = {("items", self.part), ("files", self.pdf), ("files", second)}
        self.delete("items", self.part, old, dict(old, files=2), removed)

    # У отдельного файла нет потомков, поэтому неверное количество задаём явно.
    def test_delete_version(self):
        self.version(self.part, 3, number=2)
        counts = self.preview("files", self.pdf, folders=0, items=0, files=1)
        self.delete("files", self.pdf, dict(counts, files=0), counts, {("files", self.pdf)})

    def test_delete_attachment(self):
        self.attachment(self.project, self.child, 3)
        counts = self.preview("attachments", self.note, folders=0, items=0, files=1)
        self.delete("attachments", self.note, dict(counts, files=0), counts, {("attachments", self.note)})


class BatchTests(OperationCase):
    def setUp(self):
        super().setUp()
        self.source = self.create("projects", fixtures.project_payload())
        self.target = self.create("projects", fixtures.project_payload("Проект Б"))
        self.targets = {"folder": {"project_id": self.target}}
        self.root = self.folder(self.source, "Узел")
        self.child = self.folder(self.source, "Детали", self.root)
        self.selection = [
            {"type": "folders", "id": self.root},
            {"type": "folders", "id": self.child},
        ]

    def impact(self, selection, roots, folders, items=(), files=0):
        summary = self.client.request(
            "POST", "/api/batch/impact", json={"selection": selection}
        ).json()
        self.assertEqual(summary["selected"], len(selection))
        self.assertEqual(summary["root_count"], roots)
        self.assertEqual(summary["root_counts"]["folders"], roots)
        self.assertEqual(summary["total"], len(folders) + len(items) + files)
        self.assertEqual(summary["folders"], len(folders))
        self.assertEqual(summary["project_folders"], len(folders))
        self.assertEqual(summary["project_groups"], 0)
        self.assertEqual(summary["projects"], 0)
        self.assertEqual(summary["items"], len(items))
        self.assertEqual(summary["files"], files)
        self.assertEqual(summary["destinations"], ["folder"])
        self.assertCountEqual(summary["blocked"]["folders"], folders)
        self.assertCountEqual(summary["blocked"]["items"], items)
        self.assertTrue(summary["token"])
        return summary

    def move(self, selection, summary, expected, moved, skipped):
        body = {"selection": selection, "token": summary["token"], "targets": self.targets}
        result = self.client.request("POST", "/api/batch/move", json=body).json()
        self.assertEqual(result, {
            "selected": len(selection), "root_count": summary["root_count"],
            "moved": moved, "skipped": skipped,
        })
        self.assert_tree(expected)

    def delete(self, selection, summary, before, removed):
        body = {"selection": selection, "token": summary["token"], "confirm": True}
        result = self.client.request("POST", "/api/batch/delete", json=body).json()
        self.assertEqual(result, {"deleted": summary})
        self.assert_deleted(before, removed)

    def test_stale_token_and_retry(self):
        folders = [self.root, self.child]
        old = self.impact(self.selection, 1, folders)
        third = self.folder(self.source, "Вставки", self.child)
        folders.append(third)
        before = self.snapshot()
        stale = {"selection": self.selection, "token": old["token"]}
        self.reject("POST", "/api/batch/delete", dict(stale, confirm=True), 409, before)
        self.reject("POST", "/api/batch/move", dict(stale, targets=self.targets), 409, before)

        fresh = self.impact(self.selection, 1, folders)
        self.assertNotEqual(fresh["token"], old["token"])
        for folder in folders:
            before["folders", folder]["project_id"] = self.target
        self.move(self.selection, fresh, before, moved=1, skipped=0)

        fresh = self.impact(self.selection, 1, folders)
        unconfirmed = {"selection": self.selection, "token": fresh["token"]}
        self.reject("POST", "/api/batch/delete", unconfirmed, 400, before)
        self.delete(self.selection, fresh, before, {("folders", node) for node in folders})

    def test_move_and_delete_subtree(self):
        part = self.item(self.source, self.child, "Вставка")
        first = self.version(part, 1)
        second = self.version(part, 2, number=2)
        note = self.attachment(self.source, self.child, 1)
        stays = self.folder(self.target, "На месте")
        other = self.folder(self.source, "Вне выделения")
        self.version(self.item(self.source, other, "Опора"), 3)
        self.attachment(self.target, stays, 2)
        before = self.snapshot()
        selection = self.selection + [{"type": "folders", "id": stays}]
        summary = self.impact(selection, 2, [self.root, self.child, stays], [part], files=4)
        for folder in (self.root, self.child):
            before["folders", folder]["project_id"] = self.target
        before["items", part].update(
            project_id=self.target, project_name=before["projects", self.target]["name"]
        )
        before["attachments", note]["project_id"] = self.target
        self.move(selection, summary, before, moved=1, skipped=1)

        summary = self.impact(self.selection, 1, [self.root, self.child], [part], files=3)
        removed = {
            ("folders", self.root), ("folders", self.child), ("items", part),
            ("files", first), ("files", second), ("attachments", note),
        }
        self.delete(self.selection, summary, before, removed)

    def test_move_conflict_rolls_back(self):
        # Сервер переносит attachments раньше folders независимо от значений ID.
        note = self.attachment(self.source, None, 1)
        self.folder(self.target, "Узел")
        self.version(self.item(self.source, self.child, "Вставка"), 1)
        selection = [{"type": "attachments", "id": note}, {"type": "folders", "id": self.root}]
        before = self.snapshot()
        summary = self.client.request(
            "POST", "/api/batch/impact", json={"selection": selection}
        ).json()
        self.assertEqual(summary["root_count"], 2)
        self.assertEqual(summary["root_counts"]["attachments"], 1)
        self.assertEqual(summary["root_counts"]["folders"], 1)
        self.assertEqual(summary["total"], 5)
        body = {"selection": selection, "token": summary["token"], "targets": self.targets}
        error = self.reject("POST", "/api/batch/move", body, 409, before)
        self.assertIn("папка", error.casefold())

    def test_replaced_descendant_with_same_counts(self):
        replacement = self.folder(self.source, "Замена")
        selection = [{"type": "folders", "id": self.root}]
        old = self.impact(selection, 1, [self.root, self.child])
        path = f"/api/delete-impact/folders/{self.root}"
        initial = self.client.request("GET", path).json()
        self.assertEqual(initial, {"name": "Узел", "folders": 2, "items": 0, "files": 0})
        counts = {key: initial[key] for key in ("folders", "items", "files")}
        before = self.snapshot()
        for node, parent in ((self.child, None), (replacement, self.root)):
            body = {"project_id": self.source, "folder_id": parent}
            result = self.client.request("POST", f"/api/folders/{node}/move", json=body).json()
            self.assertEqual(result["parent_id"], parent)
            before["folders", node]["parent_id"] = parent
            self.assert_tree(before)

        fresh = self.impact(selection, 1, [self.root, replacement])
        self.assertNotEqual(fresh["token"], old["token"])
        stale = {"selection": selection, "token": old["token"], "confirm": True}
        self.reject("POST", "/api/batch/delete", stale, 409, before)

        # В одиночном DELETE по-прежнему подходят исходные количества.
        self.assertEqual(self.client.request("GET", path).json(), initial)
        body = {"confirm": True, "expected": counts}
        result = self.client.request("DELETE", f"/api/folders/{self.root}", json=body).json()
        self.assertEqual(result, {"deleted": initial})
        self.assert_deleted(before, {("folders", self.root), ("folders", replacement)})
