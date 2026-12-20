"""Body storage helpers for flow persistence."""

import gzip
import os
import uuid
import zlib
from pathlib import Path
from typing import Dict, Optional, Tuple


def process_body(
    body_dir: str,
    flow_id: str,
    session_id: str,
    body: str,
    body_type: str,
    config: object,
) -> Tuple[Optional[bytes], str]:
    """
    Process body for storage.

    Returns: (compressed_data_or_None, storage_ref)
    """
    if not body:
        return None, "inline"

    size = len(body.encode("utf-8"))

    # Too large - skip
    if size > config.MAX_PERSIST_SIZE:
        return None, f"skipped:{size}"

    # Small - inline
    if size < config.COMPRESS_THRESHOLD:
        return None, "inline"

    # Medium - compress to BLOB
    if size < config.FILE_THRESHOLD:
        compressed = gzip.compress(body.encode("utf-8"))
        return compressed, "compressed"

    # Large - store as a new generation so failed DB commits keep old references valid.
    direction = {"request": "req", "response": "res"}.get(body_type)
    if direction is None:
        raise ValueError(f"Unknown body type: {body_type}")
    filename = f"body_{direction}_{uuid.uuid4().hex}.dat"
    session_dir = Path(body_dir) / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    filepath = session_dir / filename
    temp_path = session_dir / f".{filename}.tmp"
    try:
        with gzip.open(temp_path, "wt", encoding="utf-8", newline="") as f:
            f.write(body)
        os.replace(temp_path, filepath)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    return None, f"file:{filename}"


def get_placeholder(ref: str) -> str:
    """Get placeholder text for non-inline body."""
    if ref == "compressed":
        return "__COMPRESSED__"
    if ref.startswith("file:"):
        return "__FILE__"
    if ref.startswith("skipped:"):
        size = int(ref.split(":")[1])
        return f"<Body too large: {size // 1024 // 1024}MB>"
    return "__UNKNOWN__"


def load_body(
    conn,
    body_dir: str,
    flow_id: str,
    session_id: str,
    ref: str,
    body_type: str,
    compressed_bodies: Dict = None,
) -> Optional[str]:
    """Load body from inline/compressed/file storage."""
    if ref == "inline":
        return None

    if ref == "compressed":
        # Use pre-loaded bodies if available.
        if compressed_bodies and body_type in compressed_bodies:
            return gzip.decompress(compressed_bodies[body_type]).decode("utf-8")

        row = conn.execute(
            """
            SELECT data FROM flow_bodies
            WHERE flow_id = ? AND type = ?
            """,
            (flow_id, body_type),
        ).fetchone()

        if row:
            return gzip.decompress(row["data"]).decode("utf-8")
        return None

    if ref.startswith("file:"):
        filename = ref[5:]
        filepath = Path(body_dir) / session_id / filename

        if filepath.exists():
            with gzip.open(filepath, "rt", encoding="utf-8", newline="") as f:
                return f.read()
        return None

    return None


def restore_bodies(db, conn, row, flow, compressed, *, strict=False):
    """Use reference metadata, never the payload text, to identify missing bodies."""
    request = row["request_body_ref"]
    response = row["response_body_ref"]
    shared = request and request.startswith("file:") and request == response
    for direction, key, ref in (
        ("request", "postData", request), ("response", "content", response)
    ):
        if not ref or ref == "inline":
            continue
        message = flow.get(direction) or {}
        container = message.get(key)
        if not isinstance(container, dict):
            raise ValueError(f"Missing {direction} body container for flow {row['id']}")

        if shared:
            status = "ambiguous"
        elif ref.startswith("skipped:"):
            status = "skipped"
        else:
            try:
                body = db._load_body(conn, row["id"], row["session_id"], ref, direction, compressed)
            except (OSError, EOFError, UnicodeError, zlib.error):
                if strict:
                    raise
                body = None
            if body is not None:
                container["text"] = body
                continue
            if strict:
                raise ValueError(f"Unavailable {direction} body for flow {row['id']}: {ref}")
            status = "missing"

        # No placeholders in replayable data. HAR extensions survive round trips.
        container["text"] = ""
        message["_bodyStatus"] = status
        if not isinstance(flow.get("_rc"), dict):
            flow["_rc"] = {}
        flow["_rc"]["bodyTruncated"] = True
