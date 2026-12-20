import json
import os
import sqlite3
import sys
import unittest
from unittest.mock import MagicMock

current_dir = os.path.dirname(os.path.abspath(__file__))
addons_dir = os.path.dirname(current_dir)
sys.path.append(addons_dir)

from core.flowdb.flow_repo import get_indices
from core.flowdb.schema import SCHEMA


class _FakeDb:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self.logger = MagicMock()

    def _get_conn(self):
        return self._conn

    def _get_session_id(self, session_id=None):
        return session_id or "s1"

    def _execute_with_retry(self, _operation_name, operation, _max_retries=3):
        return operation(self._conn)


def _legacy_get_indices(db, session_id=None, since=0, limit=None, since_id=None):
    if session_id is None:
        session_id = db._get_session_id(session_id)
        if session_id is None:
            return []

    if since_id:
        query = """
            SELECT * FROM flow_indices
            WHERE session_id = ? AND (msg_ts > ? OR (msg_ts = ? AND id > ?))
            ORDER BY msg_ts ASC, id ASC
        """
        params = [session_id, since, since, since_id]
    else:
        query = """
            SELECT * FROM flow_indices
            WHERE session_id = ? AND msg_ts >= ?
            ORDER BY msg_ts ASC, id ASC
        """
        params = [session_id, since]
    if limit:
        query += " LIMIT ?"
        params.append(limit)

    result = []
    for row in db._get_conn().execute(query, params).fetchall():
        item = dict(row)
        if item.get("hits"):
            try:
                item["hits"] = json.loads(item["hits"])
            except (json.JSONDecodeError, TypeError):
                item["hits"] = []
        else:
            item["hits"] = []
        result.append(item)
    return result


class TestFlowIndexCursor(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.execute(
            """
            INSERT INTO sessions(id, name, created_at, updated_at, is_active)
            VALUES ('s1', 's1', 0, 0, 1), ('s2', 's2', 0, 0, 0)
            """
        )
        self.db = _FakeDb(self.conn)

    def tearDown(self):
        self.conn.close()

    def _insert(self, flow_id: str, msg_ts: float, session_id="s1", url=None, hits=None):
        self.conn.execute(
            """
            INSERT INTO flow_indices(
                id, session_id, method, url, host, path, status,
                started_datetime, time, size, msg_ts, hits
            ) VALUES (?, ?, 'GET', ?, 'example.test', '/', 200, '', 0, 0, ?, ?)
            """,
            (
                flow_id,
                session_id,
                url or f"https://example.test/{flow_id}",
                msg_ts,
                json.dumps(hits) if hits is not None else None,
            ),
        )

    def test_live_snapshot_reads_the_tail_in_display_order(self):
        for fid in ("a", "b", "c"):
            self._insert(fid, 1)
        self._insert("d", 2)
        self._insert("other", 3, "s2")
        rows = get_indices(self.db, session_id="s1", limit=2, latest=True)
        self.assertEqual([row["id"] for row in rows], ["c", "d"])

    def _assert_same_rows(self, **kwargs):
        expected = _legacy_get_indices(self.db, **kwargs)
        actual = get_indices(self.db, **kwargs)
        self.assertEqual(actual, expected)
        return actual

    def _assert_pagination_matches_legacy(self, page_size):
        legacy_cursor = (0, "")
        actual_cursor = (0, "")
        pages = 0
        while True:
            legacy_kwargs = {
                "session_id": "s1",
                "since": legacy_cursor[0],
                "since_id": legacy_cursor[1] or None,
                "limit": page_size,
            }
            actual_kwargs = {
                "session_id": "s1",
                "since": actual_cursor[0],
                "since_id": actual_cursor[1] or None,
                "limit": page_size,
            }
            expected = _legacy_get_indices(self.db, **legacy_kwargs)
            actual = get_indices(self.db, **actual_kwargs)
            self.assertEqual(actual, expected)
            if not actual:
                break
            legacy_cursor = (expected[-1]["msg_ts"], expected[-1]["id"])
            actual_cursor = (actual[-1]["msg_ts"], actual[-1]["id"])
            pages += 1
            self.assertLess(pages, 100)
        return actual_cursor

    def test_exclusive_cursor_continues_through_a_shared_timestamp(self):
        for flow_id in ("a", "b", "c"):
            self._insert(flow_id, 5.0)
        self._insert("d", 6.0)

        first = self._assert_same_rows(session_id="s1", since=0, limit=2)
        self.assertEqual([row["id"] for row in first], ["a", "b"])

        last = first[-1]
        second = self._assert_same_rows(
            session_id="s1",
            since=last["msg_ts"],
            limit=2,
            since_id=last["id"],
        )
        self.assertEqual([row["id"] for row in second], ["c", "d"])

    def test_full_pages_empty_page_and_append_match_legacy(self):
        for index in range(6):
            self._insert(f"f{index}", 5.0, hits=[{"id": f"h{index}"}])

        cursor = self._assert_pagination_matches_legacy(page_size=2)
        self.assertEqual(cursor, (5.0, "f5"))
        self._insert("f6", 5.0)

        rows = self._assert_same_rows(
            session_id="s1", since=cursor[0], since_id=cursor[1], limit=2
        )
        self.assertEqual([row["id"] for row in rows], ["f6"])
        self.assertEqual(rows[0]["hits"], [])

    def test_zero_float_empty_id_and_unspecified_session_match_legacy(self):
        self._insert("zero-b", 0)
        self._insert("zero-a", 0.0)
        self._insert("float-a", 0.125)
        self._insert("other", 0.25, session_id="s2")

        initial = self._assert_same_rows(since=0, since_id="", limit=10)
        self.assertEqual(
            [row["id"] for row in initial], ["zero-a", "zero-b", "float-a"]
        )
        self._assert_same_rows(session_id=None, since=0, limit=10)
        self._assert_same_rows(session_id="missing", since=0, limit=10)
        self._assert_same_rows(
            session_id="s1", since=0.0, since_id="zero-a", limit=10
        )

    def test_deleted_cursor_and_cross_session_writes_match_legacy(self):
        for flow_id in ("a", "b", "c"):
            self._insert(flow_id, 5.0)
        first = self._assert_same_rows(session_id="s1", since=0, limit=1)
        cursor = first[-1]
        self.conn.execute("DELETE FROM flow_indices WHERE id = 'a'")
        self._insert("aa", 5.0, session_id="s2")

        rows = self._assert_same_rows(
            session_id="s1",
            since=cursor["msg_ts"],
            since_id=cursor["id"],
            limit=10,
        )
        self.assertEqual([row["id"] for row in rows], ["b", "c"])

    def test_cursor_query_uses_existing_composite_index(self):
        plan = self.conn.execute(
            """
            EXPLAIN QUERY PLAN
            SELECT * FROM flow_indices
            WHERE session_id = ? AND (msg_ts, id) > (?, ?)
            ORDER BY msg_ts ASC, id ASC
            """,
            ("s1", 5.0, "a"),
        ).fetchall()
        details = "\n".join(row[3] for row in plan)
        self.assertIn("idx_indices_session_ts_id", details)


if __name__ == "__main__":
    unittest.main()
