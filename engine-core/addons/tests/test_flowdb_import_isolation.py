import copy
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

current_dir = os.path.dirname(os.path.abspath(__file__))
addons_dir = os.path.dirname(current_dir)
sys.path.append(addons_dir)

from core.flowdb import flow_repo
from core.flowdb.body_storage import load_body, process_body
from core.flowdb.export import export_to_file_iter
from core.flowdb.flow_repo import get_detail, get_indices, store_flow, store_flows_batch
from core.flowdb.schema import Config, SCHEMA
from core.flowdb.session_repo import create_session, delete_session
from core.http_handlers import handle_import_routes


class _FakeDb:
    def __init__(self, conn, db_path, body_dir):
        self._conn = conn
        self._lock = threading.RLock()
        self._pending_writes = {}
        self.db_path = db_path
        self.body_dir = body_dir
        self.logger = MagicMock()
        self._last_write_ts = time.time()
        self._current_session_id = None

    def _get_conn(self):
        return self._conn

    def _get_session_id(self, session_id=None):
        return session_id or self._current_session_id

    def _execute_with_retry(self, _name, operation, _max_retries=3):
        return operation(self._conn)

    def _process_body(self, flow_id, session_id, body, body_type):
        return process_body(
            body_dir=self.body_dir,
            flow_id=flow_id,
            session_id=session_id,
            body=body,
            body_type=body_type,
            config=Config,
        )

    def _load_body(self, conn, flow_id, session_id, ref, body_type, compressed_bodies=None):
        return load_body(
            conn,
            self.body_dir,
            flow_id,
            session_id,
            ref,
            body_type,
            compressed_bodies,
        )

    def _maybe_cleanup(self):
        pass


class _FakeResponse:
    @staticmethod
    def make(status_code, content, headers):
        return SimpleNamespace(status_code=status_code, content=content, headers=headers)


def _flow(flow_id, text="body"):
    return {
        "id": flow_id,
        "msg_ts": 1700000000.0,
        "startedDateTime": "2023-11-14T22:13:20+00:00",
        "time": 1,
        "request": {
            "method": "GET",
            "url": f"https://example.test/{text}",
            "httpVersion": "HTTP/1.1",
            "_parsedUrl": {"host": "example.test", "path": f"/{text}"},
        },
        "response": {
            "status": 200,
            "content": {"size": len(text), "mimeType": "text/plain", "text": text},
        },
        "_rc": {"hits": []},
    }


class TestFlowDbImportIsolation(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="relaycraft-import-")
        self.addCleanup(self.tmpdir.cleanup)
        self.db_path = os.path.join(self.tmpdir.name, "traffic.db")
        self.body_dir = os.path.join(self.tmpdir.name, "bodies")
        os.makedirs(self.body_dir)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.addCleanup(self.conn.close)
        self.db = _FakeDb(self.conn, self.db_path, self.body_dir)

    def _session(self, name):
        return create_session(self.db, name=name, is_active=False)

    def test_reimport_preserves_original_and_remaps_frame_references(self):
        original_session = self._session("original")
        original = _flow("shared-id", "original")
        original["_rc"]["websocketFrames"] = [
            {"id": "shared-id-0", "flowId": "shared-id", "content": "frame"}
        ]
        original["_rc"]["sseEvents"] = [
            {"flowId": "shared-id", "seq": 1, "data": "event"}
        ]
        self.assertTrue(store_flow(self.db, original, original_session))

        imported_ids = []
        imported_sessions = []
        for index in range(2):
            payload = copy.deepcopy(original)
            payload["response"]["content"]["text"] = f"copy-{index}"
            session_id = self._session(f"copy-{index}")
            self.assertEqual(store_flows_batch(self.db, [payload], session_id), 1)
            self.assertNotEqual(payload["id"], "shared-id")
            self.assertEqual(payload["_rc"]["websocketFrames"][0]["flowId"], payload["id"])
            self.assertEqual(payload["_rc"]["websocketFrames"][0]["id"], f"{payload['id']}-0")
            self.assertEqual(payload["_rc"]["sseEvents"][0]["flowId"], payload["id"])
            self.assertEqual(
                get_detail(self.db, payload["id"])["response"]["content"]["text"],
                f"copy-{index}",
            )
            imported_ids.append(payload["id"])
            imported_sessions.append(session_id)

        self.assertEqual(len(set(imported_ids)), 2)
        self.assertEqual(
            get_detail(self.db, "shared-id")["response"]["content"]["text"], "original"
        )
        self.assertTrue(delete_session(self.db, imported_sessions[0]))
        self.assertIsNone(get_detail(self.db, imported_ids[0]))
        self.assertIsNotNone(get_detail(self.db, imported_ids[1]))
        self.assertIsNotNone(get_detail(self.db, "shared-id"))

    def test_duplicate_ids_within_file_and_across_batches_are_isolated(self):
        session_id = self._session("duplicates")
        flows = [_flow("duplicate", "first"), _flow("duplicate", "second")]

        self.assertEqual(store_flows_batch(self.db, flows, session_id, batch_size=1), 2)
        self.assertEqual(flows[0]["id"], "duplicate")
        self.assertNotEqual(flows[1]["id"], "duplicate")
        self.assertEqual(get_detail(self.db, flows[0]["id"])["response"]["content"]["text"], "first")
        self.assertEqual(get_detail(self.db, flows[1]["id"])["response"]["content"]["text"], "second")
        self.assertEqual(len(get_indices(self.db, session_id=session_id, since=0)), 2)

    def test_concurrent_imports_do_not_replace_original(self):
        original_session = self._session("original")
        store_flow(self.db, _flow("shared-concurrent", "original"), original_session)
        sessions = [self._session("first"), self._session("second")]
        payloads = [
            _flow("shared-concurrent", "first-copy"),
            _flow("shared-concurrent", "second-copy"),
        ]
        barrier = threading.Barrier(3)
        errors = []

        def worker(index):
            try:
                barrier.wait(timeout=5)
                store_flows_batch(self.db, [payloads[index]], sessions[index])
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait(timeout=5)
        for thread in threads:
            thread.join(timeout=5)

        self.assertEqual(errors, [])
        imported_ids = [payload["id"] for payload in payloads]
        self.assertEqual(len(set(imported_ids)), 2)
        self.assertNotIn("shared-concurrent", imported_ids)
        self.assertEqual(
            get_detail(self.db, "shared-concurrent")["response"]["content"]["text"],
            "original",
        )

    def test_failed_batch_rolls_back_without_touching_existing_flow(self):
        original_session = self._session("original")
        store_flow(self.db, _flow("shared-failure", "original"), original_session)
        import_session = self._session("failed-import")
        flows = [_flow("new-before-failure"), _flow("shared-failure", "replacement")]
        original_insert = flow_repo.insert_flow_rows
        calls = 0

        def fail_second_insert(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("injected insert failure")
            return original_insert(*args, **kwargs)

        with patch(
            "core.flowdb.flow_repo.insert_flow_rows",
            side_effect=fail_second_insert,
        ):
            with self.assertRaisesRegex(RuntimeError, "injected insert failure"):
                store_flows_batch(self.db, flows, import_session)

        self.assertIsNone(get_detail(self.db, "new-before-failure"))
        self.assertEqual(
            get_detail(self.db, "shared-failure")["response"]["content"]["text"],
            "original",
        )
        self.assertEqual(len(get_indices(self.db, session_id=import_session, since=0)), 0)

    def test_live_update_keeps_existing_id(self):
        session_id = self._session("live")
        store_flow(self.db, _flow("live-id", "before"), session_id)
        store_flow(self.db, _flow("live-id", "after"), session_id)

        rows = get_indices(self.db, session_id=session_id, since=0)
        self.assertEqual([row["id"] for row in rows], ["live-id"])
        self.assertEqual(get_detail(self.db, "live-id")["response"]["content"]["text"], "after")

    def _import_file(self, path, expected_status="ready"):
        monitor = SimpleNamespace(db=self.db, logger=MagicMock())
        request = SimpleNamespace(method="POST", content=json.dumps({"path": str(path)}).encode())
        flow = SimpleNamespace(request=request, response=None)
        route = "relay_import_har_file" if path.suffix == ".har" else "relay_import_session_file"
        handle_import_routes(monitor, flow, route, _FakeResponse)
        self.assertEqual(flow.response.status_code, 200)
        sid = json.loads(flow.response.content)["session_id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with self.db._lock:
                row = self.conn.execute("SELECT metadata FROM sessions WHERE id = ?", (sid,)).fetchone()
            metadata = json.loads(row["metadata"])
            if metadata.get("status") in ("ready", "error"):
                self.assertEqual(metadata["status"], expected_status, metadata)
                return sid
            time.sleep(0.02)
        self.fail("File import did not finish")

    def test_invalid_archive_is_not_a_successful_empty_import(self):
        for ext, invalid, valid in (
            ("har", {"log": {}}, {"log": {"entries": []}}),
            ("relay", {"flows": {}}, {"flows": []}),
        ):
            with self.subTest(ext=ext):
                path = Path(self.tmpdir.name) / ("input." + ext)
                path.write_text(json.dumps(invalid))
                self._import_file(path, "error")
                path.write_text(json.dumps(valid))
                self._import_file(path)
        path = Path(self.tmpdir.name) / "legacy.relay"
        path.write_text("  []")
        self._import_file(path)

    def test_invalid_in_memory_archive_fails_before_session_creation(self):
        for kind, payload in (("har", {"log": {"entries": {}}}), ("session", {})):
            with self.subTest(kind=kind):
                request = SimpleNamespace(method="POST", content=json.dumps(payload).encode())
                flow = SimpleNamespace(request=request, response=None)
                monitor = MagicMock(db=self.db)
                handle_import_routes(monitor, flow, "relay_import_" + kind, _FakeResponse)
                self.assertEqual(flow.response.status_code, 400)
                self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_portable_archives_round_trip_through_both_formats(self):
        for source in ("traffic.har", "traffic.relay"):
            with self.subTest(source=source):
                path = Path(__file__).parent / "fixtures" / source
                archive = json.loads(path.read_text(encoding="utf-8"))
                expected = archive["flows"] if source.endswith(".relay") else archive["log"]["entries"]
                sid = self._import_file(path)
                for fmt, suffix in (("session", ".relay"), ("har", ".har")):
                    target = Path(self.tmpdir.name) / ("copy" + suffix)
                    flagged = export_to_file_iter(self.db, target, sid, fmt)
                    self.assertEqual(flagged, int(source.endswith(".relay")))
                    copy_id = self._import_file(target)
                    rows = get_indices(self.db, session_id=copy_id, since=0)
                    self.assertEqual(len(rows), len(expected))
                    for row, original in zip(rows, expected):
                        actual = get_detail(self.db, row["id"])
                        for field in ("startedDateTime", "request", "response"):
                            self.assertEqual(actual[field], original[field])
                        self.assertEqual(actual.get("_rc", {}).get("bodyTruncated"),
                                         original.get("_rc", {}).get("bodyTruncated"))

    def test_file_import_waits_for_actual_count_and_isolates_reimport(self):
        store_flow(self.db, _flow("file-shared", "original"), self._session("original"))
        relay_path = os.path.join(self.tmpdir.name, "sample.relay")
        with open(relay_path, "w", encoding="utf-8") as file:
            json.dump({"name": "file-copy", "flows": [_flow("file-shared", "file-copy")]}, file)

        imported_ids = []
        for _ in range(2):
            session_id = self._import_file(Path(relay_path))
            rows = get_indices(self.db, session_id=session_id, since=0)
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(rows[0]["id"], "file-shared")
            imported_ids.append(rows[0]["id"])

        self.assertNotEqual(imported_ids[0], imported_ids[1])
        self.assertEqual(get_detail(self.db, "file-shared")["response"]["content"]["text"], "original")


if __name__ == "__main__":
    unittest.main()
