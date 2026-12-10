from homehub_web.filecore.services.quarantine import (
    DEFAULT_RETENTION_DAYS,
    ALLOWED_RETENTION_DAYS,
    CLEANUP_INTERVAL_SECONDS
)

from homehub_web.filecore.services.transfer_registry import database

from homehub_web.filecore.services.transfer_resolution import recovery_slot


class QuarantinePolicyChanged(RuntimeError):
    pass


def validate_retention(days):

    if (
        type(days) is not int
        or days not in ALLOWED_RETENTION_DAYS
    ):

        raise ValueError(
            "Prazo de retencao invalido"
        )

    return days


def read_retention(connection):

    exists = connection.execute("""
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table'
          AND name = 'quarantine_policy'
    """).fetchone()

    if exists is None:

        return DEFAULT_RETENTION_DAYS

    row = connection.execute("""
        SELECT retention_days
        FROM quarantine_policy
        WHERE id = 1
    """).fetchone()

    if row is None:

        raise RuntimeError(
            "Politica de quarentena inconsistente"
        )

    return validate_retention(row["retention_days"])


def get_retention_days():

    with database() as connection:

        return read_retention(connection)


def get_quarantine_policy():

    return {
        "success": True,
        "retention_days": get_retention_days(),
        "default_retention_days":
            DEFAULT_RETENTION_DAYS,
        "allowed_retention_days":
            list(ALLOWED_RETENTION_DAYS),
        "cleanup_interval_seconds":
            CLEANUP_INTERVAL_SECONDS
    }


def save_quarantine_policy(
    retention_days,
    *,
    expected,
    confirm_reduction=False
):

    days = validate_retention(retention_days)

    expected = validate_retention(expected)

    with recovery_slot(), database() as connection:

        connection.execute("BEGIN IMMEDIATE")

        current = read_retention(connection)

        if current != expected:

            raise QuarantinePolicyChanged(
                "Configuracao alterada. Atualize a pagina."
            )

        if (
            days < current
            and confirm_reduction is not True
        ):

            raise ValueError(
                "Confirme a reducao da retencao"
            )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS quarantine_policy (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                retention_days INTEGER NOT NULL
                    CHECK (
                        retention_days IN (1, 3, 7, 15, 30)
                    )
            )
        """)

        connection.execute("""
            INSERT INTO quarantine_policy (
                id, retention_days
            )
            VALUES (1, ?)
            ON CONFLICT(id)
            DO UPDATE SET
                retention_days = excluded.retention_days
        """, (days,))

    return {
        "success": True,
        "retention_days": days
    }
