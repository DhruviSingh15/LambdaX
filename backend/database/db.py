import sqlite3
import os
import time
from typing import Dict, Any, List, Optional
import uuid
import datetime

DB_PATH = "lambdax.db"

def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=60.0)
    conn.execute('pragma journal_mode=wal')
    conn.execute('pragma synchronous=NORMAL')
    conn.execute('pragma busy_timeout=60000')
    conn.row_factory = sqlite3.Row
    return conn

def _migrate_scheduler_decisions(conn):
    """Safely adds new telemetry columns to an existing scheduler_decisions table."""
    new_columns = [
        ("predicted_rps",       "REAL    DEFAULT 0.0"),
        ("queue_length",        "INTEGER DEFAULT 0"),
        ("queue_pressure",      "REAL    DEFAULT 0.0"),
        ("sla_status",          "TEXT    DEFAULT ''"),
        ("active_containers",   "INTEGER DEFAULT 0"),
        ("warm_containers",     "INTEGER DEFAULT 0"),
        ("available_capacity",  "INTEGER DEFAULT 0"),
        ("containers_added",    "INTEGER DEFAULT 0"),
        ("containers_removed",  "INTEGER DEFAULT 0"),
    ]
    cursor = conn.cursor()
    # SQLite doesn't support IF NOT EXISTS for ALTER TABLE, so check pragma
    cursor.execute("PRAGMA table_info(scheduler_decisions)")
    existing = {row[1] for row in cursor.fetchall()}
    for col_name, col_def in new_columns:
        if col_name not in existing:
            try:
                cursor.execute(f"ALTER TABLE scheduler_decisions ADD COLUMN {col_name} {col_def}")
            except Exception:
                pass  # Column already exists or table doesn't exist yet
    conn.commit()



def init_db():
    conn = get_connection()
    cursor = conn.cursor()
    
    # Functions Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS functions (
        id TEXT PRIMARY KEY,
        name TEXT UNIQUE NOT NULL,
        image TEXT NOT NULL,
        memory_mb INTEGER,
        sla_ms INTEGER,
        max_containers INTEGER,
        max_warm_containers INTEGER,
        idle_timeout_seconds INTEGER,
        scheduling_policy TEXT DEFAULT 'reactive',
        min_containers INTEGER DEFAULT 0,
        queue_threshold INTEGER DEFAULT 0,
        created_at TEXT
    )
    """)

    # Containers Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS containers (
        id TEXT PRIMARY KEY,
        container_id TEXT NOT NULL,
        function_id TEXT NOT NULL,
        state TEXT NOT NULL,
        created_at TEXT,
        started_at TEXT,
        last_used_at TEXT,
        last_state_change_at TEXT,
        FOREIGN KEY (function_id) REFERENCES functions (id)
    )
    """)

    # Invocations Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS invocations (
        id TEXT PRIMARY KEY,
        function_id TEXT NOT NULL,
        container_id TEXT,
        timestamp TEXT,
        queue_entered_at TEXT,
        queue_exit_at TEXT,
        queue_time_ms REAL,
        cold_start BOOLEAN,
        startup_time_ms REAL,
        execution_time_ms REAL,
        total_latency_ms REAL,
        sla_ms INTEGER,
        sla_met BOOLEAN,
        status TEXT,
        scheduling_policy TEXT,
        FOREIGN KEY (function_id) REFERENCES functions (id)
    )
    """)

    # Scheduler Decisions Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS scheduler_decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        function_id TEXT NOT NULL,
        timestamp REAL,
        action TEXT,
        target_containers INTEGER,
        reason TEXT,
        confidence REAL,
        -- Forecast signal --
        predicted_demand REAL,        -- containers (capacity estimator output)
        predicted_rps REAL,           -- raw predicted RPS
        -- Queue signal --
        queue_length INTEGER,
        queue_pressure REAL,
        expected_wait_ms REAL,
        -- SLA signal --
        sla_margin_ms REAL,
        sla_status TEXT,
        -- Capacity signal --
        active_containers INTEGER,
        warm_containers INTEGER,
        available_capacity INTEGER,
        -- Resource signal --
        estimated_cost REAL,
        -- Change accounting --
        containers_added INTEGER DEFAULT 0,
        containers_removed INTEGER DEFAULT 0,
        FOREIGN KEY (function_id) REFERENCES functions (id)
    )
    """)

    # Migration: add new columns to existing scheduler_decisions tables
    _migrate_scheduler_decisions(conn)


    # Clear containers on startup (to simulate fresh state if Docker is clean)
    # Actually, we should probably just sync it, but for Phase 2 we can start fresh.
    cursor.execute("DELETE FROM containers")
    
    conn.commit()
    conn.close()

def execute_write(query: str, params: tuple = ()):
    retries = 10
    for attempt in range(retries):
        conn = get_connection()
        try:
            with conn:
                conn.execute(query, params)
            return True
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < retries - 1:
                time.sleep(0.5)
            else:
                raise
        finally:
            conn.close()
    raise Exception("Database locked too long")

def execute_read(query: str, params: tuple = ()) -> List[Dict[str, Any]]:
    retries = 10
    for attempt in range(retries):
        conn = get_connection()
        try:
            with conn:
                cursor = conn.execute(query, params)
                return [dict(row) for row in cursor.fetchall()]
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < retries - 1:
                time.sleep(0.5)
            else:
                raise
        finally:
            conn.close()
    raise Exception("Database locked too long")

def execute_read_one(query: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
    retries = 10
    for attempt in range(retries):
        conn = get_connection()
        try:
            with conn:
                cursor = conn.execute(query, params)
                row = cursor.fetchone()
                return dict(row) if row else None
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < retries - 1:
                time.sleep(0.5)
            else:
                raise
        finally:
            conn.close()
    raise Exception("Database locked too long")
