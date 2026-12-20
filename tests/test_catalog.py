"""Справочник ЕСКД, поиск изделий и регистрация обозначений в прототипе."""

from tests.fixtures import (
    CATEGORY_PATH,
    PRIMARY_CATEGORY,
    SECONDARY_CATEGORY,
    item_payload,
    pdf_bytes,
    project_payload,
    version_payload,
)
from tests.support import CatalogTestCase


class CatalogTests(CatalogTestCase):
    def get(self, path, **query):
        return self.client.request("GET", path, query=query).json()

    def create_project(self, name="Проект А"):
        data = project_payload(name)
        project_id = self.client.request("POST", "/api/projects", json=data).json()["id"]
        projects = self.get("/api/state")["projects"]
        self.assertIn((project_id, name), [(p["id"], p["name"]) for p in projects])
        return project_id

    def assert_item(self, item, data, serial):
        self.assertIs(type(item["serial"]), int)
        expected = {**data, "serial": serial}
        self.assertEqual({key: item[key] for key in expected}, expected)
        designation = f'МКИА.{data["category"]}.{serial:03d}'
        if data["execution"]:
            designation += "-" + data["execution"]
        self.assertEqual(item["designation"], designation)
        self.assertEqual(self.get(f'/api/items/{item["id"]}')["item"], item)

    def create_item(self, data, serial=1):
        item = self.client.request("POST", "/api/items", json=data).json()
        self.assert_item(item, data, serial)
        return item

    def patch_item(self, item_id, data):
        updated = self.client.request("PATCH", f"/api/items/{item_id}", json=data).json()
        self.assertEqual(updated["id"], item_id)
        self.assert_item(updated, data, data["serial"])
        return updated

    def assert_pdf(self, file_id):
        content = self.client.request("GET", f"/api/download/{file_id}").body
        self.assertTrue(content == pdf_bytes(), "Изменились байты чертежа")

    def upload_drawing(self, item):
        path = f'/api/items/{item["id"]}'
        fields = version_payload(changes="Уточнена фаска")
        original = "Эскиз контура.pdf"
        uploaded = self.client.request(
            "POST", path + "/versions", fields=fields, file=(original, pdf_bytes())
        ).json()
        self.assertEqual(uploaded["version"], 1)
        card = self.get(path)
        self.assertEqual(card["item"], item)
        self.assertEqual(len(card["versions"]), 1)
        version = card["versions"][0]
        expected = {**uploaded, **fields, "item_id": item["id"], "original_name": original}
        self.assertEqual({key: version[key] for key in expected}, expected)
        self.assert_pdf(version["id"])
        return card

    def delete_confirmed(self, resource, name, *, items, files):
        impact = self.get(f"/api/delete-impact/{resource}")
        self.assertEqual(impact, {"name": name, "folders": 0, "items": items, "files": files})
        counts = {key: impact[key] for key in ("folders", "items", "files")}
        result = self.client.request(
            "DELETE", f"/api/{resource}", json={"confirm": True, "expected": counts}
        ).json()
        self.assertEqual(result["deleted"], impact)

    def assert_retired(self, item, next_number):
        suggestion = self.get("/api/suggest", category=item["category"], serial=item["serial"])
        self.assertEqual(suggestion["next"], next_number)
        self.assertIs(suggestion["available"], False)
        existing = suggestion["existing"]
        self.assertIs(existing["retired"], True)
        self.assertIsNone(existing["id"])
        for key in ("category", "serial", "name", "designation"):
            self.assertEqual(existing[key], item[key])
        return existing

    def test_category_tree_and_search(self):
        parent = ""
        path = []
        for level, code in enumerate(CATEGORY_PATH, start=1):
            rows = self.get("/api/categories", parent=parent) if parent else self.get("/api/categories")
            codes = [code, SECONDARY_CATEGORY] if level == 5 else [code]
            self.assertEqual([row["code"] for row in rows], codes)
            for row in rows:
                self.assertEqual((row["parent"], row["level"]), (parent, level))
            path.append(rows[0])
            parent = code
        self.assertEqual(self.get("/api/categories", parent=PRIMARY_CATEGORY), [])
        self.assertEqual(self.get("/api/category-path", code=PRIMARY_CATEGORY), path)
        self.assertEqual(self.get("/api/category-path"), [])

        for query, expected in (
            (CATEGORY_PATH[-2], [CATEGORY_PATH[-2], PRIMARY_CATEGORY, SECONDARY_CATEGORY]),
            ("8765", []),
            ("  ЛАЗУРНЫЕ ", [PRIMARY_CATEGORY]),
            ("солнечный", [SECONDARY_CATEGORY]),
        ):
            with self.subTest(q=query):
                matches = self.get("/api/categories", q=query)
                self.assertEqual([row["code"] for row in matches], expected)

    def test_find_number(self):
        self.assertEqual(self.get("/api/find-number"), {"recognized": False})
        name = f"Макет мкиа.{PRIMARY_CATEGORY}.001-А1.pdf"
        expected = {
            "recognized": True, "category": PRIMARY_CATEGORY,
            "serial": "001", "execution": "А1", "existing": None,
        }
        self.assertEqual(self.get("/api/find-number", name=name), expected)
        item = self.create_item(item_payload(self.create_project(), execution="А1"))
        match = self.get("/api/find-number", name=name)
        self.assertEqual(match["existing"]["id"], item["id"])
        self.assertEqual(match["existing"]["designation"], item["designation"])

    def test_intermediate_category_rejected(self):
        data = item_payload(self.create_project(), category=CATEGORY_PATH[-2])
        error = self.client.request("POST", "/api/items", json=data, expected=400).json()
        self.assertIn("ЕСКД", error["error"])
        self.assertEqual(self.get("/api/state")["items"], [])

    def test_registration_and_retirement(self):
        project_a = self.create_project()
        project_b = self.create_project("Проект Б")
        for _ in range(2):
            self.assertEqual(
                self.get("/api/suggest", category=PRIMARY_CATEGORY),
                {"next": "001", "available": True, "existing": None},
            )
        first = self.create_item(item_payload(project_a, "Первая деталь"))
        data = item_payload(project_b, "Вторая деталь")
        before = self.get("/api/state")
        conflict = self.client.request(
            "POST", "/api/items", json={**data, "serial": "001"}, expected=409
        ).json()
        self.assertEqual(conflict["existing"]["id"], first["id"])
        self.assertEqual(conflict["existing"]["designation"], first["designation"])
        self.assertEqual(conflict["next"], "002")
        self.assertEqual(self.get("/api/state"), before)
        second = self.create_item(data, serial=2)
        other = self.create_item(item_payload(project_b, "Другая деталь", category=SECONDARY_CATEGORY))

        resource = f'items/{second["id"]}'
        self.delete_confirmed(resource, second["name"], items=1, files=0)
        self.client.request("GET", f"/api/{resource}", expected=404)
        remaining = self.get("/api/state")["items"]
        self.assertCountEqual([row["id"] for row in remaining], [first["id"], other["id"]])
        retired = self.assert_retired(second, "003")
        conflict = self.client.request(
            "POST", "/api/items", json={**data, "serial": "002"}, expected=409
        ).json()
        self.assertEqual(conflict["existing"], retired)
        self.assertEqual(conflict["next"], "003")
        self.assertEqual(self.get("/api/state")["items"], remaining)
        self.assert_retired(second, "003")
        self.assertEqual(
            self.get("/api/suggest", category=PRIMARY_CATEGORY),
            {"next": "003", "available": True, "existing": None},
        )

    def test_edit_number_before_upload(self):
        project = self.create_project()
        data = item_payload(project, serial=1)
        item = self.create_item(data)
        other = self.create_item(item_payload(project, "Кольцо", category=SECONDARY_CATEGORY))
        pair = {"category": PRIMARY_CATEGORY, "serial": 1}
        occupied = self.get("/api/suggest", **pair)
        self.assertIs(occupied["available"], False)
        self.assertEqual(occupied["existing"]["id"], item["id"])
        self.assertEqual(self.get("/api/suggest", **pair, exclude=other["id"]), occupied)
        self.assertEqual(
            self.get("/api/suggest", **pair, exclude=item["id"]),
            {"next": "002", "available": True, "existing": None},
        )
        changed = {**data, "category": SECONDARY_CATEGORY, "serial": 2}
        updated = self.patch_item(item["id"], changed)
        retired = self.assert_retired(item, "002")
        path = f'/api/items/{item["id"]}'
        conflict = self.client.request("PATCH", path, json=data, expected=409).json()
        self.assertEqual(conflict["existing"], retired)
        self.assertEqual(self.get(path)["item"], updated)
        self.assert_retired(item, "002")

    def test_item_search(self):
        project = self.create_project()
        item = self.create_item(item_payload(project, "Лазурная втулка", execution="А1"))
        self.create_item(item_payload(project, "Кольцо"), serial=2)
        self.assertEqual(self.get("/api/search"), [])
        for query in ("ВТУЛКА", item["designation"].lower()):
            with self.subTest(q=query):
                results = self.get("/api/search", q=query)
                self.assertEqual([row["id"] for row in results], [item["id"]])
                self.assertEqual(results[0]["version_count"], 0)

        version = self.upload_drawing(item)["versions"][0]
        for query in ("эскиз контура", version["filename"], "фаска"):
            with self.subTest(q=query):
                results = self.get("/api/search", q=query)
                self.assertEqual([row["id"] for row in results], [item["id"]])
                self.assertEqual(results[0]["designation"], item["designation"])
                self.assertEqual(results[0]["version_count"], 1)
                self.assertEqual(results[0]["formats"], "pdf")

    def test_identity_locked_with_document(self):
        data = item_payload(self.create_project(), serial=1, execution="А1", mark="Образец")
        item = self.create_item(data)
        path = f'/api/items/{item["id"]}'
        card = self.upload_drawing(item)
        file_id = card["versions"][0]["id"]
        changes = {
            "category": SECONDARY_CATEGORY, "serial": 2, "execution": "Б2",
            "kind": "assembly", "mark": "Макет",
        }
        for field, value in changes.items():
            with self.subTest(field=field):
                payload = {**data, field: value}
                if field in ("category", "serial"):
                    suggestion = self.get(
                        "/api/suggest", category=payload["category"], serial=payload["serial"]
                    )
                    self.assertIs(suggestion["available"], True)
                error = self.client.request("PATCH", path, json=payload, expected=400).json()
                self.assertIn("уже есть документы", error["error"])
                self.assertEqual(self.get(path), card)
                self.assert_pdf(file_id)

        edited = {**data, "name": "Пластина", "material": "Стекло", "description": "Уточнение"}
        updated = self.patch_item(item["id"], edited)
        self.assertEqual(self.get(path), {**card, "item": updated})
        self.assert_pdf(file_id)

    def test_identity_after_last_version_deleted(self):
        # В прототипе блокировка зависит от наличия версий. В серверном проекте
        # предусмотрено архивирование, это правило на него не переносим.
        data = item_payload(self.create_project(), serial=1, execution="А1", mark="Образец")
        item = self.create_item(data)
        card = self.upload_drawing(item)
        version = card["versions"][0]
        self.delete_confirmed(f'files/{version["id"]}', version["filename"], items=0, files=1)
        path = f'/api/items/{item["id"]}'
        self.assertEqual(self.get(path), {**card, "versions": []})
        self.client.request("GET", f'/api/download/{version["id"]}', expected=404)

        changed = {
            **data, "category": SECONDARY_CATEGORY, "serial": 2, "execution": "Б2",
            "kind": "assembly", "mark": "Макет",
        }
        updated = self.patch_item(item["id"], changed)
        self.assertEqual(self.get(path), {**card, "item": updated, "versions": []})
        self.assert_retired(item, "002")
