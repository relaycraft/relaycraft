import json
from typing import Any, Callable

from ..flowdb import get_detail, get_indices
from .. import sse_processor
from .errors import JSON_HEADERS, make_error_response


def _format_indices(db_indices):
    indices = []
    for idx in db_indices:
        indices.append(
            {
                "id": idx.get("id"),
                "method": idx.get("method", ""),
                "url": idx.get("url", ""),
                "host": idx.get("host", ""),
                "path": idx.get("path", ""),
                "status": idx.get("status", 0),
                "httpVersion": idx.get("http_version", ""),
                "contentType": idx.get("content_type", ""),
                "startedDateTime": idx.get("started_datetime", ""),
                "time": idx.get("time", 0),
                "size": idx.get("size", 0),
                "clientIp": idx.get("client_ip", ""),
                "appName": idx.get("app_name", ""),
                "appDisplayName": idx.get("app_display_name", ""),
                "pid": idx.get("pid"),
                "processName": idx.get("process_name", "") or "",
                "hasError": bool(idx.get("has_error")),
                "hasRequestBody": bool(idx.get("has_request_body")),
                "hasResponseBody": bool(idx.get("has_response_body")),
                "isWebsocket": bool(idx.get("is_websocket")),
                "isSse": bool(idx.get("is_sse")),
                "websocketFrameCount": idx.get("websocket_frame_count", 0),
                "isIntercepted": bool(idx.get("is_intercepted")),
                "hits": idx.get("hits", []),
                "msg_ts": idx.get("msg_ts"),
            }
        )

    return indices


def _handle_session_indices(monitor, flow, Response):
    """Read the visible session without draining notifications or moving a cursor."""
    session_id = flow.request.query.get("session_id")
    if not session_id:
        flow.response = Response.make(400, b'{"error":"Missing session id"}', JSON_HEADERS)
        return
    active = monitor.db._get_session_id() == session_id
    rows = get_indices(monitor.db, session_id=session_id, limit=5000, latest=active)
    payload = {"indices": _format_indices(rows), "is_active": active}
    flow.response = Response.make(200, json.dumps(payload, ensure_ascii=False).encode(), JSON_HEADERS)


def _handle_poll(monitor: Any, flow: Any, Response: Any, safe_json_default: Callable[[Any], str]) -> None:
    try:
        query = flow.request.query
        try:
            since_param = query.get("since", "0")
            if not since_param:
                since_param = "0"
            since_ts = float(since_param)
        except ValueError:
            since_ts = 0.0

        limit_param = query.get("limit")
        limit_val = int(limit_param) if limit_param and int(limit_param) > 0 else 10000

        since_id = query.get("since_id") or None
        session_id_param = query.get("session_id", None)
        db_indices = get_indices(
            monitor.db,
            session_id=session_id_param,
            since=since_ts,
            limit=limit_val,
            since_id=since_id,
        )

        indices = _format_indices(db_indices)

        # Cursor is the last row in (msg_ts, id) order, not the max timestamp.
        # Rows that share that timestamp and sort after this id still need to
        # be delivered on the next poll.
        server_ts = since_ts
        server_id = since_id or ""
        if indices:
            last = indices[-1]
            server_ts = last.get("msg_ts") or since_ts
            server_id = last.get("id") or ""

        response_data = {
            "indices": indices,
            "server_ts": server_ts,
            "server_id": server_id,
            "notifications": monitor.db.drain_notifications(),
        }
        writing_session = monitor.db._get_session_id()
        if isinstance(writing_session, str):
            response_data["writing_session_id"] = writing_session
        json_str = json.dumps(response_data, default=safe_json_default, ensure_ascii=False)
        flow.response = Response.make(
            200,
            json_str.encode("utf-8"),
            {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
        )
        flow.response.status_code = 200
        flow.response.reason = b"OK"

    except Exception as e:
        flow.response = make_error_response(Response, e, monitor, "poll", safe_json_default)


def _handle_detail(monitor: Any, flow: Any, Response: Any, safe_json_default: Callable[[Any], str]) -> None:
    try:
        query = flow.request.query
        flow_id = query.get("id", "")

        if not flow_id:
            flow.response = Response.make(
                400,
                b'{"error": "Missing flow id"}',
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
            return

        flow_data = get_detail(monitor.db, flow_id)
        if not flow_data:
            flow.response = Response.make(
                404,
                b'{"error": "Flow not found"}',
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
            return

        json_str = json.dumps(flow_data, default=safe_json_default, ensure_ascii=False)
        flow.response = Response.make(
            200,
            json_str.encode("utf-8"),
            {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
        )

    except Exception as e:
        flow.response = make_error_response(Response, e, monitor, "detail", safe_json_default)


def _handle_sse(monitor: Any, flow: Any, Response: Any, safe_json_default: Callable[[Any], str]) -> None:
    try:
        query = flow.request.query
        flow_id = query.get("flow_id", "")
        if not flow_id:
            flow.response = Response.make(
                400,
                b'{"error": "Missing flow_id"}',
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
            return

        try:
            since_seq = int(query.get("since_seq", "0") or "0")
        except ValueError:
            since_seq = 0

        try:
            limit = int(query.get("limit", str(monitor._sse_default_limit)) or str(monitor._sse_default_limit))
        except ValueError:
            limit = monitor._sse_default_limit

        payload = sse_processor.get_sse_events(monitor, flow_id, since_seq=since_seq, limit=limit)
        json_str = json.dumps(payload, default=safe_json_default, ensure_ascii=False)
        flow.response = Response.make(
            200,
            json_str.encode("utf-8"),
            {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
        )
    except Exception as e:
        flow.response = make_error_response(Response, e, monitor, "sse", safe_json_default)


def _handle_ws_inject(monitor: Any, flow: Any, Response: Any) -> None:
    try:
        if flow.request.method != "POST":
            flow.response = Response.make(
                405,
                b'{"ok": false, "code": "invalid_payload", "message": "POST required"}',
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
            return

        try:
            raw = flow.request.content.decode("utf-8") if flow.request.content else ""
            data = json.loads(raw) if raw else {}
        except Exception as e:
            body = json.dumps(
                {"ok": False, "code": "invalid_payload", "message": f"Invalid JSON: {e}"},
                ensure_ascii=False,
            )
            flow.response = Response.make(
                400,
                body.encode("utf-8"),
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
            return

        flow_id = data.get("flowId") or data.get("flow_id") or ""
        frame_type = data.get("type", "text")
        payload = data.get("payload", "")

        from .. import ws_handler
        status, body_dict = ws_handler.inject_ws_frame(monitor, flow_id, frame_type, payload)
        body_json = json.dumps(body_dict, ensure_ascii=False)
        flow.response = Response.make(
            status,
            body_json.encode("utf-8"),
            {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
        )
    except Exception as e:
        flow.response = make_error_response(
            Response,
            e,
            monitor,
            "ws_inject",
            None,
            {"ok": False, "code": "engine_error", "message": str(e)},
        )
