from homehub_web.filecore.services.transfer_schema import (
    CURRENT_COLUMNS,
    _columns,
    _indexes
)

from homehub_web.filecore.services.quarantine import ensure_schema


PENDING_VOLUME_COLUMNS = (
    CURRENT_COLUMNS + ("volume_identity",)
)

QUARANTINE_LEGACY_COLUMNS = (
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
    "quarantined_at",
    "state"
)

QUARANTINE_VOLUME_COLUMNS = (
    QUARANTINE_LEGACY_COLUMNS
    + ("root_id", "volume_identity")
)

IDENTITY_CONSTRAINT = """
    CHECK (
        (
            root_id = 'files'
            AND volume_identity IS NULL
        )
        OR
        (
            root_id GLOB 'files-external-?*'
            AND volume_identity IS NOT NULL
            AND length(volume_identity) = 36
        )
    )
"""


def quarantine_columns(connection):

    return tuple(
        row[1]
        for row in connection.execute(
            "PRAGMA table_info(quarantine_items)"
        )
    )


def migrate_transfer_volume_scope(connection):

    if connection.in_transaction:

        raise RuntimeError(
            "Migracao exige transacao independente"
        )

    connection.execute("BEGIN IMMEDIATE")

    try:

        pending = _columns(connection)

        quarantine = quarantine_columns(connection)

        expected_indexes = {
            (True, "pk", False, ("id",)),
            (
                True, "u", False,
                ("root_id", "filename_key")
            )
        }

        if _indexes(connection) != expected_indexes:

            raise RuntimeError(
                "Indices de transferencias incompatíveis"
            )

        if (
            pending == PENDING_VOLUME_COLUMNS
            and quarantine == QUARANTINE_VOLUME_COLUMNS
        ):

            connection.execute("COMMIT")

            return False

        if pending != CURRENT_COLUMNS:

            raise RuntimeError(
                "Estrutura de transferencias desconhecida"
            )

        if not quarantine:

            ensure_schema(connection)

            quarantine = quarantine_columns(
                connection
            )

        if quarantine != QUARANTINE_LEGACY_COLUMNS:

            raise RuntimeError(
                "Estrutura de quarentena desconhecida"
            )

        external_records = connection.execute("""
            SELECT COUNT(*)
            FROM pending_uploads
            WHERE root_id != 'files'
        """).fetchone()[0]

        if external_records:

            raise RuntimeError(
                "Existem transferencias externas sem identidade"
            )

        pending_count = connection.execute("""
            SELECT COUNT(*)
            FROM pending_uploads
        """).fetchone()[0]

        quarantine_count = connection.execute("""
            SELECT COUNT(*)
            FROM quarantine_items
        """).fetchone()[0]

        connection.execute(
            "ALTER TABLE pending_uploads "
            "ADD COLUMN volume_identity TEXT "
            + IDENTITY_CONSTRAINT
        )

        connection.execute("""
            ALTER TABLE quarantine_items
            ADD COLUMN root_id TEXT
                NOT NULL DEFAULT 'files'
        """)

        connection.execute(
            "ALTER TABLE quarantine_items "
            "ADD COLUMN volume_identity TEXT "
            + IDENTITY_CONSTRAINT
        )

        if (
            _columns(connection) != PENDING_VOLUME_COLUMNS
            or quarantine_columns(connection)
                != QUARANTINE_VOLUME_COLUMNS
            or _indexes(connection) != expected_indexes
        ):

            raise RuntimeError(
                "Validacao da estrutura migrada falhou"
            )

        if connection.execute("""
            SELECT COUNT(*) FROM pending_uploads
        """).fetchone()[0] != pending_count:

            raise RuntimeError(
                "Quantidade de transferencias divergente"
            )

        if connection.execute("""
            SELECT COUNT(*) FROM quarantine_items
        """).fetchone()[0] != quarantine_count:

            raise RuntimeError(
                "Quantidade de itens de quarentena divergente"
            )

        connection.execute("COMMIT")

        return True

    except BaseException:

        if connection.in_transaction:

            connection.execute("ROLLBACK")

        raise
