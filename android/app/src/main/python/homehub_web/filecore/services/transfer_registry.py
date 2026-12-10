import os
import time
import sqlite3
import secrets

from threading import RLock
from contextlib import contextmanager, closing

from homehub_web.filecore.config import TRANSFERS_DB_PATH

from homehub_web.filecore.services.transfer_schema import migrate_pending_uploads


registry_lock = RLock()


@contextmanager
def database(*, initialize=False):

    with registry_lock:

        TRANSFERS_DB_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700
        )

        with closing(
            sqlite3.connect(
                TRANSFERS_DB_PATH.resolve().as_uri() + "?mode=rw",
                uri=True,
                timeout=5
            )
        ) as connection:

            os.chmod(TRANSFERS_DB_PATH, 0o600)

            connection.row_factory = sqlite3.Row

            with connection:

                if initialize:
                    connection.execute("""
                        CREATE TABLE IF NOT EXISTS pending_uploads (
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

                yield connection


def register_upload(
    filename,
    expected_size,
    *,
    root_id="files",
    volume_identity=None,
    allow_external=False
):

    if root_id != "files" and not allow_external:

        raise PermissionError(
            "Transferencias externas ainda nao habilitadas"
        )

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_scope
    )

    root_id, volume_identity = get_transfer_scope({
        "root_id": root_id,
        "volume_identity": volume_identity
    })

    upload_id = secrets.token_hex(16)

    values = (
        upload_id,
        filename,
        filename.casefold(),
        expected_size,
        int(time.time())
    )

    try:

        with database() as connection:

            if root_id == "files":

                connection.execute("""
                    INSERT INTO pending_uploads (
                        id,
                        filename,
                        filename_key,
                        expected_size,
                        created_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, values)

            else:

                from homehub_web.filecore.services.external_root_access import (
                    parse_external_root
                )

                _, volume_id = parse_external_root(
                    root_id
                )

                connection.execute("BEGIN IMMEDIATE")

                registered = connection.execute("""
                    SELECT identity
                    FROM volume_identities
                    WHERE volume_id = ?
                """, (volume_id,)).fetchone()

                if (
                    registered is None
                    or registered[0] != volume_identity
                ):

                    raise PermissionError(
                        "Identidade do armazenamento "
                        "nao autorizada"
                    )

                connection.execute("""
                    INSERT INTO pending_uploads (
                        id,
                        filename,
                        filename_key,
                        expected_size,
                        created_at,
                        root_id,
                        volume_identity
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, values + (
                    root_id,
                    volume_identity
                ))

    except sqlite3.IntegrityError as error:

        raise FileExistsError(
            "Existe uma transferencia pendente com este nome"
        ) from error

    return upload_id


def record_identity(upload_id, metadata):

    with database() as connection:

        result = connection.execute("""
            UPDATE pending_uploads
            SET device = ?, inode = ?
            WHERE id = ?
        """, (
            str(metadata.st_dev),
            str(metadata.st_ino),
            upload_id
        ))

        if result.rowcount != 1:

            raise RuntimeError(
                "Transferencia nao encontrada"
            )


def pending_uploads(root_id=None):

    with database() as connection:

        rows = connection.execute("""
            SELECT *
            FROM pending_uploads
            ORDER BY created_at
        """).fetchall()

        records = [dict(row) for row in rows]

        if root_id is None:
            return records

        return [
            record
            for record in records
            if record.get("root_id", "files") == root_id
        ]


def release_upload(upload_id):

    with database() as connection:

        result = connection.execute("""
            DELETE FROM pending_uploads
            WHERE id = ?
        """, (upload_id,))

        if result.rowcount != 1:

            raise RuntimeError(
                "Transferencia nao encontrada"
            )



def migrate_registry():

    with database() as connection:

        return migrate_pending_uploads(
            connection
        )


def initialize_registry():

    with registry_lock:

        TRANSFERS_DB_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700
        )

        try:

            descriptor = os.open(
                TRANSFERS_DB_PATH,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | os.O_NOFOLLOW,
                0o600
            )

        except FileExistsError:

            pending_uploads()

            return False

        os.close(descriptor)

        with database(initialize=True):

            pass

        return True
