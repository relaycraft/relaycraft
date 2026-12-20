"""Flow storage and retrieval helpers for FlowDatabase."""

import json
import time
import uuid
from contextlib import contextmanager
from typing import Dict, List, Optional

from .body_storage import get_placeholder


def build_flow_data_clean(flow_data: Dict, req_ref: str, res_ref: str) -> str:
    """Serialize flow data for storage, replacing non-inline bodies with placeholders.

    Avoids the expensive json.loads(json.dumps(flow_data)) round-trip by only
    copying the body fields that need to be replaced.
    """
    from decimal import Decimal

    flow_copy = dict(flow_data)  # shallow copy of top level

    if req_ref != "inline":
        req = flow_data.get("request")
        if req and req.get("postData"):
            req_copy = dict(req)
            pd_copy = dict(req.get("postData"))
            pd_copy["text"] = get_placeholder(req_ref)
            req_copy["postData"] = pd_copy
            flow_copy["request"] = req_copy

    if res_ref != "inline":
        res = flow_data.get("response")
        if res and res.get("content"):
            res_copy = dict(res)
            ct_copy = dict(res.get("content"))
            ct_copy["text"] = get_placeholder(res_ref)
            res_copy["content"] = ct_copy
            flow_copy["response"] = res_copy

    def decimal_default(obj):
        if isinstance(obj, Decimal):
            return float(obj)
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

    return json.dumps(flow_copy, ensure_ascii=False, default=decimal_default)


@contextmanager
def _preparing_write(db, session_id, flow_id=None):
    """Protect files being prepared outside the SQL lock from orphan collection."""
    token = object()
    with db._lock:
        if flow_id:
            # A stream can finish after the active capture session has changed.
            owner = db._get_conn().execute(
                "SELECT session_id FROM flow_indices WHERE id = ?", (flow_id,)
            ).fetchone()
            if owner:
                session_id = owner[0]
        pending = db._pending_writes.setdefault(session_id, set())
        pending.add(token)
    try:
        yield session_id, pending
    finally:
        with db._lock:
            pending.remove(token)
            if not pending and db._pending_writes.get(session_id) is pending:
                del db._pending_writes[session_id]


def _prepare_flow(db, flow_data, session_id):
    flow_id = flow_data.get("id")
    if not isinstance(flow_id, str) or not flow_id.strip():
        raise ValueError("Imported flow is missing a valid id")
    index_data = extract_index(db, flow_data, session_id)
    req = flow_data.get("request") or {}
    res = flow_data.get("response") or {}
    req_body, req_ref = db._process_body(
        flow_id, session_id, (req.get("postData") or {}).get("text", ""), "request"
    )
    res_body, res_ref = db._process_body(
        flow_id, session_id, (res.get("content") or {}).get("text", ""), "response"
    )
    detail_json = build_flow_data_clean(flow_data, req_ref, res_ref)
    return flow_id, session_id, index_data, detail_json, req_body, req_ref, res_body, res_ref


def store_flow(db, flow_data: Dict, session_id: str = None, update_session_ts: bool = True) -> bool:
    """Store a flow with tiered body storage."""
    t0 = time.time()
    session_id = db._get_session_id(session_id)
    flow_id = flow_data.get("id")
    if not session_id or not flow_id:
        return False

    conn = db._get_conn()
    with _preparing_write(db, session_id, flow_id) as (session_id, pending):
        prepared = _prepare_flow(db, flow_data, session_id)
        with db._lock, conn:
            if db._pending_writes.get(session_id) is not pending:
                return False  # Session was cleared during preparation.
            insert_flow_rows(db, conn, *prepared)
            if update_session_ts:
                conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (time.time(), session_id),
                )
        db._last_write_ts = time.time()

    elapsed_ms = (time.time() - t0) * 1000
    if elapsed_ms > 200:
        db.logger.warning(f"store_flow SLOW ({elapsed_ms:.0f}ms): flow_id={flow_id}")

    db._maybe_cleanup()
    return True


def insert_flow_rows(
    db,
    conn,
    flow_id: str,
    session_id: str,
    index_data: Dict,
    detail_json: str,
    req_body,
    req_ref: str,
    res_body,
    res_ref: str,
    replace: bool = True,
):
    """Execute the INSERT statements for one flow (no commit, no lock)."""
    insert_sql = "INSERT OR REPLACE" if replace else "INSERT"
    conn.execute(
        f"""
        {insert_sql} INTO flow_indices (
            id, session_id, method, url, host, path, status, http_version,
            content_type, started_datetime, time, size, client_ip,
            app_name, app_display_name, pid, process_name,
            has_error, has_request_body, has_response_body,
            is_websocket, is_sse, websocket_frame_count, is_intercepted,
            hits, msg_ts
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            index_data["id"],
            index_data["session_id"],
            index_data["method"],
            index_data["url"],
            index_data["host"],
            index_data["path"],
            index_data["status"],
            index_data["http_version"],
            index_data["content_type"],
            index_data["started_datetime"],
            index_data["time"],
            index_data["size"],
            index_data["client_ip"],
            index_data.get("app_name", ""),
            index_data.get("app_display_name", ""),
            index_data.get("pid"),
            index_data.get("process_name", ""),
            index_data["has_error"],
            index_data["has_request_body"],
            index_data["has_response_body"],
            index_data["is_websocket"],
            index_data["is_sse"],
            index_data["websocket_frame_count"],
            index_data["is_intercepted"],
            index_data["hits"],
            index_data["msg_ts"],
        ),
    )

    detail_upsert = (
        """
        ON CONFLICT(id) DO UPDATE SET
            data = excluded.data,
            request_body_ref = excluded.request_body_ref,
            response_body_ref = excluded.response_body_ref
        WHERE flow_details.session_id = excluded.session_id
        """
        if replace
        else ""
    )
    result = conn.execute(
        f"""
        INSERT INTO flow_details
        (id, session_id, data, request_body_ref, response_body_ref)
        VALUES (?, ?, ?, ?, ?)
        {detail_upsert}
        """,
        (flow_id, session_id, detail_json, req_ref, res_ref),
    )

    if result.rowcount != 1:
        raise ValueError("Cannot move a flow between sessions")

    for body_type, body, ref, suffix in (
        ("request", req_body, req_ref, "req"),
        ("response", res_body, res_ref, "res"),
    ):
        conn.execute(
            "DELETE FROM flow_bodies WHERE flow_id = ? AND type = ?",
            (flow_id, body_type),
        )
        if ref == "compressed" and body:
            conn.execute(
                f"""
                {insert_sql} INTO flow_bodies
                (id, flow_id, session_id, type, data, original_size)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (f"{flow_id}_{suffix}", flow_id, session_id, body_type, body, len(body)),
            )


def _allocate_import_flow_id(conn, flow_id: str) -> str:
    while conn.execute("SELECT 1 FROM flow_indices WHERE id = ?", (flow_id,)).fetchone():
        flow_id = str(uuid.uuid4())
    return flow_id


def _remap_import_flow_id(flow_data: Dict, original_id: str, new_id: str) -> None:
    if original_id == new_id:
        return
    flow_data["id"] = new_id
    rc = flow_data.get("_rc") or {}
    for frame in rc.get("websocketFrames") or []:
        if not isinstance(frame, dict) or frame.get("flowId") != original_id:
            continue
        frame["flowId"] = new_id
        frame_id = frame.get("id")
        if isinstance(frame_id, str) and frame_id.startswith(f"{original_id}-"):
            frame["id"] = f"{new_id}{frame_id[len(original_id):]}"
    for event in rc.get("sseEvents") or []:
        if isinstance(event, dict) and event.get("flowId") == original_id:
            event["flowId"] = new_id


def store_flows_batch(db, flows: List[Dict], session_id: str, batch_size: int = 500) -> int:
    """Bulk-insert imported flows without replacing an existing global flow ID."""
    if not flows or not session_id:
        return 0
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")

    t0 = time.time()
    stored = 0

    for batch_start in range(0, len(flows), batch_size):
        batch = flows[batch_start : batch_start + batch_size]
        conn = db._get_conn()
        with _preparing_write(db, session_id) as (_, pending):
            prepared = [_prepare_flow(db, item, session_id) for item in batch]
            with db._lock, conn:
                if db._pending_writes.get(session_id) is not pending:
                    raise RuntimeError("Session cleared during import")
                # Resolve collisions at insert time, including rows committed
                # while this batch was being compressed.
                for item, row in zip(batch, prepared):
                    original_id, _, index, _, req_body, req_ref, res_body, res_ref = row
                    flow_id = _allocate_import_flow_id(conn, original_id)
                    if flow_id != original_id:
                        _remap_import_flow_id(item, original_id, flow_id)
                        index["id"] = flow_id
                        detail = build_flow_data_clean(item, req_ref, res_ref)
                        row = (flow_id, session_id, index, detail, req_body, req_ref, res_body, res_ref)
                    insert_flow_rows(db, conn, *row, replace=False)
            stored += len(batch)
            db._last_write_ts = time.time()

    if stored > 0:
        with db._lock:
            conn = db._get_conn()
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (time.time(), session_id),
            )
            conn.commit()

    elapsed_ms = (time.time() - t0) * 1000
    db.logger.info(
        f"store_flows_batch: {stored} flows stored in {elapsed_ms:.0f}ms "
        f"({len(flows)} total, batch_size={batch_size})"
    )
    return stored


def _index_content_type(req: Dict, res: Dict, flow_data: Dict) -> str:
    """Prefer gRPC request MIME when the HTTP response is not gRPC (e.g. 403 HTML)."""
    res_mime = (res.get("content") or {}).get("mimeType", "") or flow_data.get("contentType", "") or ""
    req_mime = (req.get("postData") or {}).get("mimeType", "") or ""
    if "grpc" in req_mime.lower() and "grpc" not in res_mime.lower():
        return req_mime
    return res_mime


def extract_index(db, flow_data: Dict, session_id: str) -> Dict:
    """Extract index fields from flow data."""
    from decimal import Decimal

    req = flow_data.get("request") or {}
    res = flow_data.get("response") or {}
    rc = flow_data.get("_rc") or {}
    parsed_url = req.get("_parsedUrl") or {}

    def to_float(v, default=0.0):
        if v is None:
            return default
        if isinstance(v, Decimal):
            return float(v)
        return v

    return {
        "id": flow_data.get("id"),
        "session_id": session_id,
        "method": req.get("method", ""),
        "url": req.get("url", ""),
        "host": parsed_url.get("host") or flow_data.get("host", ""),
        "path": parsed_url.get("path") or flow_data.get("path", ""),
        "status": to_float(res.get("status"), 0),
        "http_version": req.get("httpVersion", "") or flow_data.get("httpVersion", ""),
        "content_type": _index_content_type(req, res, flow_data),
        "started_datetime": flow_data.get("startedDateTime", ""),
        "time": to_float(flow_data.get("time"), 0),
        "size": to_float(
            (res.get("content") or {}).get("size", 0) or flow_data.get("size", 0),
            0,
        ),
        "client_ip": rc.get("clientIp", "") or flow_data.get("clientIp", ""),
        "app_name": rc.get("appName", "") or flow_data.get("appName", ""),
        "app_display_name": rc.get("appDisplayName", "") or flow_data.get("appDisplayName", ""),
        "pid": rc.get("pid") if isinstance(rc.get("pid"), int) else None,
        "process_name": rc.get("processName") or "",
        "has_error": 1 if rc.get("error") else 0,
        "has_request_body": 1 if (req.get("postData") or {}).get("text") else 0,
        "has_response_body": 1 if (res.get("content") or {}).get("text") else 0,
        "is_websocket": 1 if rc.get("isWebsocket") else 0,
        "is_sse": 1 if rc.get("isSse") else 0,
        "websocket_frame_count": to_float(rc.get("websocketFrameCount"), 0),
        "is_intercepted": 1 if (rc.get("intercept") or {}).get("intercepted") else 0,
        "hits": json.dumps(rc.get("hits", [])),
        "msg_ts": to_float(flow_data.get("msg_ts"), time.time()),
    }


def get_indices(
    db,
    session_id: str = None,
    since: float = 0,
    limit: int = None,
    since_id: str = None,
) -> List[Dict]:
    """Get flow indices for polling.

    With ``since_id``, the cursor is exclusive on ``(msg_ts, id)`` so a full
    page of rows that share one timestamp cannot be re-read forever, and rows
    past the limit are not skipped. Without it, ``msg_ts >= since`` is kept
    for the initial page.
    """
    import time as time_module

    t0 = time_module.time()

    if session_id is None:
        session_id = db._get_session_id(session_id)
        if session_id is None:
            return []

    def _query(conn):
        t1 = time_module.time()

        if since_id:
            query = """
                SELECT * FROM flow_indices
                WHERE session_id = ? AND (msg_ts, id) > (?, ?)
                ORDER BY msg_ts ASC, id ASC
            """
            params = [session_id, since, since_id]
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

        rows = conn.execute(query, params).fetchall()
        t2 = time_module.time()

        result = []
        for row in rows:
            item = dict(row)
            if item.get("hits"):
                try:
                    item["hits"] = json.loads(item["hits"])
                except (json.JSONDecodeError, TypeError):
                    item["hits"] = []
            else:
                item["hits"] = []
            result.append(item)
        t3 = time_module.time()

        total_ms = (t3 - t0) * 1000
        if total_ms > 100 or len(result) > 100:
            db.logger.info(
                f"get_indices ({total_ms:.0f}ms, {len(result)} rows): "
                f"session={(t1-t0)*1000:.0f}ms, "
                f"query={(t2-t1)*1000:.0f}ms, "
                f"parse={(t3-t2)*1000:.0f}ms"
            )

        return result

    return db._execute_with_retry("get_indices", _query)


def get_flow_seq(db, flow_id: str) -> Optional[int]:
    """Get sequence number for an existing flow, or None if not exists."""
    if not flow_id:
        return None
    conn = db._get_conn()
    row = conn.execute("SELECT seq FROM flow_indices WHERE id = ?", (flow_id,)).fetchone()
    return row["seq"] if row else None


def get_detail(db, flow_id: str) -> Optional[Dict]:
    """Get full flow detail, loading bodies as needed."""
    import time as time_module

    t0 = time_module.time()

    def _query(conn):
        t1 = time_module.time()
        row = conn.execute(
            """
            SELECT id, session_id, data, request_body_ref, response_body_ref
            FROM flow_details WHERE id = ?
            """,
            (flow_id,),
        ).fetchone()
        t2 = time_module.time()

        if not row:
            return None

        flow_data = json.loads(row["data"])
        session_id = row["session_id"]
        req_ref = row["request_body_ref"]
        res_ref = row["response_body_ref"]
        t3 = time_module.time()

        compressed_bodies = {}
        if req_ref == "compressed" or res_ref == "compressed":
            body_rows = conn.execute(
                """
                SELECT type, data FROM flow_bodies WHERE flow_id = ?
                """,
                (flow_id,),
            ).fetchall()
            for body_row in body_rows:
                compressed_bodies[body_row["type"]] = body_row["data"]
        t4 = time_module.time()

        if req_ref and req_ref != "inline":
            body = db._load_body(conn, flow_id, session_id, req_ref, "request", compressed_bodies)
            if body and flow_data.get("request", {}).get("postData"):
                flow_data["request"]["postData"]["text"] = body

        if res_ref and res_ref != "inline":
            body = db._load_body(conn, flow_id, session_id, res_ref, "response", compressed_bodies)
            if body and flow_data.get("response", {}).get("content"):
                flow_data["response"]["content"]["text"] = body
        t5 = time_module.time()

        total_ms = (t5 - t0) * 1000
        if total_ms > 100:
            db.logger.info(
                f"get_detail SLOW ({total_ms:.0f}ms): "
                f"conn={(t1-t0)*1000:.0f}ms, "
                f"query={(t2-t1)*1000:.0f}ms, "
                f"json={(t3-t2)*1000:.0f}ms, "
                f"bodies={(t4-t3)*1000:.0f}ms, "
                f"restore={(t5-t4)*1000:.0f}ms"
            )

        return flow_data

    with db._lock:
        return db._execute_with_retry("get_detail", _query)
