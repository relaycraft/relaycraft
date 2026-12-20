"""Query helpers for FlowDatabase."""

import gzip
import json
import zlib

from .search import make_text_checker


def get_flow_count(db, session_id: str = None) -> int:
    """Get total flow count for a session."""
    session_id = db._get_session_id(session_id)
    conn = db._get_conn()
    row = conn.execute(
        "SELECT COUNT(*) FROM flow_indices WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    return row[0] if row else 0


def search_by_body(
    db,
    keyword: str,
    body_type: str = "response",
    session_id: str = None,
    case_sensitive: bool = False,
) -> dict:
    """Search flow bodies for a keyword."""
    session_id = db._get_session_id(session_id)
    if not session_id or not keyword:
        return {"matches": [], "scanned": 0}

    check_text = make_text_checker(keyword, case_sensitive)
    body_ref_col = "request_body_ref" if body_type == "request" else "response_body_ref"
    body_json_path = (
        ("request", "postData", "text")
        if body_type == "request"
        else ("response", "content", "text")
    )

    def _query(conn):
        candidates = conn.execute(
            f"""
            SELECT fd.id, fd.data, fd.{body_ref_col} AS body_ref
            FROM flow_details fd
            JOIN flow_indices fi ON fd.id = fi.id
            WHERE fi.session_id = ?
              AND fd.{body_ref_col} IN ('inline', 'compressed')
            ORDER BY fi.msg_ts DESC
            LIMIT ?
            """,
            (session_id, db.BODY_SEARCH_SCAN_LIMIT),
        ).fetchall()

        compressed_ids = [r["id"] for r in candidates if r["body_ref"] == "compressed"]
        compressed_data: dict = {}
        if compressed_ids:
            placeholders = ",".join("?" * len(compressed_ids))
            rows = conn.execute(
                f"SELECT flow_id, data FROM flow_bodies "
                f"WHERE flow_id IN ({placeholders}) AND type = ?",
                compressed_ids + [body_type],
            ).fetchall()
            for row in rows:
                compressed_data[row["flow_id"]] = row["data"]

        k1, k2, k3 = body_json_path
        matches = []
        for candidate in candidates:
            fid = candidate["id"]
            try:
                if candidate["body_ref"] == "compressed":
                    raw = compressed_data.get(fid)
                    if raw is None:
                        continue
                    text = gzip.decompress(bytes(raw)).decode("utf-8", errors="replace")
                else:
                    data = json.loads(candidate["data"])
                    text = data.get(k1, {}).get(k2, {}).get(k3, "") or ""
                if text and check_text(text):
                    matches.append(fid)
            except Exception:
                pass

        return {"matches": matches, "scanned": len(candidates)}

    return db._execute_with_retry("search_by_body", _query)


def search_by_url(
    db,
    keyword: str,
    session_id: str = None,
    case_sensitive: bool = False,
) -> dict:
    """Search flow URLs (host, path, full URL) for a keyword."""
    session_id = db._get_session_id(session_id)
    if not session_id or not keyword:
        return {"matches": [], "scanned": 0}

    like_op = "" if case_sensitive else " COLLATE NOCASE"
    pattern = f"%{keyword}%"

    def _query(conn):
        rows = conn.execute(
            f"""
            SELECT id FROM flow_indices
            WHERE session_id = ?
              AND (url LIKE ?{like_op} OR host LIKE ?{like_op} OR path LIKE ?{like_op})
            ORDER BY msg_ts DESC
            LIMIT ?
            """,
            (session_id, pattern, pattern, pattern, db.BODY_SEARCH_SCAN_LIMIT),
        ).fetchall()

        matches = [row["id"] for row in rows]
        return {"matches": matches, "scanned": len(rows)}

    return db._execute_with_retry("search_by_url", _query)


def search_by_header(
    db,
    keyword: str,
    session_id: str = None,
    case_sensitive: bool = False,
) -> dict:
    """Search flow headers for a keyword."""
    session_id = db._get_session_id(session_id)
    if not session_id or not keyword:
        return {"matches": [], "scanned": 0}

    check_text = make_text_checker(keyword, case_sensitive)

    def _query(conn):
        rows = conn.execute(
            """
            SELECT fd.id, fd.data
            FROM flow_details fd
            JOIN flow_indices fi ON fd.id = fi.id
            WHERE fi.session_id = ?
            ORDER BY fi.msg_ts DESC
            LIMIT ?
            """,
            (session_id, db.BODY_SEARCH_SCAN_LIMIT),
        ).fetchall()

        matches = []
        for row in rows:
            try:
                data = json.loads(row["data"])
                req_headers = data.get("request", {}).get("headers", [])
                res_headers = data.get("response", {}).get("headers", [])
                for h in req_headers + res_headers:
                    if check_text(str(h.get("name", ""))) or check_text(str(h.get("value", ""))):
                        matches.append(row["id"])
                        break
            except Exception:
                pass

        return {"matches": matches, "scanned": len(rows)}

    return db._execute_with_retry("search_by_header", _query)


def search_loaded_flows(db, session_id, flow_ids, filters, case_sensitive=False):
    """Search exactly the supplied list window. Missing data cannot prove an exclusion."""
    session_id = db._get_session_id(session_id)
    if not isinstance(flow_ids, list) or len(flow_ids) > db.BODY_SEARCH_SCAN_LIMIT:
        raise ValueError("Invalid search window")
    if not isinstance(filters, dict):
        raise ValueError("Invalid search filters")

    def normalize(text):
        return text if case_sensitive else text.lower()

    groups = {}
    for field in ("header", "request", "response"):
        terms = filters.get(field) or []
        if terms:
            groups[field] = [
                (normalize(term["value"]), bool(term.get("negative"))) for term in terms
            ]

    def match_group(terms, check):
        positive = [value for value, negative in terms if not negative]
        return (not positive or any(check(value) for value in positive)) and not any(
            check(value) for value, negative in terms if negative
        )

    def check_row(row):
        data = json.loads(row["data"])
        for field, terms in groups.items():
            if field == "header":
                headers = [
                    (str(h["name"]), normalize(str(h.get("value", ""))))
                    for side in ("request", "response")
                    for h in (data.get(side) or {}).get("headers") or []
                ]

                def matches_header(value):
                    key, sep, text = value.partition(":")
                    if sep:
                        return any(k.lower() == key.lower() and text in v for k, v in headers)
                    return any(value in normalize(k) or value in v for k, v in headers)

                if not match_group(terms, matches_header):
                    return False
                continue

            message = data.get(field) or {}
            ref = row[field + "_body_ref"]
            if message.get("_bodyStatus") or ref not in ("inline", "compressed"):
                return None
            if ref == "compressed":
                blob = row[field + "_data"]
                if blob is None:
                    return None
                text = gzip.decompress(blob).decode("utf-8")
            else:
                key = "postData" if field == "request" else "content"
                content = message.get(key) or {}
                text = content.get("text") or ""
                # Some HAR writers include sizes but omit the payload entirely.
                if not text and (message.get("bodySize", 0) > 0 or content.get("size", 0) > 0):
                    return None
            text = normalize(text)
            if not match_group(terms, lambda value: value in text):
                return False
        return True

    def _query(conn):
        matches = []
        checked = []
        columns = []
        joins = []
        for field in ("request", "response"):
            if field in groups:
                columns.append(f", {field}.data AS {field}_data")
                joins.append(
                    f"LEFT JOIN flow_bodies {field} ON {field}.flow_id = fd.id "
                    f"AND {field}.type = '{field}'"
                )
        # Keep the requested primary keys as the outer loop. Without statistics
        # SQLite can otherwise walk the entire session for every small batch.
        for start in range(0, len(flow_ids), 400):
            chunk = flow_ids[start:start + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""SELECT fd.id, fd.data, fd.request_body_ref, fd.response_body_ref
                           {''.join(columns)}
                    FROM flow_details fd CROSS JOIN flow_indices fi ON fi.id = fd.id
                    {' '.join(joins)}
                    WHERE fi.session_id = ? AND fd.id IN ({placeholders})""",
                [session_id, *chunk],
            )
            for row in rows:
                try:
                    match = check_row(row)
                except (ValueError, AttributeError, KeyError, TypeError, OSError, EOFError, zlib.error):
                    continue
                if match is not None:
                    checked.append(row["id"])
                if match:
                    matches.append(row["id"])
        return {"matches": matches, "checked": checked, "scanned": len(checked)}

    return db._execute_with_retry("search_loaded_flows", _query)
