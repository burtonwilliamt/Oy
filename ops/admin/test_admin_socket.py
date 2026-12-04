"""The hub's local admin socket (YO_ADMIN_SOCKET, issue #20): with YO_HUB_SOCKET set, the admin routes go through it
and need no YO_ADMIN_TOKEN; without, the token as before."""
from http.server import BaseHTTPRequestHandler
import os
import socketserver
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_help import load


class FakeHub(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        FakeHub.seen.append((self.path, self.headers.get("Yo-Admin-Token")))
        body = b'[{"name":"Support"}]' if self.path.startswith("/v1/admin/reserved") else b'data: {"k":"yo"}\n\n'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class UnixHub(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("local", 0)


class AdminSocketTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, {"ADMIN_USER": "test", "ADMIN_PASSWORD_HASH": "unused", "ADMIN_SESSION_KEY": "00",
                                     "ACCESS_TEAM": "invalid", "ACCESS_AUD": "test",
                                     "STATE_DIRECTORY": tempfile.gettempdir()}):
            self.admin = load("admin")
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "admin.sock")
        self.hub = UnixHub(self.path, FakeHub)
        self.addCleanup(self.hub.server_close)
        self.addCleanup(self.hub.shutdown)
        threading.Thread(target=self.hub.serve_forever, daemon=True).start()
        FakeHub.seen.clear()

    def test_through_the_socket_without_a_token(self):
        admin = self.admin
        with patch.object(admin, "ADMIN_TOKEN", ""), patch.dict(admin.HUB_SOCKETS, {"live": self.path}):
            self.assertEqual(admin.reserved_request("live"), [{"name": "Support"}])
            stream = admin.live_stream("live")
            self.assertEqual(stream.readline(), b'data: {"k":"yo"}\n')
        self.assertEqual(FakeHub.seen, [("/v1/admin/reserved", None), ("/v1/admin/live", None)])

    def test_without_a_socket_the_token_is_still_needed(self):
        admin = self.admin
        with patch.object(admin, "ADMIN_TOKEN", ""), patch.dict(admin.HUB_SOCKETS, {"live": "", "dev": ""}):
            with self.assertRaises(ValueError):
                admin.reserved_request("dev")
        with patch.object(admin, "ADMIN_TOKEN", "secret"), patch.dict(admin.HUB_SOCKETS, {"dev": ""}):
            self.assertEqual(admin.admin_headers("dev", Accept="x"), {"Yo-Admin-Token": "secret", "Accept": "x"})


if __name__ == "__main__":
    unittest.main()
