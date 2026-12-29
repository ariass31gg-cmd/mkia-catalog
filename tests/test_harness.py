"""Проверки изоляции, транспорта и завершения HTTP-стенда."""

import multiprocessing
import socket
import threading
import unittest
from multiprocessing.connection import wait
from time import monotonic
from unittest.mock import patch

from tests import fixtures, support
from tests.support import CatalogTestCase, running_server


# Цели spawn должны импортироваться по имени и при запуске через discover.
def _exit_before_ready(root, control, initialize_twice):
    raise SystemExit(17)


def _no_ready_signal(root, control, initialize_twice):
    wait([control], timeout=30)


def _unresponsive_server(root, control, initialize_twice):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        control.send(("ready", listener.getsockname()[1]))
        threading.Event().wait(30)


class HarnessTests(unittest.TestCase):
    def assert_cleaned(self, client):
        self.assertNotIn(client.pid, [child.pid for child in multiprocessing.active_children()])
        for suffix in ("", "-wal", "-shm"):
            self.assertFalse((client.root / "data" / f"catalog.sqlite3{suffix}").exists())
        self.assertFalse(client.root.exists())

    def test_clean_start_and_cleanup(self):
        with running_server() as client:
            self.assertTrue((client.root / "ESKD.csv").is_file())
            self.assertTrue((client.root / "data/catalog.sqlite3").is_file())
            self.assertTrue((client.root / "data/temp").is_dir())
            response = client.request("GET", "/api/state")
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), "application/json")
            self.assertEqual(
                response.json(),
                {
                    "projects": [], "project_groups": [], "folders": [], "items": [],
                    "attachments": [], "category_count": fixtures.CATEGORY_COUNT,
                },
            )
        self.assert_cleaned(client)

    def test_initialize_twice(self):
        with running_server(initialize_twice=True) as client:
            state = client.request("GET", "/api/state").json()
            self.assertEqual(state["category_count"], fixtures.CATEGORY_COUNT)
            rows = client.request("GET", "/api/categories", query={"q": fixtures.CATEGORY_PATH[0]}).json()
            self.assertCountEqual([row["code"] for row in rows], fixtures.CATEGORY_CODES)

    def test_independent_servers(self):
        with running_server() as first, running_server() as second:
            self.assertNotEqual(first.root, second.root)
            self.assertNotEqual(first.pid, second.pid)
            self.assertNotEqual(first.port, second.port)
            project = fixtures.project_payload()
            created = first.request("POST", "/api/projects", json=project).json()
            before = first.request("GET", "/api/state").json()
            self.assertEqual(before["projects"][0]["id"], created["id"])
            self.assertEqual(before["projects"][0]["name"], project["name"])
            self.assertEqual(second.request("GET", "/api/state").json()["projects"], [])

            conflict = first.request("POST", "/api/projects", json=project, expected=409)
            self.assertTrue(conflict.json()["error"])
            self.assertEqual(first.request("GET", "/api/state").json(), before)
            other = fixtures.project_payload("Пробный проект Б")
            second.request("POST", "/api/projects", json=other)
            projects = second.request("GET", "/api/state").json()["projects"]
            self.assertEqual([p["name"] for p in projects], [other["name"]])
            self.assertEqual(first.request("GET", "/api/state").json(), before)
        self.assert_cleaned(first)
        self.assert_cleaned(second)

    def test_multipart_and_range(self):
        client = self.enterContext(running_server())
        project = client.request("POST", "/api/projects", json=fixtures.project_payload()).json()
        self.assertEqual(client.request("GET", "/api/state").json()["projects"][0]["id"], project["id"])
        content = fixtures.pdf_bytes()
        uploaded = client.request(
            "POST", "/api/attachments", fields=fixtures.attachment_payload(project["id"]),
            file=("Проба.pdf", content),
        ).json()
        self.assertEqual(uploaded["original_name"], "Проба.pdf")
        self.assertEqual(client.request("GET", "/api/state").json()["attachments"], [uploaded])
        path = f'/api/attachment-preview/{uploaded["id"]}'
        self.assertTrue(client.request("GET", path).body == content, "Байты файла не совпали")
        part = client.request("GET", path, headers={"Range": "bytes=0-4"}, expected=206)
        self.assertEqual(part.headers["content-range"], f"bytes 0-4/{len(content)}")
        self.assertTrue(part.body == content[:5], "Байты диапазона не совпали")
        empty = client.request("GET", path, headers={"Range": f"bytes={len(content)}-"}, expected=416)
        self.assertEqual(empty.headers["Content-Range"], f"bytes */{len(content)}")
        self.assertEqual(len(empty.body), 0)
        self.assertIsNone(empty.json())

    def test_cleanup_on_exception(self):
        with self.assertRaisesRegex(AssertionError, "ожидался HTTP 404, получен 200"):
            with running_server() as client:
                client.request("GET", "/api/state", expected=404)
        self.assert_cleaned(client)

    def test_cleanup_after_failed_setup(self):
        class BrokenSetup(CatalogTestCase):
            def setUp(self):
                super().setUp()
                raise RuntimeError("Сбой setUp")

            def runTest(self):
                self.fail("Тест не должен запускаться")

        case = BrokenSetup()
        result = case.run()
        self.assertEqual(len(result.errors), 1)
        self.assertIn("Сбой setUp", result.errors[0][1])
        self.assert_cleaned(case.client)

    def test_initialization_error(self):
        with patch.object(support, "write_eskd_csv") as write_csv:
            with self.assertRaisesRegex(RuntimeError, "FileNotFoundError.*ESKD.csv"):
                with running_server():
                    self.fail("Сервер запустился без справочника")
            self.assertFalse(write_csv.call_args.args[0].parent.exists())

    def test_exit_before_ready(self):
        with patch.object(support, "_serve", _exit_before_ready):
            with self.assertRaisesRegex(RuntimeError, "до готовности, код 17"):
                with running_server():
                    self.fail("Процесс завершился без сигнала готовности")

    def test_exit_after_ready(self):
        with self.assertRaisesRegex(RuntimeError, "завершился с кодом"):
            with running_server() as client:
                child = next(p for p in multiprocessing.active_children() if p.pid == client.pid)
                child.terminate()
                child.join(support.STOP_TIMEOUT)
        self.assert_cleaned(client)

    def test_startup_timeout(self):
        with patch.object(support, "_serve", _no_ready_signal), patch.object(support, "START_TIMEOUT", 0.2):
            start = monotonic()
            with self.assertRaisesRegex(TimeoutError, "не подтвердил готовность"):
                with running_server():
                    self.fail("Нет сигнала готовности")
            self.assertLess(monotonic() - start, 10)

    def test_request_and_shutdown_timeouts(self):
        self.enterContext(patch.object(support, "_serve", _unresponsive_server))
        self.enterContext(patch.object(support, "REQUEST_TIMEOUT", 0.2))
        self.enterContext(patch.object(support, "STOP_TIMEOUT", 1))
        request_error = ""
        with self.assertRaisesRegex(TimeoutError, "завершён принудительно"):
            with running_server() as client:
                start = monotonic()
                try:
                    client.request("GET", "/api/state")
                except TimeoutError as exc:
                    request_error = str(exc)
        self.assertLess(monotonic() - start, 10)
        self.assertIn("GET /api/state", request_error)
        self.assert_cleaned(client)
