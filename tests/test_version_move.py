"""Перенос закреплённой версии между изделиями через HTTP."""

from tests import fixtures
from tests.support import CatalogTestCase


GROUP = {"doc_kind": "drawing", "extension": "pdf"}


def drawing_name(item, number, base):
    stem = base or f'Макет {item["designation"]}_ЧД'
    return f"{stem}_v{number:02d}.pdf"


class VersionMoveTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        self.contents = {}
        source_project = self.create_project("Проект источника")
        target_project = self.create_project("Проект назначения")
        folder = fixtures.folder_payload(target_project)
        folder_id = self.client.request("POST", "/api/folders", json=folder).json()["id"]
        folders = self.client.request("GET", "/api/state").json()["folders"]
        self.assertIn(
            (folder_id, target_project, folder["name"]),
            [(f["id"], f["project_id"], f["name"]) for f in folders],
        )
        self.source = self.create_item(source_project, "Исходная деталь")
        self.target = self.create_item(target_project, "Целевая деталь", folder_id)
        self.assertNotEqual(self.source["id"], self.target["id"])

        original = self.upload(self.source, 1, variant=1)
        self.pinned = self.set_mode(self.source, original, "manual")

    def create_project(self, name):
        payload = fixtures.project_payload(name)
        project_id = self.client.request("POST", "/api/projects", json=payload).json()["id"]
        projects = self.client.request("GET", "/api/state").json()["projects"]
        self.assertIn((project_id, name), [(p["id"], p["name"]) for p in projects])
        return project_id

    def create_item(self, project_id, name, folder_id=None):
        payload = fixtures.item_payload(project_id, name, folder_id=folder_id, mark="Макет")
        item = self.client.request("POST", "/api/items", json=payload).json()
        self.assertEqual(
            (item["project_id"], item["folder_id"], item["name"]), (project_id, folder_id, name)
        )
        self.assertEqual(self.card(item), {"item": item, "groups": [], "sequences": [], "versions": []})
        return item

    def card(self, item):
        card = self.client.request("GET", f'/api/items/{item["id"]}').json()
        card["versions"].sort(key=lambda row: row["version"])
        return card

    def assert_bytes(self, file_id):
        path = f"/api/download/{file_id}"
        body = self.client.request("GET", path).body
        self.assertTrue(body == self.contents[file_id], f"Изменились байты {path}")

    def assert_unchanged(self, before):
        self.assertEqual(self.card(before["item"]), before)
        for row in before["versions"]:
            self.assert_bytes(row["id"])

    def assert_group(self, item, *, last, mode, current_id=None, base=""):
        card = self.card(item)
        self.assertEqual(card["item"], item)
        self.assertEqual(card["sequences"], [{**GROUP, "last_version": last}])
        group = {**GROUP, "custom_base": base, "current_mode": mode, "current_id": current_id}
        self.assertEqual(card["groups"], [group])
        for row in card["versions"]:
            self.assertEqual({key: row[key] for key in group}, group)
            self.assert_bytes(row["id"])
        return card

    def upload(self, item, number, *, variant, base="", mode="auto"):
        fields = fixtures.version_payload(
            number, author=f"Автор {variant}", document_date=f"2024-02-{variant:02d}",
            changes=f"Уточнён контур {variant}",
        )
        original = f"Эскиз-{variant}.pdf"
        content = fixtures.pdf_bytes(variant)
        form = {**fields, "custom_base": base, "custom_confirm": "yes"} if base else fields
        result = self.client.request(
            "POST", f'/api/items/{item["id"]}/versions', fields=form, file=(original, content)
        ).json()
        file_id = result["id"]
        self.assertNotIn(file_id, self.contents)
        self.contents[file_id] = content
        name = drawing_name(item, number, base)
        self.assertEqual(result, {"id": file_id, "version": number, "filename": name})
        card = self.assert_group(item, last=number, mode=mode, base=base)
        self.assertEqual(len(card["versions"]), 1)
        row = card["versions"][0]
        expected = {
            **result, **fields, "item_id": item["id"], "original_name": original, "size": len(content),
        }
        self.assertEqual({key: row[key] for key in expected}, expected)
        self.assertIs(row["latest"], True)
        self.assertIs(row["current"], mode == "auto")
        return row

    def set_mode(self, item, version, mode):
        file_id = version["id"]
        result = self.client.request(
            "POST", f"/api/files/{file_id}/current", json={"mode": mode}
        ).json()
        self.assertEqual(result, {"id": file_id})
        current_id = file_id if mode == "manual" else None
        card = self.assert_group(item, last=1, mode=mode, current_id=current_id, base=version["custom_base"])
        expected = {**version, "current_mode": mode, "current_id": current_id, "current": mode == "manual"}
        self.assertEqual(card["versions"], [expected])
        return card["versions"][0]

    def move_pinned(self, target_v1):
        file_id = self.pinned["id"]
        target = self.target
        mode = target_v1["current_mode"]
        current_id = target_v1["current_id"]
        base = target_v1["custom_base"]
        name = drawing_name(target, 2, base)
        result = self.client.request(
            "POST", f"/api/files/{file_id}/move", json={"item_id": target["id"]}
        ).json()
        self.assertEqual(result, {
            "id": file_id, "item_id": target["id"], "project_id": target["project_id"],
            "folder_id": target["folder_id"], "version": 2, "filename": name,
        })
        self.assertNotEqual(result["filename"], self.pinned["filename"])
        source = self.assert_group(self.source, last=1, mode="none")
        self.assertEqual(source["versions"], [])
        destination = self.assert_group(target, last=2, mode=mode, current_id=current_id, base=base)
        v1 = {**target_v1, "latest": False, "current": mode == "manual"}
        v2 = {
            **self.pinned, "item_id": target["id"], "version": 2, "filename": name,
            "custom_base": base, "current_mode": mode, "current_id": current_id,
            "latest": True, "current": mode == "auto",
        }
        self.assertEqual(destination["versions"], [v1, v2])
        return source, destination

    def test_move_to_auto_and_reuse_source(self):
        target_v1 = self.upload(self.target, 1, variant=2)
        _, destination = self.move_pinned(target_v1)
        self.upload(self.source, 2, variant=3, mode="none")
        self.assert_unchanged(destination)

    def test_repeat_move_preserves_both_cards(self):
        target_v1 = self.upload(self.target, 1, variant=2)
        source, destination = self.move_pinned(target_v1)
        file_id = self.pinned["id"]
        refusal = self.client.request(
            "POST", f"/api/files/{file_id}/move", json={"item_id": self.target["id"]}, expected=400
        )
        self.assertTrue(refusal.json()["error"])
        self.assert_unchanged(source)
        self.assert_unchanged(destination)

    def test_move_to_manual(self):
        target_v1 = self.upload(self.target, 1, variant=2, base="Целевой контур")
        self.move_pinned(self.set_mode(self.target, target_v1, "manual"))

    def test_move_to_none(self):
        target_v1 = self.upload(self.target, 1, variant=2)
        self.move_pinned(self.set_mode(self.target, target_v1, "none"))
