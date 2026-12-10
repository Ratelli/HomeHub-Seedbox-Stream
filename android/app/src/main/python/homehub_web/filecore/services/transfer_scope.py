import uuid

from contextlib import contextmanager

from homehub_web.filecore.services import external_root_access as access


def get_transfer_scope(record):

    root_id = record.get("root_id", "files")

    volume_identity = record.get("volume_identity")

    if root_id == "files":

        if volume_identity is not None:

            raise ValueError(
                "Identidade externa em transferencia interna"
            )

        return root_id, None

    kind, _ = access.parse_external_root(root_id)

    if kind != "files":

        raise PermissionError(
            "Raiz de transferencia nao autorizada"
        )

    if not isinstance(volume_identity, str):

        raise PermissionError(
            "Transferencia externa sem identidade persistente"
        )

    parsed = uuid.UUID(volume_identity)

    if (
        parsed.version != 4
        or str(parsed) != volume_identity
    ):

        raise ValueError(
            "Identidade persistente invalida"
        )

    return root_id, volume_identity


@contextmanager
def open_transfer_directory(
    record,
    relative_path="",
    *,
    writable=False
):

    from homehub_web.filecore.services import files

    root_id, volume_identity = get_transfer_scope(record)

    if root_id == "files":

        with files.open_directory(
            root_id,
            relative_path
        ) as descriptor:

            yield descriptor

        return

    with access.open_external_directory(
        root_id,
        relative_path,
        writable=writable,
        expected_volume_identity=volume_identity
    ) as descriptor:

        yield descriptor



def get_transfer_root_path(record):

    from homehub_web.filecore.services import files

    root_id, _ = get_transfer_scope(record)

    if root_id == "files":

        return files.FILE_ROOTS["files"]["path"]

    return access.external_root_path(root_id)



def require_internal_recovery(record):

    root_id, _ = get_transfer_scope(record)

    if root_id != "files":

        raise PermissionError(
            "Recuperacao externa ainda nao habilitada"
        )



def verify_transfer_descriptors(record, *descriptors):

    root_id, volume_identity = get_transfer_scope(
        record
    )

    if root_id == "files":

        return

    from homehub_web.filecore.services.volume_registry import (
        get_registered_identity
    )

    from homehub_web.filecore.services.volume_identity import (
        verify_identity_at,
        VolumeIdentityMismatch
    )

    _, volume_id = access.parse_external_root(root_id)

    registered = get_registered_identity(volume_id)

    if registered != volume_identity:

        raise VolumeIdentityMismatch(
            "Transferencia pertence a outro volume"
        )

    with access.open_external_base(
        volume_id,
        writable=True
    ) as (base, expected):

        verify_identity_at(
            volume_id,
            base,
            expected,
            volume_identity
        )

        for descriptor in descriptors:

            access._check_descriptor(
                descriptor,
                expected
            )

        verify_identity_at(
            volume_id,
            base,
            expected,
            volume_identity
        )


def transfer_storage_available(record):

    import sqlite3

    try:

        root_id, _ = get_transfer_scope(record)

        if root_id == "files":

            return True

        with open_transfer_directory(
            record,
            writable=True
        ):

            pass

        return True

    except (
        OSError,
        ValueError,
        TypeError,
        sqlite3.Error
    ):

        return False
