import gzip
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

current_dir = os.path.dirname(os.path.abspath(__file__))
addons_dir = os.path.dirname(current_dir)
sys.path.append(addons_dir)

from core.flowdb import flow_repo, get_all_flows
from core.flowdb.body_storage import load_body, process_body
from core.flowdb.cleanup import clear_session, run_cleanup
from core.flowdb.flow_repo import get_detail, store_flow
from core.flowdb.schema import Config, SCHEMA
from core.flowdb.session_repo import create_session, delete_session
from core.flowdb.sse_event_repo import get_sse_events, store_sse_events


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
        self.notifications = []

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

    def push_notification(self, **kwargs):
        self.notifications.append(kwargs)


def _flow(flow_id, request_text="", response_text=""):
    return {
        "id": flow_id,
        "msg_ts": time.time(),
        "startedDateTime": "",
        "time": 1,
        "request": {
            "method": "POST",
            "url": "https://example.test",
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


class TestFlowDbBodyStorage(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="relaycraft-bodies-")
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
        self.session_id = create_session(self.db, "body-test", is_active=False)
        self.large_a = "A" * (1024 * 1024)
        self.large_b = "B" * (1024 * 1024)

    def _refs(self, flow_id):
        row = self.conn.execute(
            "SELECT request_body_ref, response_body_ref FROM flow_details WHERE id = ?",
            (flow_id,),
        ).fetchone()
        return row["request_body_ref"], row["response_body_ref"]

    def _path(self, ref):
        return os.path.join(self.body_dir, self.session_id, ref[5:])

    def test_cleanup_during_preparation_keeps_uncommitted_files(self):
        ready, release = threading.Event(), threading.Event()
        process = self.db._process_body

        def pause(*args):
            result = process(*args)
            if args[-1] == "response":
                ready.set()
                self.assertTrue(release.wait(5))
            return result

        self.db._process_body = pause
        writer = threading.Thread(target=store_flow, args=(
            self.db, _flow("pending", self.large_a, self.large_b), self.session_id
        ))
        writer.start()
        try:
            self.assertTrue(ready.wait(5))
            run_cleanup(self.db)
        finally:
            release.set()
            writer.join(5)
        self.assertFalse(writer.is_alive())
        self.assertEqual(self.db._pending_writes, {})
        detail = get_detail(self.db, "pending")
        self.assertEqual(detail["request"]["postData"]["text"], self.large_a)
        self.assertEqual(detail["response"]["content"]["text"], self.large_b)

    def test_failed_deletion_preserves_external_body(self):
        flow = _flow("expired", self.large_a)
        flow["msg_ts"] -= 45 * 86400
        store_flow(self.db, flow, self.session_id)
        self.conn.execute("""
            CREATE TRIGGER reject_delete BEFORE DELETE ON flow_details
            BEGIN SELECT RAISE(ABORT, 'simulated failure'); END
        """)
        for operation in (run_cleanup, clear_session, delete_session):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(sqlite3.IntegrityError):
                    if operation == run_cleanup:
                        operation(self.db)
                    else:
                        operation(self.db, self.session_id)
                self.assertFalse(self.conn.in_transaction)
                detail = get_detail(self.db, "expired")
                self.assertEqual(detail["request"]["postData"]["text"], self.large_a)

    def test_stream_update_keeps_the_original_session(self):
        store_flow(self.db, _flow("stream"), self.session_id)
        self._store_event("stream")
        new_sid = create_session(self.db, "new")
        store_flow(self.db, _flow("stream", self.large_a))
        for table, key in (("flow_indices", "id"), ("flow_details", "id"), ("sse_events", "flow_id")):
            row = self.conn.execute(f"SELECT session_id FROM {table} WHERE {key} = 'stream'").fetchone()
            self.assertEqual(row[0], self.session_id)
        self.assertNotEqual(new_sid, self.session_id)
        self.assertEqual(get_detail(self.db, "stream")["request"]["postData"]["text"], self.large_a)

    def test_request_and_response_files_remain_distinct_after_reopen(self):
        store_flow(
            self.db,
            _flow("both", self.large_a, self.large_b),
            self.session_id,
        )
        req_ref, res_ref = self._refs("both")
        self.assertIn("_req_", req_ref)
        self.assertIn("_res_", res_ref)
        self.assertNotEqual(req_ref, res_ref)

        self.conn.close()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.db._conn = self.conn
        self.addCleanup(self.conn.close)
        detail = get_detail(self.db, "both")
        self.assertEqual(detail["request"]["postData"]["text"], self.large_a)
        self.assertEqual(detail["response"]["content"]["text"], self.large_b)

    def test_legacy_shared_reference_is_preserved_and_flagged(self):
        session_dir = os.path.join(self.body_dir, self.session_id)
        os.makedirs(session_dir)
        legacy_path = os.path.join(session_dir, "legacy_r.dat")
        with gzip.open(legacy_path, "wt", encoding="utf-8") as file:
            file.write("legacy-body")
        store_flow(self.db, _flow("legacy", "old", "old"), self.session_id)
        self.conn.execute(
            """
            UPDATE flow_details
            SET request_body_ref = 'file:legacy_r.dat',
                response_body_ref = 'file:legacy_r.dat'
            WHERE id = 'legacy'
            """
        )
        self.conn.commit()

        detail = get_detail(self.db, "legacy")
        exported = get_all_flows(self.db, self.session_id)[0]
        for flow in (detail, exported):
            self.assertEqual(flow["request"]["_bodyStatus"], "ambiguous")
            self.assertEqual(flow["response"]["_bodyStatus"], "ambiguous")
            self.assertEqual(flow["request"]["postData"]["text"], "")
            self.assertEqual(flow["response"]["content"]["text"], "")
        self.assertTrue(os.path.isfile(legacy_path))

    def test_repeated_updates_reclaim_only_unreferenced_generations(self):
        store_flow(self.db, _flow("repeat", self.large_a, self.large_b), self.session_id)
        old_refs = self._refs("repeat")
        store_flow(
            self.db,
            _flow("repeat", self.large_b + "C", self.large_a + "D"),
            self.session_id,
        )
        new_refs = self._refs("repeat")

        self.assertNotEqual(old_refs, new_refs)
        self.assertTrue(all(os.path.exists(self._path(ref)) for ref in old_refs))
        run_cleanup(self.db)
        self.assertTrue(all(not os.path.exists(self._path(ref)) for ref in old_refs))
        self.assertTrue(all(os.path.exists(self._path(ref)) for ref in new_refs))
        detail = get_detail(self.db, "repeat")
        self.assertEqual(detail["request"]["postData"]["text"], self.large_b + "C")
        self.assertEqual(detail["response"]["content"]["text"], self.large_a + "D")

    def test_single_sided_external_body_keeps_other_side_inline(self):
        store_flow(self.db, _flow("single", self.large_a, "small"), self.session_id)
        req_ref, res_ref = self._refs("single")
        self.assertTrue(req_ref.startswith("file:"))
        self.assertEqual(res_ref, "inline")
        detail = get_detail(self.db, "single")
        self.assertEqual(detail["request"]["postData"]["text"], self.large_a)
        self.assertEqual(detail["response"]["content"]["text"], "small")

    def test_file_write_failure_preserves_old_content_and_references(self):
        store_flow(self.db, _flow("write-failure", self.large_a, self.large_b), self.session_id)
        old_refs = self._refs("write-failure")

        with patch("core.flowdb.body_storage.gzip.open", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                store_flow(
                    self.db,
                    _flow("write-failure", self.large_b, self.large_a),
                    self.session_id,
                )

        self.assertEqual(self._refs("write-failure"), old_refs)
        detail = get_detail(self.db, "write-failure")
        self.assertEqual(detail["request"]["postData"]["text"], self.large_a)
        self.assertEqual(detail["response"]["content"]["text"], self.large_b)
        session_dir = os.path.join(self.body_dir, self.session_id)
        self.assertEqual([name for name in os.listdir(session_dir) if name.endswith(".tmp")], [])

    def test_commit_failure_preserves_old_reference_and_cleans_new_files_later(self):
        store_flow(self.db, _flow("commit-failure", self.large_a, self.large_b), self.session_id)
        old_refs = self._refs("commit-failure")

        with patch(
            "core.flowdb.flow_repo.insert_flow_rows",
            side_effect=RuntimeError("commit failed"),
        ):
            with self.assertRaisesRegex(RuntimeError, "commit failed"):
                store_flow(
                    self.db,
                    _flow("commit-failure", self.large_b, self.large_a),
                    self.session_id,
                )

        self.assertEqual(self._refs("commit-failure"), old_refs)
        detail = get_detail(self.db, "commit-failure")
        self.assertEqual(detail["request"]["postData"]["text"], self.large_a)
        self.assertEqual(detail["response"]["content"]["text"], self.large_b)
        run_cleanup(self.db)
        self.assertTrue(all(os.path.exists(self._path(ref)) for ref in old_refs))
        session_dir = os.path.join(self.body_dir, self.session_id)
        self.assertEqual(
            {name for name in os.listdir(session_dir) if name.endswith(".dat")},
            {ref[5:] for ref in old_refs},
        )

    def test_reader_finishes_old_generation_before_writer_and_cleanup(self):
        store_flow(self.db, _flow("reader", self.large_a, self.large_b), self.session_id)
        old_refs = self._refs("reader")
        entered = threading.Event()
        proceed = threading.Event()
        original_load = self.db._load_body
        result = []
        errors = []

        def paused_load(*args, **kwargs):
            entered.set()
            if not proceed.wait(timeout=5):
                raise TimeoutError("reader was not released")
            return original_load(*args, **kwargs)

        self.db._load_body = paused_load

        def read_detail():
            try:
                result.append(get_detail(self.db, "reader"))
            except Exception as exc:
                errors.append(exc)

        reader = threading.Thread(target=read_detail)
        reader.start()
        self.assertTrue(entered.wait(timeout=5))
        writer = threading.Thread(
            target=store_flow,
            args=(self.db, _flow("reader", self.large_b, self.large_a), self.session_id),
        )
        writer.start()
        time.sleep(0.05)
        self.assertTrue(writer.is_alive())
        proceed.set()
        reader.join(timeout=5)
        writer.join(timeout=5)
        self.assertEqual(errors, [])
        self.assertEqual(result[0]["request"]["postData"]["text"], self.large_a)

        run_cleanup(self.db)
        self.assertTrue(all(not os.path.exists(self._path(ref)) for ref in old_refs))
        self.assertEqual(get_detail(self.db, "reader")["request"]["postData"]["text"], self.large_b)

    def _store_event(self, flow_id, seq=1):
        return store_sse_events(
            self.db,
            flow_id,
            [{"seq": seq, "ts": 1000 + seq, "data": f"event-{seq}", "rawSize": 8}],
        )

    def test_parent_update_preserves_events_after_reopen(self):
        flow = _flow("sse-update", "request", "before")
        flow["_rc"]["isSse"] = True
        store_flow(self.db, flow, self.session_id)
        self._store_event("sse-update")
        flow = _flow("sse-update", "request", "after")
        flow["_rc"]["isSse"] = True
        store_flow(self.db, flow, self.session_id)

        reader_conn = sqlite3.connect(self.db_path)
        reader_conn.row_factory = sqlite3.Row
        reader_conn.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(reader_conn.close)
        reader = _FakeDb(reader_conn, self.db_path, self.body_dir)
        payload = get_sse_events(reader, "sse-update")
        self.assertEqual([event["data"] for event in payload["events"]], ["event-1"])
        self.assertEqual(get_detail(reader, "sse-update")["response"]["content"]["text"], "after")

    def test_compressed_and_file_transitions_keep_events_and_drop_stale_bodies(self):
        compressed = _flow("sse-compressed", "", "x" * (20 * 1024))
        store_flow(self.db, compressed, self.session_id)
        self._store_event("sse-compressed")
        store_flow(self.db, _flow("sse-compressed", "", "small"), self.session_id)
        self.assertEqual(self._refs("sse-compressed")[1], "inline")
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM flow_bodies WHERE flow_id = 'sse-compressed'"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(len(get_sse_events(self.db, "sse-compressed")["events"]), 1)

        external = _flow("sse-file", "", self.large_a)
        store_flow(self.db, external, self.session_id)
        self._store_event("sse-file")
        old_file_ref = self._refs("sse-file")[1]
        store_flow(self.db, _flow("sse-file", "", ""), self.session_id)
        self.assertEqual(self._refs("sse-file")[1], "inline")
        self.assertEqual(len(get_sse_events(self.db, "sse-file")["events"]), 1)
        run_cleanup(self.db)
        self.assertFalse(os.path.exists(self._path(old_file_ref)))

    def test_body_write_failure_rolls_back_parent_and_preserves_event(self):
        initial = _flow("sse-rollback", "", "old" * (10 * 1024))
        store_flow(self.db, initial, self.session_id)
        self._store_event("sse-rollback")
        self.conn.execute(
            """
            CREATE TRIGGER fail_sse_body_update
            BEFORE INSERT ON flow_bodies
            WHEN NEW.flow_id = 'sse-rollback'
            BEGIN SELECT RAISE(FAIL, 'injected body failure'); END
            """
        )
        self.conn.commit()

        updated = _flow("sse-rollback", "", "new" * (10 * 1024))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected body failure"):
            store_flow(self.db, updated, self.session_id)
        self.conn.execute("DROP TRIGGER fail_sse_body_update")

        self.assertEqual(
            get_detail(self.db, "sse-rollback")["response"]["content"]["text"],
            "old" * (10 * 1024),
        )
        self.assertEqual(len(get_sse_events(self.db, "sse-rollback")["events"]), 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM flow_bodies WHERE flow_id = 'sse-rollback'"
            ).fetchone()[0],
            1,
        )

    def test_normal_session_delete_still_cascades_events(self):
        store_flow(self.db, _flow("sse-delete", "", "body"), self.session_id)
        self._store_event("sse-delete")
        self.assertTrue(delete_session(self.db, self.session_id))
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM sse_events WHERE flow_id = 'sse-delete'"
            ).fetchone()[0],
            0,
        )


if __name__ == "__main__":
    unittest.main()
