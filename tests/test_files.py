"""Загрузка и выдача исходных байтов через HTTP в локальном прототипе."""

from urllib.parse import quote

from tests import fixtures
from tests.support import CatalogTestCase


class FileTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        project = fixtures.project_payload()
        self.project_id = self.client.request("POST", "/api/projects", json=project).json()["id"]
        projects = self.state()["projects"]
        self.assertEqual([(p["id"], p["name"]) for p in projects], [(self.project_id, project["name"])])

        payload = fixtures.item_payload(self.project_id)
        item = self.client.request("POST", "/api/items", json=payload).json()
        self.item_path = f"/api/items/{item['id']}"
        self.version_path = f"{self.item_path}/versions"
        self.assertEqual(self.card()["item"], item)
        self.assertEqual(item["project_id"], self.project_id)
        self.assertEqual(item["name"], payload["name"])
        self.item = item

    def state(self):
        return self.client.request("GET", "/api/state").json()

    def card(self):
        return self.client.request("GET", self.item_path).json()

    def snapshot(self):
        return self.state(), self.card()

    def upload_version(self, extension, content):
        original = f"Исходник.{extension.upper()}"
        fields = fixtures.version_payload()
        result = self.client.request(
            "POST", self.version_path, fields=fields, file=(original, content)
        ).json()
        filename = f"{self.item['designation']}_ЧД_v01.{extension}"
        self.assertEqual(result["filename"], filename)
        self.assertEqual(result["version"], 1)
        expected = {
            **fields, "id": result["id"], "item_id": self.item["id"], "version": 1,
            "original_name": original, "filename": filename, "extension": extension,
            "size": len(content),
        }
        versions = self.card()["versions"]
        self.assertEqual(len(versions), 1)
        self.assertEqual({key: versions[0][key] for key in expected}, expected)
        return versions[0]

    def upload_attachment(self, extension, content):
        original = f"Вложение.{extension.upper()}"
        fields = fixtures.attachment_payload(self.project_id)
        result = self.client.request(
            "POST", "/api/attachments", fields=fields, file=(original, content)
        ).json()
        expected = {
            "project_id": self.project_id, "folder_id": None, "original_name": original,
            "filename": f"{fields['name']}.{extension}", "extension": extension,
            "author": fields["author"], "description": fields["description"], "size": len(content),
        }
        self.assertEqual({key: result[key] for key in expected}, expected)
        self.assertEqual(self.state()["attachments"], [result])
        return result

    def assert_file(self, response, record, content, disposition):
        headers = response.headers
        mime = "application/pdf" if record["extension"] == "pdf" else "application/octet-stream"
        self.assertEqual(headers["Content-Type"], mime)
        self.assertEqual(headers["Content-Length"], str(len(content)))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            headers["Content-Disposition"],
            f"{disposition}; filename*=UTF-8''{quote(record['filename'])}",
        )
        self.assertTrue(response.body == content, f"Неверные байты файла {record['filename']}")

    def assert_download(self, path, record, content):
        for headers in ({}, {"Range": "bytes=0-4"}):
            with self.subTest(download=path, headers=headers):
                response = self.client.request("GET", path, headers=headers)
                self.assert_file(response, record, content, "attachment")
                self.assertNotIn("Content-Range", response.headers)
                self.assertNotIn("Accept-Ranges", response.headers)

    def assert_preview(self, path, record, content):
        before = self.snapshot()
        if record["extension"] == "txt":
            response = self.client.request("GET", path, expected=415)
            self.assertEqual(response.json()["error"], "Предпросмотр этого формата недоступен.")
            self.assertEqual(self.snapshot(), before)
            return

        size = len(content)
        full = self.client.request("GET", path)
        self.assert_file(full, record, content, "inline")
        self.assertEqual(full.headers["Accept-Ranges"], "bytes")
        self.assertNotIn("Content-Range", full.headers)

        for value, start, end in (
            ("bytes=3-12", 3, 12),
            ("bytes=7-", 7, size - 1),
            ("bytes=-11", size - 11, size - 1),
        ):
            with self.subTest(preview=path, range=value):
                part = self.client.request("GET", path, headers={"Range": value}, expected=206)
                self.assert_file(part, record, content[start:end + 1], "inline")
                self.assertEqual(part.headers["Accept-Ranges"], "bytes")
                self.assertEqual(part.headers["Content-Range"], f"bytes {start}-{end}/{size}")

        error = self.client.request("GET", path, headers={"Range": f"bytes={size}-"}, expected=416)
        self.assertEqual(error.headers["Content-Range"], f"bytes */{size}")
        self.assertEqual(error.headers["Content-Length"], "0")
        self.assertNotIn("Accept-Ranges", error.headers)
        self.assertEqual(error.body, b"")
        self.assertEqual(self.snapshot(), before)

    def check_both_routes(self, extension, factory):
        version_bytes = factory(1)
        attachment_bytes = factory(2)
        version = self.upload_version(extension, version_bytes)
        attachment = self.upload_attachment(extension, attachment_bytes)
        for prefix, record, content in (
            ("", version, version_bytes),
            ("attachment-", attachment, attachment_bytes),
        ):
            with self.subTest(filename=record["filename"]):
                self.assert_preview(f"/api/{prefix}preview/{record['id']}", record, content)
                self.assert_download(f"/api/{prefix}download/{record['id']}", record, content)

    def test_pdf(self):
        self.check_both_routes("pdf", fixtures.pdf_bytes)

    def test_stl(self):
        self.check_both_routes("stl", fixtures.stl_bytes)

    def test_plain_file(self):
        self.check_both_routes("txt", fixtures.attachment_bytes)

    def test_rename_attachment(self):
        content = fixtures.attachment_bytes()
        original = self.upload_attachment("txt", content)
        path = f"/api/attachment-download/{original['id']}"
        self.assert_download(path, original, content)
        changes = {"name": "Новая записка", "author": "Другой автор", "description": "Уточнение"}
        renamed = self.client.request(
            "POST", f"/api/attachments/{original['id']}/rename", json=changes
        ).json()
        expected = {
            **original, "filename": "Новая записка.txt",
            "author": changes["author"], "description": changes["description"],
        }
        self.assertEqual(renamed, expected)
        self.assertEqual(self.state()["attachments"], [expected])
        self.assert_download(path, expected, content)

    def assert_rejected(self, path, status, message, **request):
        before = self.snapshot()
        response = self.client.request("POST", path, expected=status, **request)
        self.assertIn(message, response.json()["error"])
        self.assertEqual(self.snapshot(), before)

    def assert_invalid_file(self, file, message):
        for path, fields in (
            (self.version_path, fixtures.version_payload()),
            ("/api/attachments", fixtures.attachment_payload(self.project_id)),
        ):
            with self.subTest(path=path):
                self.assert_rejected(path, 400, message, fields=fields, file=file)

    def test_empty_file(self):
        self.assert_invalid_file(("Пустой.txt", b""), "Файл пуст")

    def test_missing_extension(self):
        self.assert_invalid_file(("Записка", fixtures.attachment_bytes()), "должно быть расширение")

    def test_one_byte_file(self):
        version = self.upload_version("txt", b"a")
        attachment = self.upload_attachment("txt", b"b")
        self.assert_download(f"/api/download/{version['id']}", version, b"a")
        self.assert_download(f"/api/attachment-download/{attachment['id']}", attachment, b"b")

    def test_multipart_length(self):
        # Сервер проверяет объявленную длину всего запроса до чтения тела.
        for path in (self.version_path, "/api/attachments"):
            for length in (0, 201 * 1024 * 1024):
                with self.subTest(path=path, length=length):
                    headers = {
                        "Content-Type": "multipart/form-data; boundary=sample",
                        "Content-Length": str(length),
                    }
                    self.assert_rejected(path, 413, "Максимальный размер", headers=headers)

    def check_invalid_format(self, extension, content):
        self.assert_rejected(
            self.version_path, 400, f"не распознаётся как {extension.upper()}",
            fields=fixtures.version_payload(), file=(f"Вложение.{extension.upper()}", content),
        )
        attachment = self.upload_attachment(extension, content)
        self.assert_download(f"/api/attachment-download/{attachment['id']}", attachment, content)

    def test_invalid_pdf(self):
        self.check_invalid_format("pdf", b"%PDF!" + fixtures.pdf_bytes()[5:])

    def test_invalid_stl(self):
        self.check_invalid_format("stl", fixtures.stl_bytes()[:-1])
