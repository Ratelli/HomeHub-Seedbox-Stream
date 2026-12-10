LEGACY_COLUMNS = (
    "id",
    "filename",
    "filename_key",
    "expected_size",
    "created_at",
    "device",
    "inode"
)

CURRENT_COLUMNS = LEGACY_COLUMNS + ("root_id",)


def _columns(connection):

    return tuple(
        row[1]
        for row in connection.execute(
            "PRAGMA table_info(pending_uploads)"
        )
    )


def _indexes(connection):

    result = set()

    for row in connection.execute(
        "PRAGMA index_list(pending_uploads)"
    ):

        name = row[1]

        columns = tuple(
            item[0]
            for item in connection.execute(
                """
                SELECT name
                FROM pragma_index_info(?)
                ORDER BY seqno
                """,
                (name,)
            )
        )

        result.add((
            bool(row[2]),
            row[3],
            bool(row[4]),
            columns
        ))

    return result


def _check_dependencies(connection):

    dependencies = connection.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type IN ('trigger', 'view')
          AND lower(coalesce(sql, ''))
              LIKE '%pending_uploads%'
    """).fetchall()

    if dependencies:

        raise RuntimeError(
            "Dependencias adicionais na tabela"
        )

    tables = connection.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
    """).fetchall()

    for table in tables:

        references = connection.execute(
            """
            SELECT "table"
            FROM pragma_foreign_key_list(?)
            """,
            (table[0],)
        ).fetchall()

        if any(
            row[0].lower() == "pending_uploads"
            for row in references
        ):

            raise RuntimeError(
                "Chave estrangeira exige migracao especifica"
            )


def migrate_pending_uploads(connection):

    if connection.in_transaction:

        raise RuntimeError(
            "Migracao exige uma transacao independente"
        )

    connection.execute("BEGIN IMMEDIATE")

    try:

        columns = _columns(connection)
        indexes = _indexes(connection)

        primary = (
            True, "pk", False, ("id",)
        )

        legacy = {
            primary,
            (
                True, "u", False,
                ("filename_key",)
            )
        }

        current = {
            primary,
            (
                True, "u", False,
                ("root_id", "filename_key")
            )
        }

        if columns in (
            CURRENT_COLUMNS,
            CURRENT_COLUMNS + ("volume_identity",)
        ):

            if indexes != current:

                raise RuntimeError(
                    "Indices da tabela incompatíveis"
                )

            connection.execute("COMMIT")

            return False

        if columns != LEGACY_COLUMNS:

            raise RuntimeError(
                "Estrutura de transferencias desconhecida"
            )

        if indexes != legacy:

            raise RuntimeError(
                "Indices da tabela desconhecidos"
            )

        _check_dependencies(connection)

        count = connection.execute("""
            SELECT COUNT(*)
            FROM pending_uploads
        """).fetchone()[0]

        connection.execute("""
            CREATE TABLE pending_uploads_v2 (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                filename_key TEXT NOT NULL,
                expected_size INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                device TEXT,
                inode TEXT,
                root_id TEXT NOT NULL DEFAULT 'files',
                UNIQUE(root_id, filename_key)
            )
        """)

        connection.execute("""
            INSERT INTO pending_uploads_v2 (
                id,
                filename,
                filename_key,
                expected_size,
                created_at,
                device,
                inode,
                root_id
            )
            SELECT
                id,
                filename,
                filename_key,
                expected_size,
                created_at,
                device,
                inode,
                'files'
            FROM pending_uploads
        """)

        migrated = connection.execute("""
            SELECT COUNT(*)
            FROM pending_uploads_v2
        """).fetchone()[0]

        if migrated != count:

            raise RuntimeError(
                "Quantidade de registros divergente"
            )

        connection.execute(
            "DROP TABLE pending_uploads"
        )

        connection.execute("""
            ALTER TABLE pending_uploads_v2
            RENAME TO pending_uploads
        """)

        if (
            _columns(connection) != CURRENT_COLUMNS
            or _indexes(connection) != current
        ):

            raise RuntimeError(
                "Validacao da nova estrutura falhou"
            )

        connection.execute("COMMIT")

        return True

    except BaseException:

        if connection.in_transaction:

            connection.execute("ROLLBACK")

        raise
