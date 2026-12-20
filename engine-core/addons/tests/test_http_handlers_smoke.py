import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

# Add parent addon directory to sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
addons_dir = os.path.dirname(current_dir)
sys.path.append(addons_dir)

# Mock mitmproxy modules before importing handlers
from tests import mock_mitmproxy

from core.http_handlers import (
    handle_cert_routes,
    handle_control_routes,
    handle_data_routes,
    handle_import_routes,
    handle_realtime_routes,
)

_ = mock_mitmproxy


class _FakeResponse:
    @staticmethod
    def make(status_code, content, headers):
        return SimpleNamespace(
            status_code=status_code,
            content=content,
            headers=headers,
            reason=b"",
        )


def _safe_json_default(obj):
    return str(obj)


def _make_flow(query=None, content=b"", method="GET"):
    req = SimpleNamespace(
        query=query or {},
        content=content,
        method=method,
        headers={},
    )
    return SimpleNamespace(request=req, response=None)


def _make_monitor():
    monitor = SimpleNamespace()
    monitor.db = MagicMock()
    monitor.logger = MagicMock()
    monitor.debug_mgr = MagicMock()
    return monitor


class TestHttpHandlersSmoke(unittest.TestCase):
    def test_session_indices_are_read_only_and_separate_from_notifications(self):
        monitor = _make_monitor()
        monitor.db._get_session_id.return_value = "live"
        with patch("core.http_handlers.realtime.get_indices", return_value=[{"id": "f1"}]) as read:
            for sid in ("history", "live"):
                flow = _make_flow(query={"session_id": sid})
                handle_realtime_routes(monitor, flow, "relay_session_indices", _FakeResponse, _safe_json_default)
                read.assert_called_with(monitor.db, session_id=sid, latest=sid == "live", limit=5000)
                payload = json.loads(flow.response.content)
                self.assertEqual(payload["indices"][0]["id"], "f1")
                self.assertEqual(payload["is_active"], sid == "live")
                self.assertNotIn("server_ts", payload)
            flow = _make_flow()
            handle_realtime_routes(monitor, flow, "relay_session_indices", _FakeResponse, _safe_json_default)
            self.assertEqual(flow.response.status_code, 400)
            monitor.db.drain_notifications.assert_not_called()

    def test_relay_poll_success_and_exception(self):
        monitor = _make_monitor()
        monitor.db.drain_notifications.return_value = []

        with patch("core.http_handlers.realtime.get_indices", return_value=[{"id": "f1", "msg_ts": 123}]):
            flow = _make_flow(query={"since": "0"})
            handled = handle_realtime_routes(monitor, flow, "relay_poll", _FakeResponse, _safe_json_default)
            self.assertTrue(handled)
            self.assertEqual(flow.response.status_code, 200)
            body = json.loads(flow.response.content.decode("utf-8"))
            self.assertEqual(body["server_ts"], 123)
            self.assertEqual(body["server_id"], "f1")

        with patch("core.http_handlers.realtime.get_indices", side_effect=RuntimeError("db error")):
            flow = _make_flow(query={"since": "0"})
            handle_realtime_routes(monitor, flow, "relay_poll", _FakeResponse, _safe_json_default)
            self.assertEqual(flow.response.status_code, 500)

    def test_relay_poll_passes_cursor_and_preserves_it_on_empty_page(self):
        monitor = _make_monitor()
        monitor.db.drain_notifications.return_value = []

        with patch("core.http_handlers.realtime.get_indices", return_value=[]) as query:
            flow = _make_flow(
                query={
                    "since": "5.5",
                    "since_id": "flow-a",
                    "session_id": "s1",
                    "limit": "2",
                }
            )
            handled = handle_realtime_routes(
                monitor, flow, "relay_poll", _FakeResponse, _safe_json_default
            )
            self.assertTrue(handled)
            self.assertEqual(flow.response.status_code, 200)
            query.assert_called_once_with(
                monitor.db,
                session_id="s1",
                since=5.5,
                limit=2,
                since_id="flow-a",
            )
            body = json.loads(flow.response.content.decode("utf-8"))
            self.assertEqual(body["indices"], [])
            self.assertEqual(body["server_ts"], 5.5)
            self.assertEqual(body["server_id"], "flow-a")
            self.assertEqual(body["notifications"], [])

    def test_relay_poll_without_cursor_keeps_default_contract(self):
        monitor = _make_monitor()
        monitor.db.drain_notifications.return_value = []

        with patch(
            "core.http_handlers.realtime.get_indices",
            return_value=[{"id": "f0", "msg_ts": 0, "hits": []}],
        ) as query:
            flow = _make_flow(query={"since": "0"})
            handle_realtime_routes(
                monitor, flow, "relay_poll", _FakeResponse, _safe_json_default
            )
            query.assert_called_once_with(
                monitor.db,
                session_id=None,
                since=0.0,
                limit=10000,
                since_id=None,
            )
            body = json.loads(flow.response.content.decode("utf-8"))
            self.assertEqual(body["server_ts"], 0)
            self.assertEqual(body["server_id"], "f0")
            self.assertEqual(body["indices"][0]["id"], "f0")

    def test_relay_detail_success_and_exception(self):
        with patch("core.http_handlers.realtime.get_detail", return_value={"id": "f1"}):
            monitor = _make_monitor()
            flow = _make_flow(query={"id": "f1"})
            handle_realtime_routes(monitor, flow, "relay_detail", _FakeResponse, _safe_json_default)
            self.assertEqual(flow.response.status_code, 200)

        with patch("core.http_handlers.realtime.get_detail", side_effect=RuntimeError("detail error")):
            monitor = _make_monitor()
            flow = _make_flow(query={"id": "f1"})
            handle_realtime_routes(monitor, flow, "relay_detail", _FakeResponse, _safe_json_default)
            self.assertEqual(flow.response.status_code, 500)

    def test_relay_search_success_and_exception(self):
        with patch("core.http_handlers.data.search_by_body", return_value={"matches": ["f1"], "scanned": 1}):
            monitor = _make_monitor()
            payload = json.dumps({"keyword": "hello", "type": "response"}).encode("utf-8")
            flow = _make_flow(content=payload, method="POST")
            handled = handle_data_routes(monitor, flow, "relay_search", _FakeResponse, _safe_json_default)
            self.assertTrue(handled)
            self.assertEqual(flow.response.status_code, 200)

        monitor = _make_monitor()
        flow = _make_flow(content=b"{invalid-json", method="POST")
        handle_data_routes(monitor, flow, "relay_search", _FakeResponse, _safe_json_default)
        self.assertEqual(flow.response.status_code, 500)

    def test_relay_session_new_success_and_exception(self):
        monitor = _make_monitor()
        monitor.db.create_new_session_for_app_start.return_value = "s_new"
        flow = _make_flow(content=b"{}", method="POST")
        handle_control_routes(monitor, flow, "relay_session_new", _FakeResponse)
        self.assertEqual(flow.response.status_code, 200)

        monitor = _make_monitor()
        monitor.db.create_new_session_for_app_start.side_effect = RuntimeError("session new error")
        flow = _make_flow(content=b"{}", method="POST")
        handle_control_routes(monitor, flow, "relay_session_new", _FakeResponse)
        self.assertEqual(flow.response.status_code, 500)

    def test_relay_session_activate_success_and_exception(self):
        with patch("core.http_handlers.control.switch_session", return_value=True):
            monitor = _make_monitor()
            flow = _make_flow(content=json.dumps({"id": "s1"}).encode("utf-8"), method="POST")
            handle_control_routes(monitor, flow, "relay_session_activate", _FakeResponse)
            self.assertEqual(flow.response.status_code, 200)

        with patch("core.http_handlers.control.switch_session", side_effect=RuntimeError("activate error")):
            monitor = _make_monitor()
            flow = _make_flow(content=json.dumps({"id": "s1"}).encode("utf-8"), method="POST")
            handle_control_routes(monitor, flow, "relay_session_activate", _FakeResponse)
            self.assertEqual(flow.response.status_code, 500)

    def test_relay_session_delete_success_and_exception(self):
        with patch("core.http_handlers.control.delete_session", return_value=True):
            monitor = _make_monitor()
            flow = _make_flow(content=json.dumps({"id": "s1"}).encode("utf-8"), method="POST")
            handle_control_routes(monitor, flow, "relay_session_delete", _FakeResponse)
            self.assertEqual(flow.response.status_code, 200)

        with patch("core.http_handlers.control.delete_session", side_effect=RuntimeError("delete error")):
            monitor = _make_monitor()
            flow = _make_flow(content=json.dumps({"id": "s1"}).encode("utf-8"), method="POST")
            handle_control_routes(monitor, flow, "relay_session_delete", _FakeResponse)
            self.assertEqual(flow.response.status_code, 500)

    def test_relay_session_clear_success_and_exception(self):
        with patch("core.http_handlers.control.get_active_session", return_value={"id": "s_active"}):
            monitor = _make_monitor()
            flow = _make_flow(content=json.dumps({"id": "s_active"}).encode("utf-8"), method="POST")
            handle_control_routes(monitor, flow, "relay_session_clear", _FakeResponse)
            self.assertEqual(flow.response.status_code, 200)

        with patch("core.http_handlers.control.clear_session", side_effect=RuntimeError("clear error")):
            monitor = _make_monitor()
            flow = _make_flow(content=b"", method="POST")
            handle_control_routes(monitor, flow, "relay_session_clear", _FakeResponse)
            self.assertEqual(flow.response.status_code, 500)

    def test_relay_import_session_success_and_exception(self):
        with (
            patch("core.http_handlers.importers.create_session", return_value="s_imported"),
            patch("core.http_handlers.importers.store_flows_batch", return_value=1),
        ):
            monitor = _make_monitor()
            monitor._build_session_indices = MagicMock(return_value=[{"id": "f1"}])
            payload = json.dumps([{"id": "f1", "msg_ts": 1.0}]).encode("utf-8")
            flow = _make_flow(content=payload, method="POST")
            handled = handle_import_routes(monitor, flow, "relay_import_session", _FakeResponse)
            self.assertTrue(handled)
            self.assertEqual(flow.response.status_code, 200)

        with patch("core.http_handlers.importers.create_session", side_effect=RuntimeError("import error")):
            monitor = _make_monitor()
            monitor._build_session_indices = MagicMock(return_value=[])
            payload = json.dumps([{"id": "f1", "msg_ts": 1.0}]).encode("utf-8")
            flow = _make_flow(content=payload, method="POST")
            handle_import_routes(monitor, flow, "relay_import_session", _FakeResponse)
            self.assertEqual(flow.response.status_code, 500)

    def test_relay_file_export_success_and_failure(self):
        for route in ("relay_export_session", "relay_export_har"):
            with self.subTest(route=route):
                monitor = _make_monitor()
                flow = _make_flow(query={"path": "/tmp/test-export", "session_id": "s1"})
                with patch("core.http_handlers.data.export_to_file_iter", return_value=0) as export:
                    handled = handle_data_routes(
                        monitor, flow, route, _FakeResponse, _safe_json_default
                    )
                    self.assertTrue(handled)
                    self.assertEqual(flow.response.status_code, 200)
                    export.assert_called_once()

                flow = _make_flow(query={"path": "/tmp/test-export", "session_id": "s1"})
                with patch(
                    "core.http_handlers.data.export_to_file_iter",
                    side_effect=RuntimeError("export incomplete"),
                ):
                    handle_data_routes(
                        monitor, flow, route, _FakeResponse, _safe_json_default
                    )
                    self.assertEqual(flow.response.status_code, 500)

    def test_relay_memory_export_return_shapes_are_unchanged(self):
        monitor = _make_monitor()
        with patch(
            "core.http_handlers.data.get_all_flows", return_value=[{"id": "f1"}]
        ):
            flow = _make_flow(query={"session_id": "s1"})
            handle_data_routes(
                monitor,
                flow,
                "relay_export_session",
                _FakeResponse,
                _safe_json_default,
            )
            self.assertEqual(json.loads(flow.response.content), [{"id": "f1"}])

            flow = _make_flow(query={"session_id": "s1"})
            handle_data_routes(
                monitor, flow, "relay_export_har", _FakeResponse, _safe_json_default
            )
            body = json.loads(flow.response.content)
            self.assertEqual(body["log"]["entries"], [{"id": "f1"}])

    def test_cert_serve_success_and_exception(self):
        monitor = _make_monitor()
        flow = SimpleNamespace(
            request=SimpleNamespace(path="/cert", host="127.0.0.1", headers={}),
            response=None,
        )
        handled = handle_cert_routes(monitor, flow, "cert_serve", _FakeResponse)
        self.assertTrue(handled)
        self.assertIn(flow.response.status_code, (200, 404))

        monitor = _make_monitor()
        broken_flow = SimpleNamespace(request=None, response=None)
        handle_cert_routes(monitor, broken_flow, "cert_serve", _FakeResponse)
        self.assertEqual(broken_flow.response.status_code, 500)


if __name__ == "__main__":
    unittest.main()
