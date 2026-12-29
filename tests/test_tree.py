"""Дерево групп проектов и переносы содержимого проектов через HTTP."""

from tests import fixtures
from tests.support import CatalogTestCase


class TreeCase(CatalogTestCase):
    def setUp(self):
        super().setUp()
        self.downloads = {}

    def state(self):
        data = self.client.request("GET", "/api/state").json()
        tree = {}
        for key in ("project_groups", "projects", "folders", "items", "attachments"):
            tree[key] = {row["id"]: row for row in data[key]}
            self.assertEqual(len(tree[key]), len(data[key]), f"Повтор ID в {key}")
        return tree

    def snapshot(self):
        """Дополнить дерево историей изделий и сверить расположение по двум ответам."""
        tree = self.state()
        for item_id, item in tree["items"].items():
            card = self.client.request("GET", f"/api/items/{item_id}").json()
            detail = card.pop("item")
            for key in ("id", "project_id", "project_name", "folder_id", "designation"):
                self.assertEqual(detail[key], item[key], key)
            self.assertEqual(item["version_count"], len(card["versions"]))
            item["history"] = card
        return tree

    def assert_tree(self, expected):
        self.assertEqual(self.snapshot(), expected)
        for path, content in self.downloads.items():
            self.assertTrue(self.client.request("GET", path).body == content, f"Изменились байты {path}")

    def create(self, resource, payload):
        result = self.client.request("POST", f"/api/{resource}", json=payload).json()
        node_id = result["id"]
        row = self.state()[resource.replace("-", "_")][node_id]
        fields = payload.copy()
        if resource == "folders":
            fields["parent_id"] = fields.pop("folder_id")
        for key, value in fields.items():
            self.assertEqual(row[key], value, key)
        return node_id

    def rename(self, resource, node_id, **changes):
        expected = self.snapshot()
        result = self.client.request("PATCH", f"/api/{resource}/{node_id}", json=changes).json()
        self.assertEqual(result["id"], node_id)
        expected[resource.replace("-", "_")][node_id].update(changes)
        self.assert_tree(expected)

    def reject_move(self, resource, node_id, target, status):
        before = self.snapshot()
        response = self.client.request(
            "POST", f"/api/{resource}/{node_id}/move", json=target, expected=status
        )
        self.assertTrue(response.json()["error"])
        self.assert_tree(before)


class ProjectTreeTests(TreeCase):
    def setUp(self):
        super().setUp()
        self.root = self.create("project-groups", fixtures.project_group_payload("Разработка"))
        self.nested = self.create(
            "project-groups", fixtures.project_group_payload("Макеты", parent_id=self.root)
        )
        self.other = self.create("project-groups", fixtures.project_group_payload("Архив"))
        self.project = self.create("projects", fixtures.project_payload(group_id=self.nested))
        self.create("projects", fixtures.project_payload("Проект Б", group_id=self.other))

    def test_group_and_project_moves(self):
        self.rename("project-groups", self.nested, name="Образцы")
        self.rename("projects", self.project, name="Модуль А", description="Новая серия")

        expected = self.snapshot()
        for parent_id in (self.other, None):
            result = self.client.request(
                "POST", f"/api/project-groups/{self.nested}/move", json={"parent_id": parent_id}
            ).json()
            self.assertEqual(result, {"id": self.nested, "parent_id": parent_id})
            expected["project_groups"][self.nested]["parent_id"] = parent_id
            self.assert_tree(expected)

        for group_id in (self.root, None):
            result = self.client.request(
                "POST", f"/api/projects/{self.project}/move", json={"group_id": group_id}
            ).json()
            self.assertEqual(result, {"id": self.project, "group_id": group_id})
            expected["projects"][self.project]["group_id"] = group_id
            self.assert_tree(expected)

    def test_group_cycle(self):
        self.reject_move("project-groups", self.root, {"parent_id": self.nested}, 400)

    def test_group_name_conflict(self):
        self.create("project-groups", fixtures.project_group_payload("Макеты", parent_id=self.other))
        self.reject_move("project-groups", self.nested, {"parent_id": self.other}, 409)


class FolderTreeTests(TreeCase):
    def setUp(self):
        super().setUp()
        self.source = self.create("projects", fixtures.project_payload())
        self.target = self.create("projects", fixtures.project_payload("Проект Б"))
        self.parent = self.create("folders", fixtures.folder_payload(self.source, "Узел"))
        self.child = self.create(
            "folders", fixtures.folder_payload(self.source, "Детали", folder_id=self.parent)
        )
        self.destination = self.create("folders", fixtures.folder_payload(self.target, "Приёмка"))
        self.location = {"project_id": self.target, "folder_id": self.destination}
        self.item = self.add_item(self.child)
        self.attachment = self.add_attachment(self.source, self.child)

    def add_item(self, folder_id, variant=1):
        payload = fixtures.item_payload(self.source, folder_id=folder_id, execution="А1")
        item = self.client.request("POST", "/api/items", json=payload).json()
        item_id = item["id"]
        self.assertEqual(item["project_id"], self.source)
        self.assertEqual(item["folder_id"], folder_id)
        self.assertEqual(item["designation"], f"МКИА.{payload['category']}.{item['serial']:03d}-А1")
        path = f"/api/items/{item_id}"
        card = self.client.request("GET", path).json()
        self.assertEqual(card["item"], item)
        self.assertEqual(card["versions"], [])

        for number in (1, 2):
            content = fixtures.pdf_bytes(10 * variant + number)
            upload = self.client.request(
                "POST", f"{path}/versions", fields=fixtures.version_payload(number),
                file=(f"sample-{number}.pdf", content),
            ).json()
            self.assertEqual(upload["version"], number)
            card = self.client.request("GET", path).json()
            self.assertEqual(card["item"], item)
            self.assertCountEqual([v["version"] for v in card["versions"]], range(1, number + 1))
            version = next(v for v in card["versions"] if v["version"] == number)
            self.assertEqual(version["id"], upload["id"])
            self.assertEqual(version["item_id"], item_id)
            self.assertEqual(version["filename"], upload["filename"])
            self.save_download(f"/api/download/{version['id']}", content)
        return item_id

    def add_attachment(self, project_id, folder_id, variant=1):
        fields = fixtures.attachment_payload(project_id, folder_id=folder_id)
        content = fixtures.attachment_bytes(variant)
        attachment = self.client.request(
            "POST", "/api/attachments", fields=fields, file=("note.txt", content)
        ).json()
        attachment_id = attachment["id"]
        self.assertEqual(attachment["project_id"], project_id)
        self.assertEqual(attachment["folder_id"], folder_id)
        self.assertEqual(attachment["filename"], fields["name"] + ".txt")
        self.assertEqual(self.state()["attachments"][attachment_id], attachment)
        self.save_download(f"/api/attachment-download/{attachment_id}", content)
        return attachment_id

    def save_download(self, path, content):
        self.assertNotIn(path, self.downloads)
        data = self.client.request("GET", path).body
        self.assertTrue(data == content, f"Не совпали байты {path}")
        self.downloads[path] = data

    def expect_item_at_destination(self, expected, folder_id):
        item = expected["items"][self.item]
        item.update(
            project_id=self.target,
            project_name=expected["projects"][self.target]["name"],
            folder_id=folder_id,
        )

    def test_folder_subtree_move(self):
        sibling = self.create("folders", fixtures.folder_payload(self.source, "Соседняя ветка"))
        self.add_item(sibling, variant=2)
        self.add_attachment(self.source, sibling, variant=2)
        self.rename("folders", self.child, name="Комплект")

        expected = self.snapshot()
        moved = self.client.request(
            "POST", f"/api/folders/{self.parent}/move", json=self.location
        ).json()
        parent = expected["folders"][self.parent]
        parent.update(project_id=self.target, parent_id=self.destination)
        self.assertEqual(moved, parent)
        expected["folders"][self.child]["project_id"] = self.target
        self.expect_item_at_destination(expected, self.child)
        expected["attachments"][self.attachment]["project_id"] = self.target
        self.assert_tree(expected)

    def test_item_move(self):
        expected = self.snapshot()
        moved = self.client.request("POST", f"/api/items/{self.item}/move", json=self.location).json()
        self.expect_item_at_destination(expected, self.destination)
        for key in ("id", "designation", "project_id", "folder_id", "project_name"):
            self.assertEqual(moved[key], expected["items"][self.item][key], key)
        self.assert_tree(expected)

    def test_attachment_move(self):
        expected = self.snapshot()
        moved = self.client.request(
            "POST", f"/api/attachments/{self.attachment}/move", json=self.location
        ).json()
        attachment = expected["attachments"][self.attachment]
        attachment.update(self.location)
        self.assertEqual(moved, attachment)
        self.assert_tree(expected)

    def test_folder_cycle(self):
        target = {"project_id": self.source, "folder_id": self.child}
        self.reject_move("folders", self.parent, target, 400)

    def test_create_with_foreign_parent(self):
        before = self.snapshot()
        payload = fixtures.folder_payload(self.source, "Новая папка", folder_id=self.destination)
        response = self.client.request("POST", "/api/folders", json=payload, expected=400)
        self.assertTrue(response.json()["error"])
        self.assert_tree(before)

    def test_move_to_foreign_parent(self):
        target = {"project_id": self.source, "folder_id": self.destination}
        self.reject_move("folders", self.child, target, 400)

    def test_folder_name_conflict(self):
        self.create("folders", fixtures.folder_payload(self.target, "Узел", folder_id=self.destination))
        self.reject_move("folders", self.parent, self.location, 409)

    def test_attachment_name_conflict(self):
        self.add_attachment(self.target, self.destination, variant=2)
        self.reject_move("attachments", self.attachment, self.location, 409)
