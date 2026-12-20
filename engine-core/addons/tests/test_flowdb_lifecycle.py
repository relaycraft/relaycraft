"""Accelerate cleanup decisions with a virtual clock and real SQLite transactions."""

import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from addons.core import flowdb
from addons.core.flow_database import FlowDatabase
from addons.core.flowdb.schema import Config


def capture(key, timestamp, text):
    return {
        "id": key,
        "msg_ts": timestamp,
        "request": {"method": "GET", "url": f"https://example.test/{key}"},
        "response": {"status": 200, "content": {"text": text, "size": len(text)}},
    }


class TestTrafficLifecycle(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="relaycraft-lifecycle-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = int(time.time())
        self.open_database()

    def open_database(self):
        # Run both maintenance paths explicitly. No timers may outlive the temp DB.
        with patch("addons.core.flow_database.threading.Thread.start"):
            self.db = FlowDatabase(str(self.root / "traffic.db"), str(self.root / "bodies"))
        self.addCleanup(self.db.close)
        self.db._cleanup_old_sessions()

    def check_integrity(self):
        conn = self.db._get_conn()
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertFalse(self.db._pending_writes)

    @patch.object(Config, "MAX_TOTAL_FLOWS", 500)
    def test_day_of_capture_with_restarts_and_capacity_cleanup(self):
        # 648 captures / 500 retained has the same ratio as 15/s for 24 h / 1M.
        expected = {}
        with patch("time.time", side_effect=lambda: self.now):
            for hour in range(24):
                self.now += 3540
                if hour % 6 == 0:
                    sid = flowdb.create_session(self.db, f"session-{hour}")
                for offset in range(27):
                    key = f"{hour:02}-{offset:02}"
                    size = {0: Config.FILE_THRESHOLD, 1: Config.COMPRESS_THRESHOLD}.get(offset, 16)
                    flow = capture(key, self.now + offset, key.ljust(size, "."))
                    if offset == 0:
                        flow["_rc"] = {"isSse": True}
                    if offset == 1:
                        flow["_rc"] = {"isWebsocket": True, "websocketFrames": [{"flowId": key, "content": key}]}
                    self.assertTrue(flowdb.store_flow(self.db, flow))
                    expected[key] = sid
                    if offset == 0:
                        events = [{"seq": i, "data": f"{key}-{i}"} for i in range(3)]
                        self.assertEqual(flowdb.store_sse_events(self.db, key, events), 3)
                        self.assertTrue(flowdb.store_flow(self.db, flow))

                self.now += 60
                flowdb.run_cleanup(self.db)
                if hour in (7, 19, 23):
                    self.db.close()
                    self.open_database()
                kept = dict(list(expected.items())[-500:])
                rows = self.db._get_conn().execute("SELECT id, session_id FROM flow_indices")
                self.assertEqual(dict(rows), kept, f"hour {hour}")
                self.assertEqual(len(list((self.root / "bodies").rglob("*.dat"))),
                                 sum(key.endswith("-00") for key in kept))

            for key in kept:
                detail = flowdb.get_detail(self.db, key)
                if key.endswith("-00"):
                    self.assertEqual(detail["response"]["content"]["text"], key.ljust(Config.FILE_THRESHOLD, "."))
                    events = flowdb.get_sse_events(self.db, key)["events"]
                    self.assertEqual([e["data"] for e in events], [f"{key}-{i}" for i in range(3)])
                elif key.endswith("-01"):
                    self.assertEqual(detail["response"]["content"]["text"], key.ljust(Config.COMPRESS_THRESHOLD, "."))
                    self.assertEqual(detail["_rc"]["websocketFrames"], [{"flowId": key, "content": key}])
                else:
                    self.assertEqual(detail["response"]["content"]["text"], key.ljust(16, "."))
            self.check_integrity()
            self.now += 31 * 86400
            flowdb.run_cleanup(self.db)
            for table in ("flow_indices", "flow_details", "flow_bodies", "sse_events"):
                self.assertEqual(self.db._get_conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
            self.assertFalse(list((self.root / "bodies").rglob("*.dat")))
            self.check_integrity()

    def test_sqlite_full_during_update_preserves_committed_body(self):
        flowdb.create_session(self.db, "capture")
        original = capture("existing", self.now, "A" * Config.FILE_THRESHOLD)
        self.assertTrue(flowdb.store_flow(self.db, original))
        conn = self.db._get_conn()
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        conn.execute(f"PRAGMA max_page_count={pages}")
        replacement = capture("existing", self.now + 1, "B" * Config.FILE_THRESHOLD)
        # Force the detail row to need new pages after preparing its external body.
        replacement["request"]["headers"] = [{"name": "X-Test", "value": "x" * 65536}]
        with self.assertRaises(sqlite3.OperationalError) as error:
            flowdb.store_flow(self.db, replacement)
        self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.assertFalse(conn.in_transaction)
        self.db.close()
        self.open_database()
        flowdb.run_cleanup(self.db)
        self.assertEqual(flowdb.get_detail(self.db, "existing"), original)
        self.assertEqual(len(list((self.root / "bodies").rglob("*.dat"))), 1)
        self.assertTrue(flowdb.store_flow(self.db, capture("after", self.now + 2, "ok")))
        self.check_integrity()
