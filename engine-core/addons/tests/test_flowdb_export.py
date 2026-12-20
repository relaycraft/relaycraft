import errno
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

current_dir = os.path.dirname(os.path.abspath(__file__))
addons_dir = os.path.dirname(current_dir)
sys.path.append(addons_dir)

from core.flowdb import export as export_module
from core.flowdb.body_storage import load_body, process_body
from core.flowdb.export import export_to_file_iter, get_all_flows
from core.flowdb.flow_repo import get_detail, store_flow, store_flows_batch
from core.flowdb.schema import Config, SCHEMA
from core.flowdb.session_repo import create_session


class _FakeDb:
    def __init__(self, conn, body_dir):
        self._conn = conn
        self._lock = threading.RLock()
        self._pending_writes = {}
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
            self.body_dir, flow_id, session_id, body, body_type, Config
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


def _flow(flow_id, request_text="", response_text=""):
    return {
        "id": flow_id,
        "msg_ts": time.time(),
        "startedDateTime": "",
        "time": 1,
        "request": {
            "method": "POST",
            "url": f"https://example.test/{flow_id}",
            "postData": {"mimeType": "text/plain", "text": request_text},
        },
        "response": {
            "status": 200,
            "content": {
                "size": len(response_text),
                "mimeType": "text/plain",
                "text": response_text,
            },
        },
        "_rc": {"hits": []},
    }


class TestFlowDbExport(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="relaycraft-export-")
        self.addCleanup(self.tmpdir.cleanup)
        self.body_dir = os.path.join(self.tmpdir.name, "bodies")
        os.makedirs(self.body_dir)
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.addCleanup(self.conn.close)
        self.db = _FakeDb(self.conn, self.body_dir)
        self.session_id = create_session(self.db, "export-test", is_active=False)

    def _export(self, name, format="session", **kwargs):
        path = os.path.join(self.tmpdir.name, name)
        export_to_file_iter(
            self.db,
            path,
            session_id=self.session_id,
            format=format,
            **kwargs,
        )
        with open(path, encoding="utf-8") as file:
            return json.load(file)

    def test_mixed_bodies_round_trip_in_memory_and_both_formats(self):
        store_flow(self.db, _flow("inline", "", "__FILE__"), self.session_id)
        store_flow(
            self.db,
            _flow("compressed", "request-" * 3000, "response-" * 3000),
            self.session_id,
        )
        store_flow(
            self.db,
            _flow("external", "A" * (1024 * 1024), "B" * (1024 * 1024)),
            self.session_id,
        )
        store_flow(self.db, _flow("skipped", "", "not-saved"), self.session_id)
        self.conn.execute(
            "UPDATE flow_details SET response_body_ref = 'skipped:10' WHERE id = 'skipped'"
        )
        self.conn.commit()

        flows = get_all_flows(self.db, self.session_id)
        by_id = {flow["id"]: flow for flow in flows}
        self.assertEqual(by_id["inline"]["response"]["content"]["text"], "__FILE__")
        self.assertEqual(
            by_id["compressed"]["request"]["postData"]["text"], "request-" * 3000
        )
        self.assertEqual(by_id["external"]["response"]["content"]["text"], "B" * (1024 * 1024))
        self.assertEqual(by_id["skipped"]["response"]["content"]["text"], "")
        self.assertEqual(by_id["skipped"]["response"]["_bodyStatus"], "skipped")
        self.assertTrue(by_id["skipped"]["_rc"]["bodyTruncated"])

        relay = self._export(
            "mixed.relay",
            metadata={"metadata": {"flowCount": 999, "sizeBytes": 1}},
        )
        har = self._export("mixed.har", format="har")
        expected_size = self.conn.execute(
            "SELECT SUM(size) FROM flow_indices WHERE session_id = ?", (self.session_id,)
        ).fetchone()[0]
        self.assertEqual(relay["metadata"]["flowCount"], 4)
        self.assertEqual(relay["metadata"]["sizeBytes"], expected_size)
        self.assertEqual(len(relay["flows"]), 4)
        self.assertEqual(len(har["log"]["entries"]), 4)
        self.assertEqual(
            {flow["id"] for flow in relay["flows"]},
            {"inline", "compressed", "external", "skipped"},
        )

        imported_session = create_session(self.db, "reimport", is_active=False)
        imported_flows = [dict(flow) for flow in relay["flows"]]
        self.assertEqual(
            store_flows_batch(self.db, imported_flows, imported_session),
            len(imported_flows),
        )
        for original, imported in zip(relay["flows"], imported_flows):
            restored = get_detail(self.db, imported["id"])
            self.assertEqual(
                restored["request"]["postData"]["text"],
                original["request"]["postData"]["text"],
            )
            self.assertEqual(
                restored["response"]["content"]["text"],
                original["response"]["content"]["text"],
            )

            if original["id"] == "skipped":
                self.assertEqual(restored["response"]["_bodyStatus"], "skipped")

    def test_compressed_batch_is_loaded_once(self):
        for i in range(20):
            store_flow(self.db, _flow(str(i), "x" * 12000, "y" * 12000), self.session_id)
        queries = []
        self.conn.set_trace_callback(queries.append)
        result = self._export("compressed.relay")
        self.conn.set_trace_callback(None)
        self.assertEqual(len(result["flows"]), 20)
        self.assertEqual(sum("FROM flow_bodies" in q for q in queries), 1)

    def test_missing_file_fails_without_replacing_existing_target(self):
        store_flow(self.db, _flow("missing", "", "B" * (1024 * 1024)), self.session_id)
        ref = self.conn.execute(
            "SELECT response_body_ref FROM flow_details WHERE id = 'missing'"
        ).fetchone()[0]
        os.unlink(os.path.join(self.body_dir, self.session_id, ref[5:]))
        with self.assertRaisesRegex(ValueError, "Unavailable response body"):
            get_all_flows(self.db, self.session_id)

        detail = get_detail(self.db, "missing")
        self.assertEqual(detail["response"]["_bodyStatus"], "missing")
        self.assertEqual(detail["response"]["content"]["text"], "")

        for format in ("har", "session"):
            with self.subTest(format=format):
                target = os.path.join(self.tmpdir.name, f"existing-{format}")
                with open(target, "wb") as file:
                    file.write(b"original-target")
                with self.assertRaisesRegex(ValueError, "Unavailable response body"):
                    export_to_file_iter(
                        self.db, target, session_id=self.session_id, format=format
                    )
                with open(target, "rb") as file:
                    self.assertEqual(file.read(), b"original-target")
                self.assertEqual(
                    [name for name in os.listdir(self.tmpdir.name) if name.endswith(".tmp")],
                    [],
                )

    def test_corrupt_compressed_body_is_not_silently_exported(self):
        store_flow(self.db, _flow("corrupt", "", "x" * (20 * 1024)), self.session_id)
        self.conn.execute(
            "UPDATE flow_bodies SET data = ? WHERE flow_id = 'corrupt'", (b"not-gzip",)
        )
        self.conn.commit()
        target = os.path.join(self.tmpdir.name, "corrupt.relay")
        with open(target, "wb") as file:
            file.write(b"keep")
        with self.assertRaises(Exception):
            export_to_file_iter(
                self.db, target, session_id=self.session_id, format="session"
            )
        with open(target, "rb") as file:
            self.assertEqual(file.read(), b"keep")

    def test_missing_detail_never_becomes_a_partial_success(self):
        for flow_id in ("present", "lost"):
            store_flow(self.db, _flow(flow_id, "", "body"), self.session_id)
        with self.conn:
            self.conn.execute("DELETE FROM flow_details WHERE id = 'lost'")
        with self.assertRaisesRegex(RuntimeError, "Missing detail"):
            get_all_flows(self.db, self.session_id)
        with self.assertRaisesRegex(RuntimeError, "Missing detail"):
            self._export("lost.har", format="har", batch_size=1)

    def test_deleted_session_cannot_replace_a_backup_with_an_empty_export(self):
        self.assertEqual(self._export("empty.relay")["flows"], [])
        with self.conn:
            self.conn.execute("DELETE FROM sessions WHERE id = ?", (self.session_id,))
        target = Path(self.tmpdir.name) / "saved.relay"
        target.write_bytes(b"original")
        with self.assertRaisesRegex(ValueError, "Session not found"):
            self._export(target.name)
        self.assertEqual(target.read_bytes(), b"original")
        with self.assertRaisesRegex(ValueError, "Session not found"):
            get_all_flows(self.db, self.session_id)

    def test_disk_full_at_sync_preserves_previous_exports(self):
        store_flow(self.db, _flow("saved", "a", "b"), self.session_id)
        for fmt in ("session", "har"):
            with self.subTest(format=fmt):
                target = Path(self.tmpdir.name) / "saved"
                target.write_bytes(b"original")
                error = OSError(errno.ENOSPC, "No space left on device")
                with patch.object(export_module.os, "fsync", side_effect=error):
                    with self.assertRaises(OSError) as failure:
                        self._export(target.name, format=fmt)
                self.assertEqual(failure.exception.errno, errno.ENOSPC)
                self.assertEqual(target.read_bytes(), b"original")
                self.assertEqual(list(target.parent.glob("*.tmp")), [])

    def test_open_export_target_keeps_the_previous_reader_intact(self):
        store_flow(self.db, _flow("captured", "a", "b"), self.session_id)
        target = Path(self.tmpdir.name) / "open.relay"
        target.write_bytes(b"previous-export")
        with target.open("rb") as reader:
            if os.name == "nt":
                # A normal Windows reader does not share delete access.
                with self.assertRaises(PermissionError):
                    self._export(target.name)
                self.assertEqual(target.read_bytes(), b"previous-export")
            else:
                saved = self._export(target.name)
                self.assertEqual(saved["flows"][0]["id"], "captured")
            self.assertEqual(reader.read(), b"previous-export")
        self.assertEqual(list(target.parent.glob("*.tmp")), [])
        self.assertEqual(self._export(target.name)["flows"][0]["id"], "captured")

    def test_replace_failure_preserves_target_and_removes_temporary_file(self):
        store_flow(self.db, _flow("replace", "", "complete"), self.session_id)
        target = os.path.join(self.tmpdir.name, "replace.relay")
        with open(target, "wb") as file:
            file.write(b"previous-export")
        with patch("core.flowdb.export.os.replace", side_effect=OSError("target busy")):
            with self.assertRaisesRegex(OSError, "target busy"):
                export_to_file_iter(
                    self.db, target, session_id=self.session_id, format="session"
                )
        with open(target, "rb") as file:
            self.assertEqual(file.read(), b"previous-export")
        self.assertEqual(
            [name for name in os.listdir(self.tmpdir.name) if name.endswith(".tmp")], []
        )

    def test_batched_export_counts_actual_rows(self):
        flows = [_flow(f"flow-{index}", "", f"body-{index}") for index in range(205)]
        store_flows_batch(self.db, flows, self.session_id, batch_size=25)
        progress = []
        relay = self._export(
            "batched.relay",
            batch_size=25,
            progress_callback=lambda current, total: progress.append((current, total)),
        )
        self.assertEqual(len(relay["flows"]), 205)
        self.assertEqual(relay["metadata"]["flowCount"], 205)
        self.assertEqual(progress[-1], (205, 205))

    def test_active_session_export_is_a_consistent_snapshot(self):
        store_flow(self.db, _flow("active-1", "", "old-1"), self.session_id)
        store_flow(self.db, _flow("active-2", "", "old-2"), self.session_id)
        target = os.path.join(self.tmpdir.name, "active.relay")
        entered = threading.Event()
        proceed = threading.Event()
        original_restore = export_module._restore_flow
        errors = []

        def paused_restore(*args):
            result = original_restore(*args)
            if not entered.is_set():
                entered.set()
                if not proceed.wait(timeout=5):
                    raise TimeoutError("export was not released")
            return result

        def run_export():
            try:
                with patch(
                    "core.flowdb.export._restore_flow", side_effect=paused_restore
                ):
                    export_to_file_iter(
                        self.db, target, session_id=self.session_id, format="session"
                    )
            except Exception as exc:
                errors.append(exc)

        exporter = threading.Thread(target=run_export)
        exporter.start()
        self.assertTrue(entered.wait(timeout=5))
        writer = threading.Thread(
            target=lambda: (
                store_flow(self.db, _flow("active-1", "", "new-1"), self.session_id),
                store_flow(self.db, _flow("active-2", "", "new-2"), self.session_id),
            )
        )
        writer.start()
        time.sleep(0.05)
        self.assertTrue(writer.is_alive())
        proceed.set()
        exporter.join(timeout=5)
        writer.join(timeout=5)
        self.assertEqual(errors, [])

        with open(target, encoding="utf-8") as file:
            exported = json.load(file)
        self.assertEqual(
            [flow["response"]["content"]["text"] for flow in exported["flows"]],
            ["old-1", "old-2"],
        )
        self.assertEqual(
            get_detail(self.db, "active-1")["response"]["content"]["text"], "new-1"
        )
        self.assertEqual(
            get_detail(self.db, "active-2")["response"]["content"]["text"], "new-2"
        )


if __name__ == "__main__":
    unittest.main()
