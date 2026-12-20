"""Flow export helpers for FlowDatabase."""

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Dict, List

from .body_storage import restore_bodies


def _restore_flow(db, conn, row, compressed_bodies) -> Dict:
    flow_data = json.loads(row["data"])
    restore_bodies(db, conn, row, flow_data, compressed_bodies, strict=True)
    return flow_data


def _iter_flows(db, session_id: str = None, batch_size: int = 200):
    session_id = db._get_session_id(session_id)
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")

    with db._lock:
        conn = db._get_conn()
        if not conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone():
            raise ValueError("Session not found")
        cursor_ts = None
        cursor_id = None
        while True:
            cursor_clause = ""
            params = [session_id]
            if cursor_id is not None:
                cursor_clause = "AND (fi.msg_ts, fi.id) > (?, ?)"
                params.extend([cursor_ts, cursor_id])
            params.append(batch_size)
            rows = conn.execute(
                f"""
                SELECT
                    fi.id, fi.session_id, fd.data,
                    fd.request_body_ref, fd.response_body_ref, fi.msg_ts
                FROM flow_indices fi
                LEFT JOIN flow_details fd ON fd.id = fi.id AND fd.session_id = fi.session_id
                WHERE fi.session_id = ? {cursor_clause}
                ORDER BY fi.msg_ts ASC, fi.id ASC
                LIMIT ?
                """,
                params,
            ).fetchall()
            if not rows:
                break

            flow_ids = [
                row["id"] for row in rows
                if "compressed" in (row["request_body_ref"], row["response_body_ref"])
            ]
            compressed_bodies = {}
            if flow_ids:
                placeholders = ",".join("?" for _ in flow_ids)
                for body in conn.execute(
                    f"SELECT flow_id, type, data FROM flow_bodies "
                    f"WHERE session_id = ? AND flow_id IN ({placeholders})",
                    [session_id, *flow_ids],
                ):
                    compressed_bodies.setdefault(body["flow_id"], {})[body["type"]] = body["data"]
            for row in rows:
                if row["data"] is None:
                    raise RuntimeError(f"Missing detail for flow {row['id']}")
                yield _restore_flow(db, conn, row, compressed_bodies.get(row["id"]))

            cursor_ts = rows[-1]["msg_ts"]
            cursor_id = rows[-1]["id"]
            if len(rows) < batch_size:
                break


def get_all_flows(db, session_id: str = None) -> List[Dict]:
    """Get all flows for export with every persisted body reference restored."""
    return list(_iter_flows(db, session_id=session_id))


def _session_metadata(metadata, flow_count, size_bytes):
    inner_meta = metadata.get("metadata", {}) if metadata else {}
    return {
        "createdAt": inner_meta.get("createdAt", int(time.time() * 1000)),
        "duration": inner_meta.get("duration", 0),
        "flowCount": flow_count,
        "sizeBytes": size_bytes,
        "clientInfo": inner_meta.get("clientInfo"),
        "networkCondition": inner_meta.get("networkCondition"),
        "viewState": inner_meta.get("viewState"),
    }


def export_to_file_iter(
    db,
    file_path: str,
    session_id: str = None,
    format: str = "har",
    metadata: Dict = None,
    progress_callback=None,
    batch_size: int = 200,
):
    """Export a consistent session snapshot and atomically replace the target."""
    if format not in ("har", "session"):
        raise ValueError(f"Unsupported export format: {format}")

    session_id = db._get_session_id(session_id)
    target = Path(file_path)
    temp_file = None
    temp_path = None
    try:
        with db._lock:
            conn = db._get_conn()
            total, size_bytes = conn.execute(
                """
                SELECT COUNT(*), COALESCE(SUM(size), 0) FROM flow_indices
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
            temp_file = tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            )
            temp_path = Path(temp_file.name)
            with temp_file:
                if format == "har":
                    temp_file.write(
                        '{"log":{"version":"1.2","creator":{"name":"RelayCraft","version":"1.0"},"entries":['
                    )
                else:
                    session_obj = {
                        "id": metadata.get("id", "") if metadata else "",
                        "name": metadata.get("name", "") if metadata else "",
                        "description": metadata.get("description") if metadata else None,
                        "metadata": _session_metadata(metadata, total, size_bytes),
                    }
                    header = json.dumps(session_obj, ensure_ascii=False)
                    temp_file.write(header[:-1] + ',"flows":[')

                current = 0
                incomplete = 0
                for flow_data in _iter_flows(
                    db, session_id=session_id, batch_size=batch_size
                ):
                    if current:
                        temp_file.write(",")
                    temp_file.write(json.dumps(flow_data, ensure_ascii=False))
                    current += 1
                    if any((flow_data.get(side) or {}).get("_bodyStatus") for side in ("request", "response")):
                        incomplete += 1
                    if progress_callback and current % 1000 == 0:
                        progress_callback(current, total)

                temp_file.write("]}}" if format == "har" else "]}")
                temp_file.flush()
                os.fsync(temp_file.fileno())

            if current != total:
                raise RuntimeError(f"Export incomplete: wrote {current} of {total} flows")
            if progress_callback:
                progress_callback(total, total)
            os.replace(temp_path, target)
            temp_path = None
            return incomplete
    finally:
        if temp_file is not None and not temp_file.closed:
            temp_file.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
