"""Нумерация, имена и выбор текущей версии документа через HTTP."""

from tests import fixtures
from tests.support import CatalogTestCase


DRAWING = ("drawing", "pdf")


class VersionTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        project = fixtures.project_payload()
        project_id = self.client.request("POST", "/api/projects", json=project).json()["id"]
        projects = self.client.request("GET", "/api/state").json()["projects"]
        self.assertIn((project_id, project["name"]), [(p["id"], p["name"]) for p in projects])

        payload = fixtures.item_payload(project_id, mark="Макет", execution="А1")
        self.item = self.client.request("POST", "/api/items", json=payload).json()
        self.assertEqual(self.item["project_id"], project_id)
        self.item_path = f'/api/items/{self.item["id"]}'
        card = self.client.request("GET", self.item_path).json()
        self.assertEqual(card["item"], self.item)
        for key in ("groups", "sequences", "versions"):
            self.assertEqual(card[key], [])

        self.versions = {}
        self.contents = {}
        self.v1 = self.upload(1)
        self.assert_card(latest=self.v1, current=self.v1, last=1)

    def filename(self, kind, extension, number, base=""):
        suffix = {"drawing": "ЧД", "spec": "СП"}[kind]
        standard = f'Макет {self.item["designation"]}_{suffix}'
        return f"{base or standard}_v{number:02d}.{extension}"

    def upload(self, number, group=DRAWING, *, fields=None, expected=201):
        kind, extension = group
        if fields is None:
            fields = fixtures.version_payload(number, doc_kind=kind)
        original = f"Исходник-{kind}-{number}.{extension}"
        variant = number if kind == "drawing" else number + 10
        content = fixtures.pdf_bytes(variant) if extension == "pdf" else fixtures.stl_bytes(variant)
        result = self.client.request(
            "POST", f"{self.item_path}/versions", fields=fields,
            file=(original, content), expected=expected,
        ).json()
        if expected == 400:
            self.assertTrue(result["error"])
            return

        file_id = result["id"]
        self.assertNotIn(file_id, self.versions)
        self.assertEqual(result["version"], number)
        name = self.filename(kind, extension, number, fields.get("custom_base", ""))
        self.assertEqual(result["filename"], name)
        self.versions[file_id] = {
            "item_id": self.item["id"], "doc_kind": kind, "extension": extension,
            "version": number, "original_name": original, "size": len(content),
            "changes": fields["changes"], "author": fields["author"],
            "document_date": fields["document_date"],
        }
        self.contents[file_id] = content
        return file_id

    def assert_card(self, *, latest, current, last, mode="auto", base=""):
        """Для соседних групп ожидается неизменная V1 в автоматическом режиме."""
        card = self.client.request("GET", self.item_path).json()
        self.assertEqual(card["item"], self.item)
        self.assertCountEqual([v["id"] for v in card["versions"]], self.versions.keys())
        groups = {}
        sequences = {}
        for row in card["versions"]:
            file_id = row["id"]
            original = self.versions[file_id]
            kind, extension = original["doc_kind"], original["extension"]
            group = (kind, extension)
            main = group == DRAWING
            settings = {
                "custom_base": base if main else "",
                "current_mode": mode if main else "auto",
                "current_id": current if main and mode == "manual" else None,
            }
            key = {"doc_kind": kind, "extension": extension}
            groups[group] = {**key, **settings}
            sequences[group] = {**key, "last_version": last if main else 1}
            name = self.filename(kind, extension, original["version"], settings["custom_base"])
            expected = {**original, **settings, "filename": name}
            self.assertEqual({k: row[k] for k in expected}, expected)
            self.assertIs(row["latest"], file_id == latest if main else True)
            self.assertIs(row["current"], file_id == current if main else True)
            path = f"/api/download/{file_id}"
            body = self.client.request("GET", path).body
            self.assertTrue(body == self.contents[file_id], f"Изменились байты {path}")
        self.assertCountEqual(card["groups"], groups.values())
        self.assertCountEqual(card["sequences"], sequences.values())

    def add_other_groups(self):
        for group in (("spec", "pdf"), ("drawing", "stl")):
            self.upload(1, group)
            self.assert_card(latest=self.v1, current=self.v1, last=1)

    def set_mode(self, file_id, mode):
        result = self.client.request(
            "POST", f"/api/files/{file_id}/current", json={"mode": mode}
        ).json()
        self.assertEqual(result, {"id": file_id})

    def delete_version(self, file_id):
        impact = self.client.request("GET", f"/api/delete-impact/files/{file_id}").json()
        counts = {"folders": 0, "items": 0, "files": 1}
        name = self.filename(*DRAWING, self.versions[file_id]["version"])
        self.assertEqual(impact, {"name": name, **counts})
        result = self.client.request(
            "DELETE", f"/api/files/{file_id}", json={"confirm": True, "expected": counts}
        ).json()
        self.assertEqual(result["deleted"], impact)
        del self.versions[file_id]
        del self.contents[file_id]
        missing = self.client.request("GET", f"/api/download/{file_id}", expected=404)
        self.assertTrue(missing.json()["error"])

    def test_missing_changes_preserves_number(self):
        fields = fixtures.version_payload(2)
        del fields["changes"]
        self.upload(2, fields=fields, expected=400)
        self.assert_card(latest=self.v1, current=self.v1, last=1)

        v2 = self.upload(2)
        self.assert_card(latest=v2, current=v2, last=2)

    def test_current_modes_by_group(self):
        self.add_other_groups()
        v2 = self.upload(2)
        self.assert_card(latest=v2, current=v2, last=2)
        self.set_mode(self.v1, "manual")
        self.assert_card(latest=v2, current=self.v1, last=2, mode="manual")
        v3 = self.upload(3)
        self.assert_card(latest=v3, current=self.v1, last=3, mode="manual")

        self.set_mode(self.v1, "none")
        self.assert_card(latest=v3, current=None, last=3, mode="none")
        v4 = self.upload(4)
        self.assert_card(latest=v4, current=None, last=4, mode="none")
        self.set_mode(self.v1, "auto")
        self.assert_card(latest=v4, current=v4, last=4)

    def test_rename_and_restore_group(self):
        self.add_other_groups()
        v2 = self.upload(2)
        self.assert_card(latest=v2, current=v2, last=2)
        path = f"/api/files/{self.v1}/rename"
        base = "Контур детали"
        data = {"custom_base": base}
        refusal = self.client.request("POST", path, json=data, expected=400)
        self.assertTrue(refusal.json()["error"])
        self.assert_card(latest=v2, current=v2, last=2)

        renamed = self.client.request("POST", path, json={**data, "confirm": True})
        self.assertEqual(renamed.json(), {"id": self.v1})
        self.assert_card(latest=v2, current=v2, last=2, base=base)
        restored = self.client.request("POST", path, json={"custom_base": "", "confirm": True})
        self.assertEqual(restored.json(), {"id": self.v1})
        self.assert_card(latest=v2, current=v2, last=2)

    def test_custom_name_on_upload(self):
        fields = fixtures.version_payload(2)
        fields["custom_base"] = "Пробный контур"
        self.upload(2, fields=fields, expected=400)
        self.assert_card(latest=self.v1, current=self.v1, last=1)

        fields["custom_confirm"] = "yes"
        v2 = self.upload(2, fields=fields)
        self.assert_card(latest=v2, current=v2, last=2, base=fields["custom_base"])

    def test_delete_pinned_version(self):
        v2 = self.upload(2)
        self.assert_card(latest=v2, current=v2, last=2)
        self.set_mode(self.v1, "manual")
        self.assert_card(latest=v2, current=self.v1, last=2, mode="manual")
        self.delete_version(self.v1)
        self.assert_card(latest=v2, current=None, last=2, mode="none")

    def test_delete_latest_preserves_sequence(self):
        v2 = self.upload(2)
        self.assert_card(latest=v2, current=v2, last=2)
        self.delete_version(v2)
        self.assert_card(latest=self.v1, current=self.v1, last=2)
        v3 = self.upload(3)
        self.assert_card(latest=v3, current=v3, last=3)
