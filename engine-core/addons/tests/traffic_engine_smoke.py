"""Run the traffic compatibility scenario over loopback with source or packaged engine."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

ENGINE = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"


class Echo(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append((self.path, body))
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def engine_command(port):
    addons = ENGINE / "addons"
    if os.environ.get("RELAYCRAFT_TEST_PACKAGED") == "1":
        addons = ENGINE.parent / "src-tauri/resources/addons"
        binary = {"darwin": "engine/engine", "win32": "engine.exe"}.get(sys.platform, "engine")
        command = [str(ENGINE / "dist" / binary)]
    else:
        command = [sys.executable, str(ENGINE / "mitmdump_wrapper.py")]
    return command + [
        "--listen-host", HOST, "--listen-port", str(port),
        "-s", str(addons / "entry.py"), "-s", str(addons / "anchor.py"),
    ]


class TrafficEngineSmoke(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="relaycraft-smoke-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.server = ThreadingHTTPServer((HOST, 0), Echo)
        self.server.received = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://{HOST}:{self.server.server_port}"
        self.client = requests.Session()
        self.client.trust_env = False
        self.addCleanup(self.client.close)
        self.rules = self.root / "rules"
        self.rules.mkdir()
        for route, action in (
            ("local", {"type": "map_local", "source": "manual", "content": "local-only"}),
            ("remote", {"type": "map_remote", "targetUrl": self.origin + "/mapped", "preservePath": False}),
            ("rewrite", {"type": "rewrite_body", "target": "response", "set": {"content": "changed"}}),
        ):
            rule = {
                "id": route, "name": route, "execution": {"enabled": True},
                "match": {"request": [{"type": "url", "matchType": "exact", "value": self.origin + "/" + route}]},
                "actions": [action],
            }
            (self.rules / f"{route}.yaml").write_text(json.dumps({"rule": rule}), encoding="utf-8")

    @contextmanager
    def engine(self):
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            port = sock.getsockname()[1]
        self.proxy = f"http://{HOST}:{port}"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("RELAYCRAFT_", "MITMPROXY_"))}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), RELAYCRAFT_DATA_DIR=str(self.root),
                   RELAYCRAFT_RULES_DIR=str(self.rules), MITMPROXY_CONFDIR=str(self.root / "certs"))
        with (self.root / "engine.log").open("w+b") as log:
            proc = subprocess.Popen(engine_command(port), env=env, cwd=self.root, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 90
                while proc.poll() is None and time.monotonic() < deadline:
                    try:
                        self.api("sessions")
                        break
                    except requests.ConnectionError:
                        time.sleep(0.1)
                else:
                    self.fail(f"Engine did not start (exit {proc.poll()})")
                yield
            except Exception:
                log.seek(0)
                print(log.read()[-3000:].decode(errors="replace"), file=sys.stderr)
                raise
            finally:
                if proc.poll() is None:
                    if sys.platform == "win32":
                        # The Windows one-file bundle starts a child process.
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False)
                    else:
                        proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()

    def api(self, path, data=None):
        response = self.client.request(
            "GET" if data is None else "POST", f"{self.proxy}/_relay/{path}",
            json=data, timeout=10, allow_redirects=False,
        )
        self.assertEqual(response.status_code, 200, response.text[:300])
        return None if response.content == b"OK" else response.json()

    def send(self, path, body):
        with requests.Session() as client:
            client.trust_env = False
            response = client.post(
                self.origin + path, proxies={"http": self.proxy}, data=body,
                headers={"Content-Type": "text/plain", "X-Smoke": "traffic-probe"},
                timeout=25, allow_redirects=False,
            )
            return response.status_code, response.content

    def paused(self, phase):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            for row in self.api("poll?since=0")["indices"]:
                if row["isIntercepted"]:
                    detail = self.api("detail?id=" + row["id"])
                    if detail["_rc"]["intercept"]["phase"] == phase:
                        return row["id"]
            time.sleep(0.05)
        self.fail(f"No {phase} breakpoint")

    def test_history_while_capturing(self):
        with self.engine():
            history = self.api("session/new", {})["id"]
            self.api("traffic_active", {"active": True})
            self.assertEqual(self.send("/local", b"original"), (200, b"local-only"))
            self.assertEqual(self.send("/remote", b"forward"), (200, b"forward"))
            self.assertEqual(self.send("/rewrite", b"original"), (200, b"changed"))
            self.assertEqual(self.server.received, [("/mapped", b"forward"), ("/rewrite", b"original")])
            old = self.api("session/indices?session_id=" + history)["indices"]
            self.assertEqual(len(old), 3)
            active = self.api("session/new", {})["id"]
            self.api("breakpoints", {"action": "add", "rule": {
                "pattern": "/pause", "breakOnRequest": True, "breakOnResponse": True,
            }})
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.send, "/pause", b"original")
                key = self.paused("request")
                snapshot = self.api("session/indices?session_id=" + history)
                self.assertEqual(snapshot, {"indices": old, "is_active": False})
                self.assertFalse(future.done())
                self.api("resume", {"id": key, "modifications": {"requestBody": "to-origin"}})
                self.assertEqual(self.paused("response"), key)
                self.assertEqual(self.server.received[-1], ("/pause", b"to-origin"))
                self.api("resume", {"id": key, "modifications": {"responseBody": "to-client", "statusCode": 201}})
                self.assertEqual(future.result(timeout=8), (201, b"to-client"))

            # Requests used by the plugin bridge and MCP do not send a cursor ID.
            for suffix in ("", "&session_id=" + active):
                poll = self.api("poll?since=0" + suffix)
                self.assertEqual(poll["writing_session_id"], active)
                self.assertEqual([row["id"] for row in poll["indices"]], [key])
                row = poll["indices"][0]
                self.assertEqual((row["method"], row["host"], row["status"]), ("POST", HOST, 201))
                self.assertFalse(row["isIntercepted"])
            for kind, needle in (("url", "/pause"), ("header", "traffic-probe"),
                                 ("request", "to-origin"), ("response", "to-client")):
                result = self.api("search", {"type": kind, "keyword": needle,
                                             "session_id": active, "case_sensitive": False})
                self.assertEqual(result["matches"], [key])
                self.assertEqual(result["scanned"], 1)
            detail = self.api("detail?id=" + key)
            self.assertEqual(detail["request"]["postData"]["text"], "to-origin")
            self.assertEqual(detail["response"]["content"]["text"], "to-client")

        with self.engine():
            self.assertEqual(self.api("detail?id=" + key), detail)
            self.assertEqual(self.api("session/indices?session_id=" + history)["indices"], old)


if __name__ == "__main__":
    unittest.main()
