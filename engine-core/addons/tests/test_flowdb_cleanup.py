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

from core.flowdb import cleanup
from core.flowdb.schema import Config, SCHEMA


class _FakeDb:
    def __init__(self, conn: sqlite3.Connection, db_path: str, body_dir: str):
        self._conn = conn
        self._lock = threading.RLock()
        self.logger = MagicMock()
        self.db_path = db_path
        self.body_dir = body_dir
        self.deleted_sessions = []
        self.notifications = []

    def _get_conn(self):
        return self._conn

    def delete_session(self, session_id):
        self.deleted_sessions.append(session_id)

    def push_notification(self, **kwargs):
        self.notifications.append(kwargs)


def _create_conn(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


class TestFlowDbCleanup(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="relaycraft-cleanup-")
        self.addCleanup(self.tmpdir.cleanup)
        self.db_path = os.path.join(self.tmpdir.name, "traffic.db")
        self.body_dir = os.path.join(self.tmpdir.name, "bodies")
        os.makedirs(self.body_dir)
        self.conn = _create_conn(self.db_path)
        self.addCleanup(self.conn.close)

    def test_run_cleanup_keeps_cross_table_consistency_with_grouped_and_chunked_deletes(self):
        conn = self.conn
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        now = time.time()
        old_ts = now - 3 * 24 * 3600

        conn.executemany(
            """
            INSERT INTO sessions(id, name, created_at, updated_at, is_active, flow_count)
            VALUES (?, ?, ?, ?, 1, 0)
            """,
            [(sid, sid, now, now) for sid in ("s1", "s2", "default")],
        )

        old_s1_ids = [f"s1_{idx}" for idx in range(350)]
        old_s2_ids = [f"s2_{idx}" for idx in range(250)]
        all_old_ids = old_s1_ids + old_s2_ids
        live_id = "live_1"
        flow_rows = [(fid, "s1", old_ts) for fid in old_s1_ids]
        flow_rows += [(fid, "s2", old_ts) for fid in old_s2_ids]
        flow_rows += [(live_id, "s1", now)]

        conn.executemany(
            """
            INSERT INTO flow_indices(
                id, session_id, method, url, host, path, status,
                started_datetime, time, size, msg_ts
            ) VALUES (?, ?, 'GET', 'https://example.test', 'example.test', '/',
                      200, '', 0, 0, ?)
            """,
            flow_rows,
        )
        conn.executemany(
            "INSERT INTO flow_details(id, session_id, data) VALUES (?, ?, '{}')",
            [(fid, sid) for fid, sid, _ in flow_rows],
        )
        conn.executemany(
            """
            INSERT INTO flow_bodies(id, flow_id, session_id, type, data, original_size)
            VALUES (?, ?, ?, 'request', ?, 1)
            """,
            [
                (f"{fid}_request", fid, sid, b"r")
                for fid, sid, _ in flow_rows
            ],
        )
        conn.executemany(
            """
            INSERT INTO sse_events(id, flow_id, session_id, seq, ts, data)
            VALUES (?, ?, ?, 1, 1, 'event')
            """,
            [(f"{fid}_event", fid, sid) for fid, sid, _ in flow_rows],
        )
        conn.commit()

        db = _FakeDb(conn, self.db_path, self.body_dir)
        deleted_body_groups = []

        def mock_delete_body_files(_db, session_id, flow_ids=None):
            deleted_body_groups.append((session_id, list(flow_ids or [])))

        original = (
            Config.MAX_FLOW_AGE_DAYS,
            Config.MAX_TOTAL_FLOWS,
            Config.MAX_DB_SIZE_MB,
        )
        try:
            Config.MAX_FLOW_AGE_DAYS = 1
            Config.MAX_TOTAL_FLOWS = 100000
            Config.MAX_DB_SIZE_MB = 100000
            with patch(
                "core.flowdb.cleanup.delete_body_files",
                side_effect=mock_delete_body_files,
            ):
                cleanup.run_cleanup(db)
        finally:
            Config.MAX_FLOW_AGE_DAYS, Config.MAX_TOTAL_FLOWS, Config.MAX_DB_SIZE_MB = original

        by_session = {sid: set(ids) for sid, ids in deleted_body_groups}
        self.assertEqual(by_session.get("s1"), set(old_s1_ids))
        self.assertEqual(by_session.get("s2"), set(old_s2_ids))

        index_ids = {row["id"] for row in conn.execute("SELECT id FROM flow_indices")}
        detail_ids = {row["id"] for row in conn.execute("SELECT id FROM flow_details")}
        body_ids = {row["flow_id"] for row in conn.execute("SELECT flow_id FROM flow_bodies")}
        event_ids = {row["flow_id"] for row in conn.execute("SELECT flow_id FROM sse_events")}

        self.assertEqual(index_ids, {live_id})
        self.assertEqual(detail_ids, {live_id})
        self.assertEqual(body_ids, {live_id})
        self.assertEqual(event_ids, {live_id})
        self.assertEqual(db.deleted_sessions, [])


if __name__ == "__main__":
    unittest.main()
