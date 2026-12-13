from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "swiftops.db"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS simulation_runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    scenario_id TEXT,
    engine_name TEXT NOT NULL,
    seed INTEGER NOT NULL,
    demand_fingerprint TEXT NOT NULL,
    config_json TEXT NOT NULL,
    kpis_json TEXT NOT NULL,
    result_summary_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_simulation_runs_created_at
ON simulation_runs(created_at DESC);
"""


class SQLiteRunStore:
    """Lightweight SQLite persistence for simulation runs and KPIs."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._memory_conn: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
        else:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self._memory_conn is not None:
            return self._memory_conn
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(_SCHEMA_SQL)
                conn.commit()
            finally:
                if self._memory_conn is None:
                    conn.close()

    def save_run(
        self,
        *,
        run_id: str,
        scenario_id: str | None,
        engine_name: str,
        seed: int,
        demand_fingerprint: str,
        config: dict[str, Any],
        kpis: dict[str, Any],
        result_summary: dict[str, Any],
    ) -> dict[str, Any]:
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO simulation_runs (
                        run_id,
                        created_at,
                        scenario_id,
                        engine_name,
                        seed,
                        demand_fingerprint,
                        config_json,
                        kpis_json,
                        result_summary_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        created_at,
                        scenario_id,
                        engine_name,
                        seed,
                        demand_fingerprint,
                        json.dumps(config, sort_keys=True),
                        json.dumps(kpis, sort_keys=True),
                        json.dumps(result_summary, sort_keys=True),
                    ),
                )
                conn.commit()
            finally:
                if self._memory_conn is None:
                    conn.close()
        return {
            "run_id": run_id,
            "created_at": created_at,
            "scenario_id": scenario_id,
            "engine_name": engine_name,
            "seed": seed,
            "demand_fingerprint": demand_fingerprint,
        }

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM simulation_runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
            finally:
                if self._memory_conn is None:
                    conn.close()
        if row is None:
            return None
        return self._row_to_dict(row)

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM simulation_runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            finally:
                if self._memory_conn is None:
                    conn.close()
        return [self._row_to_dict(row) for row in rows]

    def close(self) -> None:
        if self._memory_conn is not None:
            self._memory_conn.close()
            self._memory_conn = None

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "created_at": row["created_at"],
            "scenario_id": row["scenario_id"],
            "engine_name": row["engine_name"],
            "seed": row["seed"],
            "demand_fingerprint": row["demand_fingerprint"],
            "config": json.loads(row["config_json"]),
            "kpis": json.loads(row["kpis_json"]),
            "result_summary": json.loads(row["result_summary_json"]),
        }
