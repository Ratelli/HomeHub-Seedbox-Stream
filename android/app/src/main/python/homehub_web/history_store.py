
import sqlite3
import json
import tempfile
import threading
import time

from contextlib import closing

import os
from pathlib import Path

HISTORY_DB_PATH = Path(os.environ["HOME"]) / "homehub-beta" / "history.db"
HISTORY_INTERVAL_SECONDS = 5
HISTORY_RETENTION_HOURS = 48


SETTINGS_LOCK = threading.RLock()
INTERVALS = (5, 10, 15, 30, 60)
RETENTIONS = (24, 48, 168, 360, 720)


def validate_settings(interval, retention):
    if type(interval) is not int or interval not in INTERVALS or type(retention) is not int or retention not in RETENTIONS:
        raise ValueError("Preferencias de historico invalidas")
    return {"history_interval_seconds": interval, "history_retention_hours": retention}


def load_settings(db_path=HISTORY_DB_PATH):
    path = db_path.with_name("history-settings.json")
    with SETTINGS_LOCK:
        if path.is_symlink():
            raise ValueError("Arquivo de preferencias invalido")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return validate_settings(HISTORY_INTERVAL_SECONDS, HISTORY_RETENTION_HOURS)
        if not isinstance(data, dict):
            raise ValueError("Preferencias de historico invalidas")
        return validate_settings(data.get("history_interval_seconds"), data.get("history_retention_hours"))


def save_settings(db_path, interval, retention, expected, confirm_reduction):
    data = validate_settings(interval, retention)
    with SETTINGS_LOCK:
        current = load_settings(db_path)
        if expected != current:
            raise RuntimeError("As preferências mudaram. Recarregue a página.")
        if retention < current["history_retention_hours"] and confirm_reduction is not True:
            raise ValueError("Confirme a redução do prazo de retenção.")
        path = db_path.with_name("history-settings.json")
        fd, name = tempfile.mkstemp(prefix="history-settings-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
        return data


METRIC_FIELDS = (
    "recorded_at",
    "memory_total_gib",
    "memory_used_gib",
    "memory_free_gib",
    "memory_used_percent",
    "cpu_cores_json",
    "battery_percentage",
    "battery_temperature",
    "battery_voltage",
    "battery_current",
    "battery_charge_mah",
    "battery_charging_status",
    "storage_total_gib",
    "storage_used_gib",
    "storage_free_gib",
    "storage_used_percent",
    "transmission_available",
    "upload_bytes_per_second",
    "download_bytes_per_second",
    "uploaded_bytes",
    "downloaded_bytes",
    "ratio",
    "torrent_count",
    "active_torrents",
    "paused_torrents"
)


def get_connection(db_path=HISTORY_DB_PATH):

    connection = sqlite3.connect(
        db_path,
        timeout=5
    )

    connection.row_factory = sqlite3.Row

    connection.execute(
        "PRAGMA busy_timeout = 5000"
    )

    return connection


def initialize_database(db_path=HISTORY_DB_PATH):

    db_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with closing(get_connection(db_path)) as connection:

        journal_mode = connection.execute(
            "PRAGMA journal_mode=WAL"
        ).fetchone()[0]

        with connection:

            connection.execute("""
                CREATE TABLE IF NOT EXISTS metrics (

                    id INTEGER PRIMARY KEY,

                    recorded_at INTEGER NOT NULL,

                    memory_total_gib REAL,
                    memory_used_gib REAL,
                    memory_free_gib REAL,
                    memory_used_percent REAL,

                    cpu_cores_json TEXT,

                    battery_percentage INTEGER,
                    battery_temperature REAL,
                    battery_voltage REAL,
                    battery_current REAL,
                    battery_charge_mah REAL,
                    battery_charging_status TEXT,

                    storage_total_gib REAL,
                    storage_used_gib REAL,
                    storage_free_gib REAL,
                    storage_used_percent REAL,

                    transmission_available INTEGER,

                    upload_bytes_per_second INTEGER,
                    download_bytes_per_second INTEGER,

                    uploaded_bytes INTEGER,
                    downloaded_bytes INTEGER,

                    ratio REAL,

                    torrent_count INTEGER,
                    active_torrents INTEGER,
                    paused_torrents INTEGER

                )
            """)

            connection.execute("""
                CREATE INDEX IF NOT EXISTS
                    idx_metrics_recorded_at
                ON metrics (recorded_at)
            """)

    return journal_mode


def save_metrics(metrics, db_path=HISTORY_DB_PATH):

    record = {
        field: metrics.get(field)
        for field in METRIC_FIELDS
    }

    if record["recorded_at"] is None:
        record["recorded_at"] = int(time.time())

    columns = ", ".join(METRIC_FIELDS)

    placeholders = ", ".join(
        f":{field}"
        for field in METRIC_FIELDS
    )

    with closing(get_connection(db_path)) as connection:

        with connection:

            cursor = connection.execute(
                f"""
                INSERT INTO metrics ({columns})
                VALUES ({placeholders})
                """,
                record
            )

            record_id = cursor.lastrowid

    return record_id


def cleanup_old_metrics(
    retention_hours=None,
    db_path=HISTORY_DB_PATH
):

    with SETTINGS_LOCK:
        return _cleanup_locked(retention_hours, db_path)


def _cleanup_locked(retention_hours, db_path):
    if retention_hours is None:
        retention_hours = load_settings(db_path)["history_retention_hours"]
    if type(retention_hours) is not int or retention_hours not in RETENTIONS:
        raise ValueError("Prazo de retenção inválido")
    cutoff = int(
        time.time() - retention_hours * 3600
    )

    with closing(get_connection(db_path)) as connection:

        with connection:

            cursor = connection.execute(
                """
                DELETE FROM metrics
                WHERE recorded_at < ?
                """,
                (cutoff,)
            )

            deleted = cursor.rowcount

    return deleted


HISTORY_PERIODS = {
    "5m": (300, 5),
    "15m": (900, 5),
    "30m": (1800, 5),
    "1h": (3600, 5),
    "6h": (21600, 30),
    "12h": (43200, 60),
    "24h": (86400, 120),
    "48h": (172800, 240),
    "7d": (604800, 900),
    "15d": (1296000, 1800),
    "30d": (2592000, 3600)
}


class InvalidHistoryPeriod(ValueError):

    def __init__(self, allowed_periods):

        super().__init__("Periodo invalido")

        self.allowed_periods = allowed_periods


def get_history_periods(settings=None):

    if settings is None:

        settings = load_settings()

    retention_seconds = (
        settings["history_retention_hours"] * 3600
    )

    interval = settings["history_interval_seconds"]

    return {
        period: (duration, max(resolution, interval))
        for period, (duration, resolution)
        in HISTORY_PERIODS.items()
        if duration <= retention_seconds
    }


CHART_METRICS = (
    "memory_used_percent",
    "battery_temperature",
    "battery_percentage",
    "storage_used_percent",
    "upload_bytes_per_second",
    "download_bytes_per_second"
)


def get_history_status(db_path=HISTORY_DB_PATH):

    settings = load_settings(db_path)

    interval_seconds = settings[
        "history_interval_seconds"
    ]

    retention_hours = settings[
        "history_retention_hours"
    ]

    with closing(get_connection(db_path)) as connection:

        row = connection.execute("""
            SELECT
                COUNT(*) AS total,
                MIN(recorded_at) AS first_record,
                MAX(recorded_at) AS last_record
            FROM metrics
        """).fetchone()

    now = int(time.time())

    last_record = row["last_record"]

    last_record_age = (
        now - last_record
        if last_record is not None
        else None
    )

    collection_recent = (
        last_record_age is not None
        and 0 <= last_record_age
        <= interval_seconds * 3
    )

    return {
        "available": True,
        "total_records": row["total"],
        "first_record": row["first_record"],
        "last_record": last_record,
        "last_record_age_seconds": last_record_age,
        "collection_recent": collection_recent,
        "interval_seconds": interval_seconds,
        "retention_hours": retention_hours,
        "allowed_periods": list(
            get_history_periods(settings)
        )
    }


def get_history(period="1h", db_path=HISTORY_DB_PATH):
    settings = load_settings(db_path)
    periods = get_history_periods(settings)
    if period not in periods:
        raise InvalidHistoryPeriod(list(periods))
    duration, resolution = periods[period]
    interval = settings["history_interval_seconds"]
    now = int(time.time())
    start = now - duration
    raw = period in ("5m", "15m", "30m", "1h")
    # Current cadence is a heuristic for gaps; old rows have no cadence metadata.
    gap_threshold = interval + max(2, interval // 2)
    if not raw:
        gap_threshold = max(resolution, gap_threshold)
    import platform
    armv7 = platform.machine().lower().startswith("armv7")
    def metric(field):
        if armv7 and field == "memory_used_percent":
            return "CASE WHEN memory_total_gib > 64 THEN NULL ELSE memory_used_percent END"
        return field
    with closing(get_connection(db_path)) as connection:
        if raw:
            columns = ", ".join(f"{metric(k)} AS {k}" for k in CHART_METRICS)
            rows = connection.execute(f"""
                SELECT recorded_at, {columns} FROM metrics
                WHERE recorded_at >= ? AND recorded_at <= ?
                ORDER BY recorded_at, id
            """, (start, now)).fetchall()
        else:
            columns = ", ".join(
                f"AVG({metric(field)}) AS {field}, MIN({metric(field)}) AS {field}_min, "
                f"MAX({metric(field)}) AS {field}_max" for field in CHART_METRICS
            )
            rows = connection.execute(f"""
                SELECT recorded_at / ? AS bucket, COUNT(*) AS sample_count,
                       MIN(recorded_at) AS first_sample_at,
                       MAX(recorded_at) AS last_sample_at, {columns}
                FROM metrics WHERE recorded_at >= ? AND recorded_at <= ?
                GROUP BY bucket ORDER BY bucket
            """, (resolution, start, now)).fetchall()
    points = []
    for row in rows:
        point = dict(row)
        if raw:
            timestamp = point.pop("recorded_at")
            point.update(timestamp=timestamp, sample_count=1,
                         first_sample_at=timestamp, last_sample_at=timestamp)
            for field in CHART_METRICS:
                point[field + "_min"] = point[field + "_max"] = point[field]
        else:
            bucket_start = point.pop("bucket") * resolution
            point["bucket_start"] = bucket_start
            # Clip the partial first bucket to its first real sample.
            point["timestamp"] = (point["first_sample_at"] if bucket_start < start
                                  else bucket_start)
        points.append(point)
    return {
        "available": True, "period": period, "duration_seconds": duration,
        "resolution_seconds": resolution, "interval_seconds": interval,
        "mode": "raw" if raw else "aggregate",
        "gap_threshold_seconds": gap_threshold,
        "start": start, "end": now,
        "total_samples": sum(p["sample_count"] for p in points),
        "point_count": len(points), "points": points,
    }
