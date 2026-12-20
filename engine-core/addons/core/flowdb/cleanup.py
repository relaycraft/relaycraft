"""Cleanup and maintenance helpers for FlowDatabase."""

import json
import os
import re
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .schema import Config


def _chunked(items: Sequence[str], size: int = 500) -> List[List[str]]:
    if not items:
        return []
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


def _delete_flows(conn, flow_ids: Sequence[str]) -> int:
    if not flow_ids:
        return 0

    deleted = 0
    for chunk in _chunked(list(flow_ids), 500):
        placeholders = ",".join("?" for _ in chunk)
        conn.execute(f"DELETE FROM flow_bodies WHERE flow_id IN ({placeholders})", chunk)
        conn.execute(f"DELETE FROM flow_details WHERE id IN ({placeholders})", chunk)
        conn.execute(f"DELETE FROM flow_indices WHERE id IN ({placeholders})", chunk)
        deleted += len(chunk)
    return deleted


def get_import_retention(metadata) -> Tuple[bool, Optional[float]]:
    """Return whether cleanup must wait and the local import completion time."""
    if not metadata:
        return False, None
    try:
        parsed = json.loads(metadata) if isinstance(metadata, str) else metadata
    except (TypeError, json.JSONDecodeError):
        return False, None
    if not isinstance(parsed, dict):
        return False, None

    imported_at = parsed.get("importedAt")
    if (
        isinstance(imported_at, (int, float))
        and not isinstance(imported_at, bool)
        and imported_at > 0
    ):
        imported_ts = imported_at / 1000.0
    else:
        imported_ts = None
    pending = parsed.get("status") in ("importing", "error") and imported_ts is None
    return pending, imported_ts


def run_wal_checkpoint(db, mode: str = "PASSIVE"):
    """Run WAL checkpoint."""
    valid_wal_modes = {"PASSIVE", "TRUNCATE", "RESTART", "FULL"}
    mode = mode.upper()
    if mode not in valid_wal_modes:
        db.logger.warning(f"Invalid WAL checkpoint mode: {mode}, falling back to PASSIVE")
        mode = "PASSIVE"

    try:
        # Serialize checkpoint with normal writers to avoid lock contention.
        with db._lock:
            conn = db._get_conn()
            result = conn.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()
            if result:
                busy, log_pages, checkpointed = result[0], result[1], result[2]
                if mode == "TRUNCATE":
                    db.logger.info(
                        f"WAL TRUNCATE checkpoint: busy={busy}, "
                        f"log={log_pages}, checkpointed={checkpointed}"
                    )
                elif busy > 0:
                    db.logger.debug(f"WAL PASSIVE checkpoint busy: {result}")
    except sqlite3.Error as e:
        db.logger.warning(f"WAL checkpoint ({mode}) error: {e}")


def run_cleanup(db):
    """Clean up old data and enforce total flow limit."""
    # Serialize cleanup with writes; avoids concurrent write transactions
    # from cleanup thread and capture path on separate SQLite connections.
    with db._lock:
        conn = db._get_conn()
        cleanup_start = time.time()
        deleted_flows = 0
        deleted_sessions = 0
        # No filesystem deletion until the entire cleanup transaction commits.
        pending_imports = set()
        with conn:
            age_threshold = time.time() - Config.MAX_FLOW_AGE_DAYS * 86400
            sessions = conn.execute("SELECT id, metadata FROM sessions").fetchall()
            for row in sessions:
                sid = row["id"]
                pending, imported_at = get_import_retention(row["metadata"])
                if pending or sid in db._pending_writes:
                    pending_imports.add(sid)
                    continue
                if Config.MAX_FLOW_AGE_DAYS <= 0:
                    continue
                if imported_at is not None and imported_at >= age_threshold:
                    continue
                # Fetch only expired IDs using the session/time index.
                cutoff = "" if imported_at is not None else " AND msg_ts < ?"
                args = (sid,) if imported_at is not None else (sid, age_threshold)
                while True:
                    rows = conn.execute(
                        "SELECT id FROM flow_indices WHERE session_id = ?" + cutoff + " LIMIT 500",
                        args,
                    ).fetchall()
                    if not rows:
                        break
                    deleted_flows += _delete_flows(conn, [item["id"] for item in rows])

            total_count = conn.execute("SELECT COUNT(*) FROM flow_indices").fetchone()[0]
            excess = total_count - Config.MAX_TOTAL_FLOWS
            if excess > 0:
                # Preserve the original cutoff. Never substitute another session
                # when a pending import is among the oldest rows.
                rows = conn.execute(
                    "SELECT id, session_id FROM flow_indices ORDER BY msg_ts ASC LIMIT ?",
                    (excess,),
                ).fetchall()
                deleted_flows += _delete_flows(
                    conn, [row["id"] for row in rows if row["session_id"] not in pending_imports]
                )

            conn.execute("""
                UPDATE sessions SET flow_count = (
                    SELECT COUNT(*) FROM flow_indices WHERE session_id = sessions.id
                )
            """)
            expired_sessions = [
                row["id"] for row in conn.execute(
                    "SELECT id FROM sessions WHERE id != 'default' AND is_active = 0 AND flow_count = 0"
                ) if row["id"] not in pending_imports
            ]
            conn.executemany("DELETE FROM sessions WHERE id = ?", [(sid,) for sid in expired_sessions])

        deleted_sessions = len(expired_sessions)
        for sid in expired_sessions:
            delete_body_files(db, sid)
        delete_unreferenced_body_files(db)

        db_size_mb = 0
        try:
            db_size_mb = os.path.getsize(db.db_path) / (1024 * 1024)
            if db_size_mb > Config.MAX_DB_SIZE_MB:
                db.logger.warning(
                    f"Database size ({db_size_mb:.1f}MB) exceeds "
                    f"limit ({Config.MAX_DB_SIZE_MB}MB)."
                )
                db.push_notification(
                    title_key="database.notifications.storage_warning_title",
                    message_key="database.notifications.storage_warning_msg",
                    params={"size_mb": f"{db_size_mb:.0f}"},
                    n_type="warning",
                    priority="high",
                )
        except Exception as e:
            db.logger.debug(f"DB size check failed: {e}")

        checkpoint_result = None
        try:
            checkpoint_result = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            if checkpoint_result and checkpoint_result[0] > 0:
                db.logger.debug(f"WAL checkpoint partial: {checkpoint_result}")
        except Exception as e:
            db.logger.debug(f"WAL checkpoint failed: {e}")

        try:
            conn.execute("PRAGMA optimize")
        except Exception as e:
            db.logger.debug(f"PRAGMA optimize failed: {e}")

        integrity_ok = True
        if db_size_mb < 1000:
            try:
                result = conn.execute("PRAGMA quick_check").fetchone()
                integrity_ok = result[0] == "ok" if result else False
                if not integrity_ok:
                    db.logger.error(f"Database integrity check failed: {result}")
            except Exception as e:
                db.logger.debug(f"Integrity check failed: {e}")


        if deleted_flows > max(1000, total_count * 0.1):
            db.logger.info(f"Running VACUUM after deleting {deleted_flows} flows...")
            try:
                conn.execute("VACUUM")
                conn.commit()
            except Exception as e:
                db.logger.error(f"VACUUM failed: {e}")

        cleanup_time = (time.time() - cleanup_start) * 1000
        db.logger.info(
            f"Cleanup: deleted {deleted_sessions} sessions, {deleted_flows} flows "
            f"in {cleanup_time:.0f}ms "
            f"(db={db_size_mb:.0f}MB, integrity={'ok' if integrity_ok else 'FAIL'})"
        )

        if deleted_flows > 0 or deleted_sessions > 0:
            db.push_notification(
                title_key="database.notifications.cleanup_title",
                message_key="database.notifications.cleanup_msg",
                params={"flows": deleted_flows, "sessions": deleted_sessions},
                n_type="info",
                priority="low",
            )


def delete_body_files(db, session_id: str):
    """Remove a committed, cleared session directory under the writer lock."""
    if not session_id or Path(session_id).name != session_id or session_id in (".", ".."):
        return
    session_dir = Path(db.body_dir) / session_id
    try:
        shutil.rmtree(session_dir)
    except FileNotFoundError:
        pass
    except OSError as e:
        db.logger.warning(f"Could not remove body directory {session_dir}: {e}")


def delete_unreferenced_body_files(db) -> int:
    """Collect unreferenced generations per directory under the writer lock."""
    body_path = Path(db.body_dir)
    deleted = 0
    for directory in body_path.glob("*"):
        if not directory.is_dir() or directory.is_symlink() or directory.name in db._pending_writes:
            continue
        rows = db._get_conn().execute(
            """SELECT request_body_ref, response_body_ref FROM flow_details
               WHERE session_id = ? AND
                 (request_body_ref LIKE 'file:%' OR response_body_ref LIKE 'file:%')""",
            (directory.name,),
        )
        referenced = {ref[5:] for row in rows for ref in row if ref and ref.startswith("file:")}
        for filepath in directory.glob("*.dat"):
            if not re.fullmatch(r".+_(?:[rs]|req|res|(?:req|res)_[0-9a-f]{32})\.dat", filepath.name):
                continue
            if filepath.name in referenced:
                continue
            try:
                filepath.unlink()
                deleted += 1
            except OSError as e:
                db.logger.debug(f"Failed to delete unreferenced body file {filepath}: {e}")
    return deleted


def clear_session(db, session_id: str = None):
    """Clear a session, invalidating any writes that started before the clear."""
    session_id = db._get_session_id(session_id)
    if not session_id:
        return
    with db._lock:
        conn = db._get_conn()
        with conn:
            conn.execute("DELETE FROM flow_bodies WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM flow_details WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM flow_indices WHERE session_id = ?", (session_id,))
            updated = conn.execute(
                "UPDATE sessions SET flow_count = 0, total_size = 0, updated_at = ? WHERE id = ?",
                (time.time(), session_id),
            )
        if updated.rowcount:
            db._pending_writes.pop(session_id, None)
            delete_body_files(db, session_id)


def get_stats(db) -> Dict:
    """Get database statistics."""
    conn = db._get_conn()
    sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    total_flows = conn.execute("SELECT COUNT(*) FROM flow_indices").fetchone()[0]
    total_size = conn.execute("SELECT COALESCE(SUM(size), 0) FROM flow_indices").fetchone()[0]

    db_size = os.path.getsize(db.db_path) if os.path.exists(db.db_path) else 0

    body_size = 0
    body_path = Path(db.body_dir)
    if body_path.exists():
        for f in body_path.rglob("*.dat"):
            body_size += f.stat().st_size

    return {
        "sessions": sessions,
        "total_flows": total_flows,
        "total_size": total_size,
        "db_size": db_size,
        "body_files_size": body_size,
        "disk_usage": db_size + body_size,
    }


def vacuum(db, full: bool = False):
    """Run VACUUM to reclaim space and defragment database."""
    with db._lock:
        conn = db._get_conn()

        if not full:
            try:
                result = conn.execute("PRAGMA freelist_count").fetchone()
                free_pages = result[0] if result else 0
                result = conn.execute("PRAGMA page_count").fetchone()
                total_pages = result[0] if result else 1
                if free_pages / total_pages < 0.2:
                    db.logger.info(f"VACUUM skipped: only {free_pages}/{total_pages} free pages")
                    return
            except Exception as e:
                db.logger.debug(f"VACUUM prerequisite check failed: {e}")

        db.logger.info("Starting VACUUM...")
        start_time = time.time()
        try:
            conn.execute("VACUUM")
            conn.commit()
            elapsed = time.time() - start_time
            new_size_mb = os.path.getsize(db.db_path) / (1024 * 1024)
            db.logger.info(
                f"VACUUM completed in {elapsed:.1f}s, "
                f"database size: {new_size_mb:.1f}MB"
            )
        except Exception as e:
            db.logger.error(f"VACUUM failed: {e}")


def reindex(db):
    """Rebuild all indexes to fix potential corruption and improve performance."""
    with db._lock:
        conn = db._get_conn()
        db.logger.info("Starting REINDEX...")
        start_time = time.time()

        try:
            conn.execute("REINDEX")
            conn.commit()
            elapsed = time.time() - start_time
            db.logger.info(f"REINDEX completed in {elapsed:.1f}s")
        except Exception as e:
            db.logger.error(f"REINDEX failed: {e}")
