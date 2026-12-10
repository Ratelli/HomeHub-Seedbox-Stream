import re
import time
import uuid
import sqlite3

from homehub_web.filecore.services import transfer_registry as registry
from homehub_web.filecore.services import external_root_access as access
from homehub_web.filecore.services import volume_identity as identity


class UnknownVolume(PermissionError):
    pass


def _validate_volume_id(volume_id):

    if (
        not isinstance(volume_id, str)
        or not re.fullmatch(
            r"[A-Za-z0-9-]{1,64}",
            volume_id
        )
    ):

        raise ValueError(
            "Identificador de volume invalido"
        )


def _validate_uuid(value):

    if not isinstance(value, str):

        raise ValueError("UUID invalido")

    parsed = uuid.UUID(value)

    if parsed.version != 4 or str(parsed) != value:

        raise ValueError("UUID invalido")

    return value


def initialize_volume_registry():

    with registry.database() as db:

        db.execute("""
            CREATE TABLE IF NOT EXISTS volume_identities (
                volume_id TEXT PRIMARY KEY NOT NULL,
                identity TEXT NOT NULL UNIQUE,
                registered_at INTEGER NOT NULL
            )
        """)


def get_registered_identity(volume_id):

    _validate_volume_id(volume_id)

    with registry.database() as db:

        row = db.execute("""
            SELECT identity
            FROM volume_identities
            WHERE volume_id = ?
        """, (volume_id,)).fetchone()

    if row is None:

        raise UnknownVolume(
            "Armazenamento ainda nao cadastrado"
        )

    return _validate_uuid(row["identity"])


def register_volume(
    volume_id,
    expected_identity
):

    _validate_volume_id(volume_id)

    _validate_uuid(expected_identity)

    with registry.database() as db:

        db.execute("BEGIN IMMEDIATE")

        with access.open_external_base(
            volume_id
        ) as (base, expected_mount):

            identity.verify_identity_at(
                volume_id,
                base,
                expected_mount,
                expected_identity
            )

            row = db.execute("""
                SELECT identity
                FROM volume_identities
                WHERE volume_id = ?
            """, (volume_id,)).fetchone()

            if row is not None:

                if row["identity"] != expected_identity:

                    raise identity.VolumeIdentityMismatch(
                        "Volume cadastrado com outra identidade"
                    )

                return False

            try:

                db.execute("""
                    INSERT INTO volume_identities (
                        volume_id,
                        identity,
                        registered_at
                    )
                    VALUES (?, ?, ?)
                """, (
                    volume_id,
                    expected_identity,
                    int(time.time())
                ))

            except sqlite3.IntegrityError as error:

                raise identity.VolumeIdentityMismatch(
                    "Identidade vinculada a outro volume"
                ) from error

            identity.verify_identity_at(
                volume_id,
                base,
                expected_mount,
                expected_identity
            )

            return True


def verify_registered_identity_at(
    volume_id,
    base,
    expected_mount
):

    expected_identity = get_registered_identity(
        volume_id
    )

    return identity.verify_identity_at(
        volume_id,
        base,
        expected_mount,
        expected_identity
    )
