#!/usr/bin/env python3
"""Benchmark legacy and composite-key Flow index cursor queries on temporary data."""

import argparse
import json
import math
import os
import platform
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
ADDONS_DIR = os.path.dirname(CURRENT_DIR)
sys.path.append(ADDONS_DIR)

from core.flowdb.schema import SCHEMA

BASE_TS = 1_700_000_000.0
POLL_LIMIT = 10_000


def _git_revision():
    repo_dir = Path(__file__).resolve().parents[3]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _create_database(db_path, row_count, distribution, seed, analyze=False):
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(
        """
        INSERT INTO sessions(id, name, created_at, updated_at, is_active)
        VALUES ('s1', 'benchmark', ?, ?, 1)
        """,
        (BASE_TS, BASE_TS),
    )
    rng = random.Random(seed)

    def rows():
        for index in range(row_count):
            if distribution == "uniform":
                msg_ts = BASE_TS + index * 0.001
            else:
                msg_ts = BASE_TS + (index // 1000) * 0.001
            flow_id = f"flow-{index:08d}"
            yield (
                flow_id,
                "s1",
                "GET",
                f"https://example.test/{index}",
                "example.test",
                f"/{index}",
                rng.choice((200, 200, 200, 201, 204, 404)),
                "",
                0,
                rng.randrange(0, 100_000),
                msg_ts,
            )

    insert_sql = """
        INSERT INTO flow_indices(
            id, session_id, method, url, host, path, status,
            started_datetime, time, size, msg_ts
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    batch = []
    for row in rows():
        batch.append(row)
        if len(batch) == 5000:
            conn.executemany(insert_sql, batch)
            batch.clear()
    if batch:
        conn.executemany(insert_sql, batch)
    conn.commit()
    if analyze:
        conn.execute("ANALYZE")
        conn.commit()
    return conn


def _scenario(conn, row_count, name):
    if name == "initial_5000":
        return {
            "name": name,
            "where": "session_id = ? AND msg_ts >= ?",
            "legacy_where": "session_id = ? AND msg_ts >= ?",
            "params": ["s1", 0],
            "legacy_params": ["s1", 0],
            "limit": 5000,
        }

    offsets = {"tail_empty": 0, "tail_1": 1, "tail_200": 200}
    offset = offsets[name]
    if row_count <= offset:
        raise ValueError(f"{name} requires more than {offset} rows")
    cursor = conn.execute(
        """
        SELECT msg_ts, id FROM flow_indices
        WHERE session_id = 's1'
        ORDER BY msg_ts DESC, id DESC
        LIMIT 1 OFFSET ?
        """,
        (offset,),
    ).fetchone()
    msg_ts, flow_id = cursor
    return {
        "name": name,
        "where": "session_id = ? AND (msg_ts, id) > (?, ?)",
        "legacy_where": "session_id = ? AND (msg_ts > ? OR (msg_ts = ? AND id > ?))",
        "params": ["s1", msg_ts, flow_id],
        "legacy_params": ["s1", msg_ts, msg_ts, flow_id],
        "limit": POLL_LIMIT,
    }


def _sql(where, limit):
    return f"""
        SELECT * FROM flow_indices
        WHERE {where}
        ORDER BY msg_ts ASC, id ASC
        LIMIT {int(limit)}
    """


def _measure(conn, sql, params):
    started = time.perf_counter_ns()
    rows = conn.execute(sql, params).fetchall()
    elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
    return elapsed_ms, rows


def _stats(samples):
    ordered = sorted(samples)
    p95_index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return {
        "median_ms": round(statistics.median(samples), 6),
        "p95_ms": round(ordered[p95_index], 6),
    }


def _benchmark_scenario(conn, scenario, warmup, iterations, repeats):
    candidate_sql = _sql(scenario["where"], scenario["limit"])
    legacy_sql = _sql(scenario["legacy_where"], scenario["limit"])
    _, expected = _measure(conn, legacy_sql, scenario["legacy_params"])
    _, actual = _measure(conn, candidate_sql, scenario["params"])
    if actual != expected:
        raise AssertionError(f"Query result mismatch in {scenario['name']}")

    for index in range(warmup):
        queries = (
            (legacy_sql, scenario["legacy_params"]),
            (candidate_sql, scenario["params"]),
        )
        if index % 2:
            queries = tuple(reversed(queries))
        for sql, params in queries:
            _measure(conn, sql, params)

    rounds = []
    for repeat in range(repeats):
        samples = {"legacy": [], "candidate": []}
        for iteration in range(iterations):
            queries = (
                ("legacy", legacy_sql, scenario["legacy_params"]),
                ("candidate", candidate_sql, scenario["params"]),
            )
            if (iteration + repeat) % 2:
                queries = tuple(reversed(queries))
            for label, sql, params in queries:
                elapsed_ms, _ = _measure(conn, sql, params)
                samples[label].append(elapsed_ms)
        legacy_stats = _stats(samples["legacy"])
        candidate_stats = _stats(samples["candidate"])
        reduction = 0.0
        if legacy_stats["median_ms"] > 0:
            reduction = 100 * (
                1 - candidate_stats["median_ms"] / legacy_stats["median_ms"]
            )
        rounds.append(
            {
                "repeat": repeat + 1,
                "legacy": legacy_stats,
                "candidate": candidate_stats,
                "median_reduction_pct": round(reduction, 2),
            }
        )

    return {
        "scenario": scenario["name"],
        "returned_rows": len(actual),
        "legacy_plan": [
            row[3]
            for row in conn.execute(
                f"EXPLAIN QUERY PLAN {legacy_sql}", scenario["legacy_params"]
            )
        ],
        "candidate_plan": [
            row[3]
            for row in conn.execute(
                f"EXPLAIN QUERY PLAN {candidate_sql}", scenario["params"]
            )
        ],
        "rounds": rounds,
    }


def run_benchmark(args):
    report = {
        "build": _git_revision(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "seed": args.seed,
        "analyze": args.analyze,
        "warmup": args.warmup,
        "iterations": args.iterations,
        "repeats": args.repeats,
        "cases": [],
    }
    for row_count in args.rows:
        for distribution in args.distributions:
            with tempfile.TemporaryDirectory(
                prefix="relaycraft-flow-index-benchmark-"
            ) as temp_dir:
                db_path = os.path.join(temp_dir, "traffic.db")
                conn = _create_database(
                    db_path, row_count, distribution, args.seed, analyze=args.analyze
                )
                try:
                    scenarios = [
                        _benchmark_scenario(
                            conn,
                            _scenario(conn, row_count, name),
                            args.warmup,
                            args.iterations,
                            args.repeats,
                        )
                        for name in (
                            "initial_5000",
                            "tail_empty",
                            "tail_1",
                            "tail_200",
                        )
                    ]
                    report["cases"].append(
                        {
                            "rows": row_count,
                            "distribution": distribution,
                            "scenarios": scenarios,
                        }
                    )
                finally:
                    conn.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, nargs="+", default=[10_000, 100_000, 1_000_000])
    parser.add_argument(
        "--distributions",
        nargs="+",
        choices=("uniform", "dense"),
        default=["uniform", "dense"],
    )
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="Run ANALYZE after data generation to benchmark an existing SQLite statistics state.",
    )
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=50)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if any(value < 201 for value in args.rows):
        parser.error("--rows values must be greater than 200")
    if min(args.warmup, args.iterations, args.repeats) < 1:
        parser.error("--warmup, --iterations and --repeats must be positive")
    print(json.dumps(run_benchmark(args), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
