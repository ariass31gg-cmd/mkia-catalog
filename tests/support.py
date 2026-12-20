"""Изолированный HTTP-стенд для локального каталога.

Пример для unittest discover из корня и для импорта модуля как tests.test_example

    from tests.fixtures import project_payload
    from tests.support import CatalogTestCase

    class ProjectTests(CatalogTestCase):
        def test_create(self):
            payload = project_payload()
            created = self.client.request("POST", "/api/projects", json=payload)
            state = self.client.request("GET", "/api/state").json()
            self.assertEqual(state["projects"][0]["id"], created.json()["id"])
            self.assertEqual(state["projects"][0]["name"], payload["name"])
"""

import multiprocessing
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager, redirect_stdout, suppress
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException, HTTPMessage
from http.server import ThreadingHTTPServer
from json import dumps, loads
from multiprocessing.connection import wait
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

from tests.fixtures import write_eskd_csv


START_TIMEOUT = 15
REQUEST_TIMEOUT = 10
STOP_TIMEOUT = 5
_DB = Path("data/catalog.sqlite3")


def _shutdown_on_disconnect(control, httpd):
    # Родитель закрывает канал и при штатном выходе, и при исключении.
    wait([control])
    httpd.shutdown()


def _serve(root, control, initialize_twice):
    # При истечении времени запуска родитель может закрыть канал до отправки.
    with control, redirect_stdout(None), suppress(BrokenPipeError, ConnectionResetError):
        try:
            import server

            server.ROOT = root
            server.DB_PATH = root / _DB
            uploads = server.DB_PATH.parent / "temp"
            uploads.mkdir(parents=True)
            tempfile.tempdir = str(uploads)
            server.initialize()
            if initialize_twice:
                server.initialize()
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        except Exception as exc:
            control.send(("error", f"{type(exc).__name__}: {exc}"))
            return

        with httpd:  # server_close после выхода из serve_forever
            watcher = threading.Thread(target=_shutdown_on_disconnect, args=(control, httpd), daemon=True)
            watcher.start()
            control.send(("ready", httpd.server_address[1]))
            httpd.serve_forever(poll_interval=0.05)
            watcher.join(STOP_TIMEOUT)


def _wait_for_port(control, process):
    if not wait([control, process.sentinel], timeout=START_TIMEOUT):
        raise TimeoutError(f"Сервер не подтвердил готовность за {START_TIMEOUT} с")
    try:
        status, value = control.recv()
    except (EOFError, OSError) as exc:
        process.join(STOP_TIMEOUT)
        raise RuntimeError(f"Сервер завершился до готовности, код {process.exitcode}") from exc
    if status != "ready":
        raise RuntimeError(f"Ошибка запуска сервера: {value}")
    return value


def _stop(process, control, ready):
    exited_early = process.exitcode is not None
    control.close()
    process.join(STOP_TIMEOUT)
    if not process.is_alive():
        if ready and (exited_early or process.exitcode != 0):
            raise RuntimeError(f"Сервер завершился с кодом {process.exitcode}")
        return

    for stop in (process.terminate, process.kill):
        stop()
        process.join(STOP_TIMEOUT)
        if not process.is_alive():
            if ready:
                raise TimeoutError(f"Сервер не остановился за {STOP_TIMEOUT} с, завершён принудительно")
            return
    raise RuntimeError(f"Не удалось завершить процесс сервера {process.pid}")


@contextmanager
def running_server(*, initialize_twice=False):
    """Запустить отдельный экземпляр и вернуть клиент до выхода из with."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    with parent, child:
        # Удалять дерево можно только после выхода процесса, в том числе на Windows.
        directory = tempfile.TemporaryDirectory(prefix="latena-", delete=False)
        root = Path(directory.name)
        process = ctx.Process(target=_serve, args=(root, child, initialize_twice))
        try:
            write_eskd_csv(root / "ESKD.csv")
            process.start()
            child.close()
            port = None
            try:
                port = _wait_for_port(parent, process)
                yield Client(port, root, process.pid)
            finally:
                _stop(process, parent, ready=port is not None)
        finally:
            if not process.is_alive():
                process.close()
                directory.cleanup()


def _multipart(fields, file):
    boundary = uuid4().hex
    parts = []
    for key, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        )
    if file is not None:
        filename, content = file
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n'.encode()
        )
        parts.extend((content, b"\r\n"))
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


@dataclass(frozen=True)
class Response:
    """HTTP-статус, заголовки без учёта регистра и исходные байты ответа."""

    status: int
    headers: HTTPMessage
    body: bytes = field(repr=False)

    def json(self):
        """Разобрать JSON. Для пустого тела (в том числе 416) вернуть None."""
        return loads(self.body) if self.body else None


@dataclass(frozen=True)
class Client:
    port: int
    root: Path
    pid: int

    def request(
        self, method, path, *, query=None, json=None, fields=None, file=None, headers=None, expected=None
    ) -> Response:
        """Проверить статус (по умолчанию 201 для POST, иначе 200).

        Путь включает /api/. Для multipart передать словарь fields и пару
        file=(имя, байты). Диапазон задаётся через headers={"Range": "bytes=0-4"}.
        """
        method = method.upper()
        if expected is None:
            expected = 201 if method == "POST" else 200
        url = path
        if query:
            url += ("&" if "?" in path else "?") + urlencode(query, doseq=True)
        headers = dict(headers or {})
        body = None
        if fields is not None or file is not None:
            if json is not None:
                raise ValueError("JSON и multipart нельзя отправить одновременно")
            body, headers["Content-Type"] = _multipart(fields or {}, file)
        elif json is not None:
            body = dumps(json, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"

        try:
            with closing(HTTPConnection("127.0.0.1", self.port, timeout=REQUEST_TIMEOUT)) as conn:
                conn.request(method, url, body=body, headers=headers)
                with conn.getresponse() as response:
                    if response.status != expected:
                        raise AssertionError(
                            f"{method} {path}: ожидался HTTP {expected}, получен {response.status}"
                        )
                    return Response(response.status, response.headers, response.read())
        except TimeoutError as exc:
            raise TimeoutError(f"{method} {path}: превышено время запроса ({REQUEST_TIMEOUT} с)") from exc
        except (OSError, HTTPException) as exc:
            raise RuntimeError(f"{method} {path}: ошибка соединения с сервером {self.pid}") from exc


class CatalogTestCase(unittest.TestCase):
    """Новый клиент на каждый тест. Очистка выполняется и при сбое setUp."""

    def setUp(self):
        super().setUp()
        self.client = self.enterContext(running_server())
