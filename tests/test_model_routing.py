"""Send real inference requests to stand-in Ollama servers on local TCP and Unix sockets."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Thread
from unittest.mock import patch
import json
import os
import socketserver
import tempfile
import unittest

from fastapi.testclient import TestClient


class OllamaHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.requestline, payload))
        body = json.dumps({"message": {"content": '{"urgency_level": 2}'}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@contextmanager
def running(server):
    with server:
        server.calls = []
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


class ModelRouting(unittest.TestCase):
    def triage_client(self, url, socket_path=""):
        # Each test loads a fresh service with the same environment Compose supplies at startup.
        self.enterContext(patch.dict(os.environ, {
            "OLLAMA_URL": url, "OLLAMA_SOCKET": socket_path, "MODEL": "test-compass-model",
            "COMPASS_TRIAGE_TIMEOUT_SECONDS": "2",
        }))
        spec = spec_from_file_location("routing_service", Path(__file__).resolve().parents[1] / "app.py")
        service = module_from_spec(spec)
        spec.loader.exec_module(service)
        self.addCleanup(service.index.close)
        return self.enterContext(TestClient(service.app))

    def check_suggestion(self, client, server):
        message = "Где узнать часы работы?"
        response = client.post("/triage", json={"message": message})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual((result["status"], result["urgency_level"]), ("model_suggestion", 2))
        (request_line, payload), = server.calls
        self.assertEqual(request_line.split()[:2], ["POST", "/api/chat"])
        self.assertEqual(payload["model"], "test-compass-model")
        self.assertEqual(json.loads(payload["messages"][-1]["content"])["first_message"], message)

    def test_alternate_tcp_url_and_disconnected_model(self):
        with running(HTTPServer(("127.0.0.1", 0), OllamaHandler)) as server:
            client = self.triage_client(f"http://127.0.0.1:{server.server_port}/")
            self.check_suggestion(client, server)

        result = client.post("/triage", json={"message": "Как стать волонтёром?"}).json()
        self.assertEqual((result["status"], result["urgency_level"]), ("model_unavailable", None))
        self.assertTrue(result["requires_human_review"])

    @unittest.skipUnless(hasattr(socketserver, "UnixStreamServer"), "Unix sockets required")
    def test_forwarded_unix_socket(self):
        with tempfile.TemporaryDirectory() as directory:
            address = str(Path(directory) / "ollama.sock")
            with running(socketserver.UnixStreamServer(address, OllamaHandler)) as server:
                client = self.triage_client("http://127.0.0.1:1", address)
                self.check_suggestion(client, server)
