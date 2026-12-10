import time
import stat

from homehub_web.filecore.services.transfer_registry import database

from homehub_web.filecore.services.transfer_scope import (
    get_transfer_scope
)


DEFAULT_RETENTION_DAYS = 7

ALLOWED_RETENTION_DAYS = (1, 3, 7, 15, 30)

CLEANUP_INTERVAL_SECONDS = 3600


def ensure_schema(connection):

    connection.execute("""
        CREATE TABLE IF NOT EXISTS quarantine_items (
            id TEXT PRIMARY KEY,
            transfer_id TEXT NOT NULL,
            original_path TEXT NOT NULL,
            quarantine_path TEXT NOT NULL UNIQUE,
            expected_size INTEGER NOT NULL,
            actual_size INTEGER,
            kind TEXT NOT NULL,
            device TEXT NOT NULL,
            inode TEXT NOT NULL,
            prepared_at INTEGER NOT NULL,
            quarantined_at INTEGER,
            state TEXT NOT NULL
                CHECK (state IN ('prepared', 'moved'))
        )
    """)


def register_quarantine(
    record,
    folder,
    name,
    metadata
):

    root_id, volume_identity = get_transfer_scope(
        record
    )

    kind = (
        "directory"
        if stat.S_ISDIR(metadata.st_mode)
        else "file"
    )

    actual_size = (
        metadata.st_size
        if kind == "file"
        else None
    )

    columns = (
        "id",
        "transfer_id",
        "original_path",
        "quarantine_path",
        "expected_size",
        "actual_size",
        "kind",
        "device",
        "inode",
        "prepared_at",
        "state"
    )

    values = (
        folder,
        record["id"],
        record["filename"],
        folder + "/" + name,
        record["expected_size"],
        actual_size,
        kind,
        str(metadata.st_dev),
        str(metadata.st_ino),
        int(time.time()),
        "prepared"
    )

    with database() as connection:

        ensure_schema(connection)

        if root_id != "files":

            available_columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(quarantine_items)"
                )
            }

            if not {
                "root_id",
                "volume_identity"
            }.issubset(available_columns):

                raise RuntimeError(
                    "Quarentena multivolume ainda nao migrada"
                )

            columns += (
                "root_id",
                "volume_identity"
            )

            values += (
                root_id,
                volume_identity
            )

        # Os nomes das colunas sao definidos
        # exclusivamente pelo codigo acima.

        placeholders = ", ".join(
            "?" for _ in values
        )

        connection.execute(
            "INSERT INTO quarantine_items ("
            + ", ".join(columns)
            + ") VALUES ("
            + placeholders
            + ")",
            values
        )

    return folder


def complete_quarantine(item_id):

    with database() as connection:

        result = connection.execute("""
            UPDATE quarantine_items
            SET state = 'moved',
                quarantined_at = ?
            WHERE id = ?
              AND state = 'prepared'
        """, (
            int(time.time()),
            item_id
        ))

        if result.rowcount != 1:

            raise RuntimeError(
                "Registro de quarentena invalido"
            )


def get_quarantine_items():

    with database() as connection:

        exists = connection.execute("""
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'quarantine_items'
        """).fetchone()

        if exists is None:
            return []

        rows = connection.execute("""
            SELECT *
            FROM quarantine_items
            ORDER BY prepared_at DESC, id
        """).fetchall()

        return [dict(row) for row in rows]


def calculate_expiration(
    item,
    retention_days=DEFAULT_RETENTION_DAYS
):

    if (
        type(retention_days) is not int
        or retention_days not in ALLOWED_RETENTION_DAYS
    ):

        raise ValueError(
            "Prazo de retencao invalido"
        )

    if (
        item["state"] != "moved"
        or item["quarantined_at"] is None
    ):

        return None

    return (
        item["quarantined_at"]
        + retention_days * 86400
    )


def get_quarantine_overview(
    retention_days=DEFAULT_RETENTION_DAYS
):

    if (
        type(retention_days) is not int
        or retention_days not in ALLOWED_RETENTION_DAYS
    ):

        raise ValueError(
            "Prazo de retencao invalido"
        )

    now = int(time.time())

    items = []

    for record in get_quarantine_items():

        expiration = calculate_expiration(
            record,
            retention_days
        )

        items.append({
            **record,
            "expires_at": expiration,
            "expired": (
                expiration is not None
                and expiration <= now
            ),
            "remaining_seconds": (
                max(0, expiration - now)
                if expiration is not None
                else None
            )
        })

    return {
        "success": True,
        "retention_days": retention_days,
        "total": len(items),
        "expired": sum(
            item["expired"] for item in items
        ),
        "prepared": sum(
            item["state"] == "prepared"
            for item in items
        ),
        "items": items
    }
