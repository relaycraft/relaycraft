import json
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

from core.flow_database import FlowDatabase
from core.flowdb.cleanup import run_cleanup
from core.flowdb.schema import Config, SCHEMA
from core.flowdb.session_repo import recover_interrupted_imports, update_session_import_status


class _FakeDb:
    def __init__(self, conn, db_path, body_dir):
        self._conn = conn
        self._lock = threading.RLock()
        self._pending_writes = {}
        self.db_path = db_path
        self.body_dir = body_dir
        self.logger = MagicMock()
        self.notifications = []

    def _get_conn(self):
        return self._conn

    def push_notification(self, **kwargs):
        self.notifications.append(kwargs)


class TestFlowDbImportRetention(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="relaycraft-retention-")
        self.addCleanup(self.tmpdir.cleanup)
        self.db_path = os.path.join(self.tmpdir.name, "traffic.db")
        self.body_dir = os.path.join(self.tmpdir.name, "bodies")
        os.makedirs(self.body_dir)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.addCleanup(self.conn.close)
        self.db = _FakeDb(self.conn, self.db_path, self.body_dir)
        self.now = time.time()
        self.old = self.now - 45 * 24 * 3600
        self.original_config = (
            Config.MAX_FLOW_AGE_DAYS,
            Config.MAX_TOTAL_FLOWS,
            Config.MAX_DB_SIZE_MB,
        )
        Config.MAX_FLOW_AGE_DAYS = 30
        Config.MAX_TOTAL_FLOWS = 100000
        Config.MAX_DB_SIZE_MB = 100000
        self.addCleanup(self._restore_config)

    def _restore_config(self):
        (
            Config.MAX_FLOW_AGE_DAYS,
            Config.MAX_TOTAL_FLOWS,
            Config.MAX_DB_SIZE_MB,
        ) = self.original_config

    def _session(self, session_id, created_at, metadata=None):
        self.conn.execute(
            """
            INSERT INTO sessions(id, name, created_at, updated_at, metadata, is_active)
            VALUES (?, ?, ?, ?, ?, 0)
            """,
            (
                session_id,
                session_id,
                created_at,
                created_at,
                json.dumps(metadata) if metadata is not None else None,
            ),
        )
        self.conn.commit()

    def _flow(self, flow_id, session_id, msg_ts):
        self.conn.execute(
            """
            INSERT INTO flow_indices(
                id, session_id, method, url, host, path, status,
                started_datetime, time, size, msg_ts
            ) VALUES (?, ?, 'GET', 'https://example.test', 'example.test', '/',
                      200, '', 0, 0, ?)
            """,
            (flow_id, session_id, msg_ts),
        )
        self.conn.execute(
            "INSERT INTO flow_details(id, session_id, data) VALUES (?, ?, '{}')",
            (flow_id, session_id),
        )
        self.conn.commit()

    def _session_ids(self):
        return {
            row[0] for row in self.conn.execute("SELECT id FROM sessions").fetchall()
        }

    def _flow_ids(self):
        return {
            row[0] for row in self.conn.execute("SELECT id FROM flow_indices").fetchall()
        }

    def test_recent_import_survives_repeated_startup_and_periodic_cleanup(self):
        self._session(
            "imported",
            self.old,
            {
                "type": "session_import",
                "status": "ready",
                "importedAt": int(self.now * 1000),
            },
        )
        self._flow("imported-flow", "imported", self.old)
        self._session("legacy", self.old, {"type": "session_import", "status": "ready"})
        self._flow("legacy-flow", "legacy", self.old)

        deleted = FlowDatabase._cleanup_old_sessions(
            self.db, keep_count=0, max_age_days=30
        )
        self.assertEqual(deleted, 1)
        self.assertIn("imported", self._session_ids())
        self.assertNotIn("legacy", self._session_ids())

        self._session("legacy-periodic", self.old)
        self._flow("legacy-periodic-flow", "legacy-periodic", self.old)
        run_cleanup(self.db)
        FlowDatabase._cleanup_old_sessions(self.db, keep_count=0, max_age_days=30)
        run_cleanup(self.db)
        self.assertIn("imported-flow", self._flow_ids())
        self.assertNotIn("legacy-periodic-flow", self._flow_ids())

    def test_pending_and_failed_imports_are_not_cleaned(self):
        self._session(
            "pending",
            self.old,
            {"type": "session_import", "status": "importing"},
        )
        self._session(
            "failed",
            self.old,
            {"type": "session_import", "status": "error"},
        )
        self._flow("failed-flow", "failed", self.old)

        FlowDatabase._cleanup_old_sessions(self.db, keep_count=0, max_age_days=30)
        run_cleanup(self.db)
        self.assertEqual(self._session_ids(), {"pending", "failed"})
        self.assertEqual(self._flow_ids(), {"failed-flow"})

        update_session_import_status(self.db, "pending", "ready")
        row = self.conn.execute(
            "SELECT metadata FROM sessions WHERE id = 'pending'"
        ).fetchone()
        metadata = json.loads(row["metadata"])
        self.assertEqual(metadata["status"], "ready")
        self.assertAlmostEqual(metadata["importedAt"] / 1000, time.time(), delta=2)
        run_cleanup(self.db)
        self.assertNotIn("pending", self._session_ids())

    def test_interrupted_and_failed_imports_get_one_local_retention_period(self):
        for status in ("importing", "error"):
            self._session(status, self.old, {"type": "session_import", "status": status})
            self._flow(status, status, self.old)
        recover_interrupted_imports(self.conn)
        first = list(self.conn.execute("SELECT metadata FROM sessions"))
        for row in first:
            metadata = json.loads(row[0])
            self.assertEqual(metadata["status"], "error")
            self.assertAlmostEqual(metadata["failedAt"] / 1000, self.now, delta=2)
        recover_interrupted_imports(self.conn)
        self.assertEqual(first, list(self.conn.execute("SELECT metadata FROM sessions")))
        run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), {"importing", "error"})
        with patch("time.time", return_value=self.now + 31 * 86400):
            run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), set())

    def test_periodic_cleanup_checks_each_request_after_import_protection_expires(self):
        for status, key in (("ready", "importedAt"), ("error", "failedAt")):
            self._session(status, self.old, {
                "type": "session_import", "status": status, key: int(self.old * 1000)
            })
            self._flow(status + "-old", status, self.old)
            self._flow(status + "-new", status, self.now)

        run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), {"ready-new", "error-new"})
        self.assertEqual(self._session_ids(), {"ready", "error"})
        with patch("time.time", return_value=self.now + 31 * 86400):
            run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), set())

    def test_startup_does_not_drop_recent_requests_with_an_old_session(self):
        for sid in ("mixed", "old-only"):
            self._session(sid, self.old, {
                "type": "session_import", "status": "ready", "importedAt": int(self.old * 1000)
            })
            self._flow(sid + "-old", sid, self.old)
        self._flow("recent", "mixed", self.now)

        self.assertEqual(FlowDatabase._cleanup_old_sessions(self.db, 0, 30), 1)
        self.assertEqual(self._flow_ids(), {"mixed-old", "recent"})
        run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), {"recent"})

    def test_disabled_age_limit_also_prevents_startup_expiry(self):
        self._session("archive", self.old)
        self._flow("old", "archive", self.old)
        Config.MAX_FLOW_AGE_DAYS = 0
        self.assertEqual(FlowDatabase._cleanup_old_sessions(self.db, keep_count=0), 0)
        run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), {"old"})

    def test_capacity_cleanup_does_not_substitute_other_sessions_for_pending_import(self):
        Config.MAX_FLOW_AGE_DAYS = 0
        Config.MAX_TOTAL_FLOWS = 1
        self._session(
            "pending",
            self.old,
            {"type": "session_import", "status": "importing"},
        )
        self._flow("pending-oldest", "pending", self.old)
        self._session("normal", self.now)
        self._flow("normal-newer", "normal", self.now)

        run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), {"pending-oldest", "normal-newer"})

        update_session_import_status(self.db, "pending", "ready")
        run_cleanup(self.db)
        self.assertEqual(self._flow_ids(), {"normal-newer"})


if __name__ == "__main__":
    unittest.main()
