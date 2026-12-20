import json
import traceback
from typing import Any

from ..flowdb import (
    create_session,
    store_flows_batch,
    update_session_flow_count,
    update_session_import_status,
)
from ..har_converters import normalize_har_entries
from .errors import JSON_HEADERS


def _archive_items(fh, array_path: str):
    """Distinguish an empty array from a missing or wrongly typed collection."""
    import ijson

    for prefix, event, _ in ijson.parse(fh):
        if prefix == array_path or (array_path == "flows" and not prefix and event == "start_array"):
            if event != "start_array":
                break
            # Rewind only the header so the native parser streams the payload directly.
            fh.seek(0)
            return ijson.items(fh, f"{prefix}.item" if prefix else "item")
    raise ValueError(f"Expected an array at {array_path}")


def _mark_import_error(monitor: Any, session_id: Any, error: Exception) -> None:
    if not session_id:
        return
    try:
        update_session_import_status(monitor.db, session_id, "error", str(error))
    except Exception as inner_error:
        monitor.logger.debug(f"Failed to update session error status: {inner_error}")


def _handle_import_session(monitor: Any, flow: Any, Response: Any) -> None:
    try:
        from datetime import datetime
        import time

        if flow.request.method == "POST":
            data = json.loads(flow.request.content.decode("utf-8"))
            flows = data.get("flows") if isinstance(data, dict) else data
            if not isinstance(flows, list):
                flow.response = Response.make(400, b'{"error":"Expected a flows array"}', JSON_HEADERS)
                return

            if isinstance(data, list):
                session_name = f"Imported Session ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})"
                session_description = ""
                session_metadata = {"type": "session_import", "status": "importing"}
                session_created_at = None
            else:
                session_name = data.get("name") or f"Imported Session ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})"
                session_description = data.get("description") or ""
                session_metadata = data.get("metadata") or {}
                session_metadata["type"] = "session_import"
                session_metadata["status"] = "importing"
                metadata_created = (session_metadata or {}).get("createdAt")
                session_created_at = metadata_created / 1000.0 if metadata_created else None

            for idx, item in enumerate(flows):
                if not item.get("msg_ts"):
                    if item.get("startedDateTime"):
                        try:
                            from datetime import datetime as dt

                            dt_str = item["startedDateTime"].replace("Z", "+00:00")
                            item["msg_ts"] = dt.fromisoformat(dt_str).timestamp()
                        except Exception:
                            item["msg_ts"] = time.time() + idx * 0.001
                    else:
                        item["msg_ts"] = time.time() + idx * 0.001

            session_id = create_session(
                monitor.db,
                name=session_name,
                description=session_description,
                metadata=session_metadata,
                is_active=False,
                created_at=session_created_at,
            )

            stored = store_flows_batch(monitor.db, flows, session_id=session_id)
            if stored != len(flows):
                raise RuntimeError(f"Import incomplete: stored {stored} of {len(flows)} flows")
            update_session_flow_count(monitor.db, session_id)
            update_session_import_status(monitor.db, session_id, "ready")

            indices = monitor._build_session_indices(flows)
            json_str = json.dumps({"session_id": session_id, "indices": indices}, ensure_ascii=False)
            flow.response = Response.make(
                200,
                json_str.encode("utf-8"),
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
        else:
            flow.response = Response.make(405, b"Method Not Allowed", {"Access-Control-Allow-Origin": "*"})
    except Exception as e:
        tb = traceback.format_exc()
        monitor.logger.error(f"Import session error: {tb}")
        _mark_import_error(monitor, locals().get("session_id"), e)
        flow.response = Response.make(500, str(e).encode("utf-8"), {"Access-Control-Allow-Origin": "*"})


def _handle_import_session_file(monitor: Any, flow: Any, Response: Any) -> None:
    try:
        from datetime import datetime
        import os as _os

        if flow.request.method == "POST":
            req_data = json.loads(flow.request.content.decode("utf-8"))
            file_path = req_data.get("path")
            if not file_path:
                flow.response = Response.make(
                    400,
                    b'{"error": "Missing path"}',
                    {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
                )
                return

            try:
                file_path = _os.path.abspath(file_path)
            except Exception as e:
                monitor.logger.debug(f"Path normalization failed, using raw path: {e}")

            if not file_path.lower().endswith(".relay"):
                flow.response = Response.make(
                    400,
                    b'{"error": "Invalid file type. Only .relay allowed"}',
                    {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
                )
                return

            if not _os.path.exists(file_path):
                flow.response = Response.make(
                    404,
                    b'{"error": "File not found"}',
                    {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
                )
                return

            import ijson
            import threading
            import time

            session_name = f"Imported Session ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})"
            session_description = ""
            session_metadata = {"type": "session_import", "status": "importing"}
            session_created_at = None

            try:
                with open(file_path, "rb") as fh:
                    parser = ijson.parse(fh)
                    for prefix, event, value in parser:
                        if prefix == "name" and event == "string":
                            session_name = value
                        elif prefix == "description" and event == "string":
                            session_description = value
                        elif prefix == "flows" or event == "start_array":
                            break
            except Exception as e:
                monitor.logger.warning(f"Fast metadata parse failed, using defaults: {e}")

            session_id = create_session(
                monitor.db,
                name=session_name,
                description=session_description,
                metadata=session_metadata,
                is_active=False,
                created_at=session_created_at,
            )

            def stream_import_worker() -> None:
                try:
                    with open(file_path, "rb") as fh:
                        flows_stream = _archive_items(fh, "flows")

                        batch = []
                        batch_size = 500
                        count = 0
                        stored_count = 0

                        for item in flows_stream:
                            if not item.get("msg_ts"):
                                if item.get("startedDateTime"):
                                    try:
                                        from datetime import datetime as dt

                                        dt_str = item["startedDateTime"].replace("Z", "+00:00")
                                        item["msg_ts"] = dt.fromisoformat(dt_str).timestamp()
                                    except Exception:
                                        item["msg_ts"] = time.time() + count * 0.001
                                else:
                                    item["msg_ts"] = time.time() + count * 0.001

                            batch.append(item)
                            count += 1

                            if len(batch) >= batch_size:
                                stored_count += store_flows_batch(
                                    monitor.db, batch, session_id=session_id
                                )
                                batch = []
                                time.sleep(0.01)

                        if batch:
                            stored_count += store_flows_batch(
                                monitor.db, batch, session_id=session_id
                            )

                        if stored_count != count:
                            raise RuntimeError(
                                f"Import incomplete: stored {stored_count} of {count} flows"
                            )
                        update_session_flow_count(monitor.db, session_id)
                        update_session_import_status(monitor.db, session_id, "ready")

                except Exception as e:
                    monitor.logger.error(f"Background stream import failed: {traceback.format_exc()}")
                    try:
                        update_session_import_status(monitor.db, session_id, "error", str(e))
                    except Exception as inner_e:
                        monitor.logger.debug(f"Failed to update session error status: {inner_e}")

            t = threading.Thread(target=stream_import_worker, name=f"ImportWorker-{session_id}", daemon=True)
            t.start()

            json_str = json.dumps({"session_id": session_id, "status": "importing"}, ensure_ascii=False)
            flow.response = Response.make(
                200,
                json_str.encode("utf-8"),
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
        else:
            flow.response = Response.make(405, b"Method Not Allowed", {"Access-Control-Allow-Origin": "*"})
    except Exception as e:
        tb = traceback.format_exc()
        monitor.logger.error(f"Import session file error: {tb}")
        flow.response = Response.make(500, str(e).encode("utf-8"), {"Access-Control-Allow-Origin": "*"})


def _handle_import_har(monitor: Any, flow: Any, Response: Any) -> None:
    try:
        from datetime import datetime

        if flow.request.method == "POST":
            har_data = json.loads(flow.request.content.decode("utf-8"))
            log = har_data.get("log") if isinstance(har_data, dict) else None
            entries = log.get("entries") if isinstance(log, dict) else None
            if not isinstance(entries, list):
                flow.response = Response.make(400, b'{"error":"Expected a log.entries array"}', JSON_HEADERS)
                return

            session_id = create_session(
                monitor.db,
                name=f"Imported HAR ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})",
                description="",
                metadata={"type": "har_import", "status": "importing"},
                is_active=False,
            )

            flows, indices = normalize_har_entries(entries)
            if store_flows_batch(monitor.db, flows, session_id=session_id) != len(entries):
                raise RuntimeError("Incomplete HAR import")
            update_session_flow_count(monitor.db, session_id)
            update_session_import_status(monitor.db, session_id, "ready")

            json_str = json.dumps({"session_id": session_id, "indices": indices}, ensure_ascii=False)
            flow.response = Response.make(
                200,
                json_str.encode("utf-8"),
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
        else:
            flow.response = Response.make(405, b"Method Not Allowed", {"Access-Control-Allow-Origin": "*"})
    except Exception as e:
        tb = traceback.format_exc()
        monitor.logger.error(f"Import HAR error: {tb}")
        _mark_import_error(monitor, locals().get("session_id"), e)
        flow.response = Response.make(500, str(e).encode("utf-8"), {"Access-Control-Allow-Origin": "*"})


def _handle_import_har_file(monitor: Any, flow: Any, Response: Any) -> None:
    try:
        from datetime import datetime
        import os as _os
        import threading

        if flow.request.method == "POST":
            req_data = json.loads(flow.request.content.decode("utf-8"))
            file_path = req_data.get("path")
            if not file_path:
                flow.response = Response.make(
                    400,
                    b'{"error": "Missing path"}',
                    {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
                )
                return

            try:
                file_path = _os.path.abspath(file_path)
            except Exception as e:
                monitor.logger.debug(f"Path normalization failed, using raw path: {e}")

            if not file_path.lower().endswith(".har"):
                flow.response = Response.make(
                    400,
                    b'{"error": "Invalid file type. Only .har allowed"}',
                    {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
                )
                return

            if not _os.path.exists(file_path):
                flow.response = Response.make(
                    404,
                    b'{"error": "File not found"}',
                    {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
                )
                return

            session_id = create_session(
                monitor.db,
                name=f"Imported HAR ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})",
                description="",
                metadata={"type": "har_import", "status": "importing"},
                is_active=False,
            )

            def stream_har_worker() -> None:
                try:
                    import time

                    with open(file_path, "rb") as fh:
                        entries_stream = _archive_items(fh, "log.entries")

                        batch = []
                        batch_size = 500

                        for entry in entries_stream:
                            batch.append(entry)

                            if len(batch) >= batch_size:
                                flows, _ = normalize_har_entries(batch)
                                if store_flows_batch(monitor.db, flows, session_id=session_id) != len(batch):
                                    raise RuntimeError("Incomplete HAR import")
                                batch = []
                                time.sleep(0.01)

                        if batch:
                            flows, _ = normalize_har_entries(batch)
                            if store_flows_batch(monitor.db, flows, session_id=session_id) != len(batch):
                                raise RuntimeError("Incomplete HAR import")

                        update_session_flow_count(monitor.db, session_id)
                        update_session_import_status(monitor.db, session_id, "ready")

                except Exception as e:
                    monitor.logger.error(f"Background HAR stream import failed: {traceback.format_exc()}")
                    try:
                        update_session_import_status(monitor.db, session_id, "error", str(e))
                    except Exception as inner_e:
                        monitor.logger.debug(f"Failed to update session error status: {inner_e}")

            t = threading.Thread(target=stream_har_worker, name=f"ImportHARWorker-{session_id}", daemon=True)
            t.start()

            json_str = json.dumps({"session_id": session_id, "status": "importing"}, ensure_ascii=False)
            flow.response = Response.make(
                200,
                json_str.encode("utf-8"),
                {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            )
        else:
            flow.response = Response.make(405, b"Method Not Allowed", {"Access-Control-Allow-Origin": "*"})
    except Exception as e:
        tb = traceback.format_exc()
        monitor.logger.error(f"Import HAR file error: {tb}")
        flow.response = Response.make(500, str(e).encode("utf-8"), {"Access-Control-Allow-Origin": "*"})
