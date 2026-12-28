from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from threading import Lock, local
from typing import Any

from deepsafety.security import current_principal


MODEL_CONSTANTS_SEED: dict[str, tuple[str, ...]] = {
    "dispersion.gaussian_puff_ground": ("shared.pi",),
    "dispersion.gaussian_puff_screening_radius": ("shared.pi",),
    "fire.flammability_limits": (
        "shared.absolute_zero_offset_c",
        "shared.reference_temperature_c",
    ),
    "fire.point_source_heat_flux": (
        "shared.pi",
        "fire.default_radiative_fraction",
        "fire.default_atmospheric_transmissivity",
    ),
    "fire.point_source_heat_flux_radius": (
        "shared.pi",
        "fire.default_radiative_fraction",
        "fire.default_atmospheric_transmissivity",
    ),
}


_DB_LOCK = Lock()
_THREAD_STATE = local()
_LOCK_TIMEOUT_S = 30.0
_MAX_LISTED_ROUTES = 100

# Tables whose rows belong to one principal. Child tables are reached through their parent.
OWNED_TABLES = (
    "scenarios",
    "analyses",
    "simulations",
    "heatmaps",
    "fault_trees",
    "mocs",
    "reports",
    "jobs",
    "pipeline_routes",
)


def _read_json(filename: str) -> dict[str, Any]:
    data_path = files("deepsafety").joinpath("data", filename)
    return json.loads(data_path.read_text(encoding="utf-8"))


def _database_path() -> str:
    configured = os.environ.get("DEEPSAFETY_DB_PATH")
    if configured:
        return configured
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    directory = base / "deepsafety"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return str(directory / "deepsafety.sqlite3")


def _create_private_file(path: str) -> None:
    """Create new files with private permissions inside an operator-controlled directory."""
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    os.close(os.open(path, flags, 0o600))


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _connect(database_path: str) -> sqlite3.Connection:
    if database_path != ":memory:":
        _create_private_file(database_path)
    connection = sqlite3.connect(database_path, timeout=_LOCK_TIMEOUT_S)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_connection() -> sqlite3.Connection:
    """Return this thread's connection.

    One connection per thread keeps concurrent requests out of each other's transactions.
    """
    connection = getattr(_THREAD_STATE, "connection", None)
    if connection is None:
        connection = _connect(_database_path())
        initialize_database(connection)
        _THREAD_STATE.connection = connection
    return connection


def initialize_database(connection: sqlite3.Connection | None = None) -> None:
    conn = connection or get_connection()
    with _DB_LOCK:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS constants (
                name TEXT PRIMARY KEY,
                value REAL NOT NULL,
                unit TEXT NOT NULL,
                description TEXT NOT NULL,
                physical_meaning TEXT,
                source TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS model_constants (
                model_id TEXT NOT NULL,
                constant_name TEXT NOT NULL,
                PRIMARY KEY (model_id, constant_name),
                FOREIGN KEY (constant_name) REFERENCES constants(name) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS idempotency_keys (
                scope TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                resource_id TEXT,
                response_json TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                PRIMARY KEY (scope, idempotency_key)
            );

            CREATE TABLE IF NOT EXISTS scenarios (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                status TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                model_profile_json TEXT NOT NULL,
                scenario_mode TEXT NOT NULL,
                inputs_json TEXT NOT NULL,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS scenario_versions (
                scenario_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                PRIMARY KEY (scenario_id, version),
                FOREIGN KEY (scenario_id) REFERENCES scenarios(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                scenario_id TEXT NOT NULL,
                analysis_type TEXT NOT NULL,
                status TEXT NOT NULL,
                outputs_json TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                FOREIGN KEY (scenario_id) REFERENCES scenarios(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS simulations (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                scenario_id TEXT NOT NULL,
                status TEXT NOT NULL,
                sampling_json TEXT NOT NULL,
                outputs_of_interest_json TEXT NOT NULL,
                correlations_json TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                retain_samples INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (scenario_id) REFERENCES scenarios(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS simulation_samples (
                simulation_id TEXT NOT NULL,
                sample_index INTEGER NOT NULL,
                inputs_json TEXT NOT NULL,
                outputs_json TEXT NOT NULL,
                PRIMARY KEY (simulation_id, sample_index),
                FOREIGN KEY (simulation_id) REFERENCES simulations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS simulation_sensitivity (
                simulation_id TEXT PRIMARY KEY,
                result_json TEXT NOT NULL,
                FOREIGN KEY (simulation_id) REFERENCES simulations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS heatmaps (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                source_json TEXT NOT NULL,
                heatmap_type TEXT NOT NULL,
                status TEXT NOT NULL,
                metric TEXT NOT NULL,
                threshold_value REAL,
                percentile REAL,
                grid_json TEXT NOT NULL,
                cells_json TEXT NOT NULL,
                contours_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fault_trees (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                root_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fault_tree_evaluations (
                id TEXT PRIMARY KEY,
                fault_tree_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                result_json TEXT NOT NULL,
                FOREIGN KEY (fault_tree_id) REFERENCES fault_trees(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS mocs (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                change_type TEXT NOT NULL,
                baseline_scenario_id TEXT,
                proposed_scenario_id TEXT,
                status TEXT NOT NULL,
                risk_level TEXT,
                requires_full_moc INTEGER,
                verification_notes TEXT
            );

            CREATE TABLE IF NOT EXISTS moc_approvals (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                moc_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                comment TEXT,
                FOREIGN KEY (moc_id) REFERENCES mocs(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS moc_actions (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                moc_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                owner TEXT,
                due_date TEXT,
                status TEXT NOT NULL,
                FOREIGN KEY (moc_id) REFERENCES mocs(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                report_type TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_id TEXT NOT NULL,
                status TEXT NOT NULL,
                download_url TEXT
            );

            CREATE TABLE IF NOT EXISTS pipeline_routes (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                points_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                etag TEXT NOT NULL,
                type TEXT NOT NULL,
                status TEXT NOT NULL,
                progress REAL,
                result_resource_id TEXT,
                error_json TEXT,
                result_json TEXT NOT NULL
            );
            """
        )
        _add_owner_columns(conn)
        _seed_constants(conn)
        conn.commit()


def _add_owner_columns(connection: sqlite3.Connection) -> None:
    """Upgrade databases created before ownership existed.

    Existing rows get an empty owner, which matches no principal, so they stay hidden
    until an administrator assigns them.
    """
    connection.execute("BEGIN IMMEDIATE")
    for table in OWNED_TABLES:
        columns = {str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")}
        if "owner_id" not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''")
        connection.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_owner ON {table} (owner_id)")


def _seed_constants(connection: sqlite3.Connection) -> None:
    count = int(connection.execute("SELECT COUNT(*) FROM constants").fetchone()[0])
    if count == 0:
        registry = _read_json("constants_registry.json")["constants"]
        connection.executemany(
            """
            INSERT INTO constants (name, value, unit, description, physical_meaning, source)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    name,
                    float(definition["value"]),
                    str(definition["unit"]),
                    str(definition["description"]),
                    str(definition["physical_meaning"]) if definition.get("physical_meaning") else None,
                    str(definition.get("source", "default")),
                )
                for name, definition in registry.items()
            ],
        )

    mapping_count = int(connection.execute("SELECT COUNT(*) FROM model_constants").fetchone()[0])
    if mapping_count == 0:
        rows = [
            (model_id, constant_name)
            for model_id, constant_names in MODEL_CONSTANTS_SEED.items()
            for constant_name in constant_names
        ]
        connection.executemany(
            "INSERT INTO model_constants (model_id, constant_name) VALUES (?, ?)",
            rows,
        )


@lru_cache(maxsize=None)
def load_materials_registry() -> dict[str, Any]:
    return _read_json("materials_registry.json")


@lru_cache(maxsize=None)
def load_toxic_criteria_registry() -> dict[str, Any]:
    return _read_json("toxic_criteria_registry.json")


@lru_cache(maxsize=None)
def load_constants_registry() -> dict[str, Any]:
    connection = get_connection()
    rows = connection.execute(
        """
        SELECT name, value, unit, description, physical_meaning, source
        FROM constants
        ORDER BY name
        """
    ).fetchall()
    return {
        "constants": {
            str(row["name"]): {
                "value": float(row["value"]),
                "unit": str(row["unit"]),
                "description": str(row["description"]),
                "physical_meaning": str(row["physical_meaning"]) if row["physical_meaning"] else None,
                "source": str(row["source"]),
            }
            for row in rows
        }
    }


@lru_cache(maxsize=None)
def load_model_constants_registry() -> dict[str, tuple[str, ...]]:
    connection = get_connection()
    rows = connection.execute(
        """
        SELECT model_id, constant_name
        FROM model_constants
        ORDER BY model_id, constant_name
        """
    ).fetchall()
    mapping: dict[str, list[str]] = {}
    for row in rows:
        mapping.setdefault(str(row["model_id"]), []).append(str(row["constant_name"]))
    return {model_id: tuple(names) for model_id, names in mapping.items()}


def reset_runtime_caches() -> None:
    load_materials_registry.cache_clear()
    load_toxic_criteria_registry.cache_clear()
    load_constants_registry.cache_clear()
    load_model_constants_registry.cache_clear()


def create_pipeline_route(
    *,
    route_id: str,
    name: str,
    description: str | None,
    points: list[dict[str, Any]],
) -> dict[str, Any]:
    connection = get_connection()
    timestamp = _utcnow()
    payload = {
        "id": route_id,
        "name": name,
        "description": description,
        "points": points,
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    with connection:
        connection.execute(
            """
            INSERT INTO pipeline_routes (owner_id, id, name, description, points_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                current_principal(),
                route_id,
                name,
                description,
                json.dumps(points),
                timestamp,
                timestamp,
            ),
        )
    return payload


def list_pipeline_routes(*, offset: int = 0, limit: int = _MAX_LISTED_ROUTES) -> list[dict[str, Any]]:
    connection = get_connection()
    rows = connection.execute(
        """
        SELECT id, name, description, points_json, created_at, updated_at
        FROM pipeline_routes
        WHERE owner_id = ?
        ORDER BY updated_at DESC, id DESC
        LIMIT ? OFFSET ?
        """,
        (current_principal(), min(max(limit, 1), _MAX_LISTED_ROUTES), max(0, offset)),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "description": str(row["description"]) if row["description"] else None,
            "points": json.loads(str(row["points_json"])),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
        for row in rows
    ]


def get_pipeline_route(route_id: str) -> dict[str, Any] | None:
    connection = get_connection()
    row = connection.execute(
        """
        SELECT id, name, description, points_json, created_at, updated_at
        FROM pipeline_routes
        WHERE id = ? AND owner_id = ?
        """,
        (route_id, current_principal()),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": str(row["id"]),
        "name": str(row["name"]),
        "description": str(row["description"]) if row["description"] else None,
        "points": json.loads(str(row["points_json"])),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }
