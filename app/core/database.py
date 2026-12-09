from pathlib import Path

import aiosqlite

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS measurements (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    device_measurement_id TEXT UNIQUE,
    device_result_id      TEXT,
    port                  INTEGER NOT NULL,
    status                TEXT NOT NULL,
    device_status         TEXT,
    parameters            TEXT NOT NULL,
    created_at            TEXT NOT NULL,
    started_at            TEXT,
    deadline              TEXT,
    finished_at           TEXT,
    progress              REAL NOT NULL DEFAULT 0.0,
    fetch_attempts        INTEGER NOT NULL DEFAULT 0,
    error_code            TEXT,
    error_message         TEXT,
    external_ref_json     TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_measurement
    ON measurements((1))
    WHERE status IN ('PENDING', 'RUNNING', 'FETCHING_RESULT');

CREATE INDEX IF NOT EXISTS idx_measurements_port
    ON measurements(port);

CREATE INDEX IF NOT EXISTS idx_measurements_status
    ON measurements(status);

CREATE INDEX IF NOT EXISTS idx_measurements_created_at
    ON measurements(created_at DESC);

CREATE TABLE IF NOT EXISTS results (
    measurement_id     INTEGER PRIMARY KEY
                       REFERENCES measurements(id) ON DELETE CASCADE,
    cidm_json          TEXT NOT NULL,
    sor_blob           BLOB NOT NULL,
    length_m           REAL,
    loss_db            REAL,
    global_verdict     TEXT,
    analysis_status    TEXT,
    has_fault          INTEGER,
    has_error          INTEGER,
    wavelength_nm      REAL,
    pulse_ns           REAL,
    range_m            REAL,
    injection_level_db REAL,
    live_fiber_power   TEXT,
    event_count        INTEGER,
    created_at         TEXT NOT NULL
);
"""


async def open_database(db_path: Path | str) -> aiosqlite.Connection:
    """Open SQLite connection, apply PRAGMAs, and ensure schema exists."""
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)

    conn = await aiosqlite.connect(path_str)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA foreign_keys = ON;")
    await conn.execute("PRAGMA journal_mode = WAL;")
    await conn.execute("PRAGMA busy_timeout = 5000;")
    await conn.executescript(SCHEMA_SQL)
    cursor = await conn.execute("PRAGMA table_info(measurements)")
    measurement_columns = {row["name"] for row in await cursor.fetchall()}
    if "external_ref_json" not in measurement_columns:
        await conn.execute(
            "ALTER TABLE measurements ADD COLUMN external_ref_json TEXT"
        )
    await conn.commit()
    return conn


async def close_database(conn: aiosqlite.Connection) -> None:
    """Close the SQLite connection."""
    await conn.close()
