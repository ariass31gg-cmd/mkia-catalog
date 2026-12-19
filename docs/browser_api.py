import io
from email.message import Message
from pathlib import Path
import tempfile
import server

server.DB_PATH = Path('/catalog/data/catalog.sqlite3')
temp = server.DB_PATH.parent / 'temp'
temp.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(temp)
server.initialize()

class BrowserRequest(server.Handler):
    def __init__(self, path, headers, body):
        self.path = path
        self.headers = Message()
        for key, value in headers:
            self.headers[key] = value
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status = 500
        self.response_headers = []
    def send_response(self, status, message=None):
        self.status = status
    def send_header(self, key, value):
        self.response_headers.append((key, value))
    def end_headers(self):
        pass

def request(path, method, headers, body):
    handler = BrowserRequest(path, headers.to_py(), body.to_py())
    handler.dispatch(method)
    return handler.status, handler.response_headers, handler.wfile.getvalue()
