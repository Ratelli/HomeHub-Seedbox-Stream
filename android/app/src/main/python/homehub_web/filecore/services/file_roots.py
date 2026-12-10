import re

from homehub_web.filecore.config import (
    FILE_ROOTS,
    EXTERNAL_UPLOAD_ENABLED,
    EXTERNAL_FILE_OPERATIONS_ENABLED
)

from homehub_web.filecore.services.storage import (
    PUBLIC_STORAGE_DIR,
    BETA_EXTERNAL_SUFFIX,
    get_storage_volumes,
    _directory_permissions
)


ROOT_FOLDERS = {
    "torrents": "Torrents",
    "files": "AHS-Files"
}


ROOT_NAMES = {
    "torrents": "Torrents",
    "files": "Arquivos gerais"
}


def _root_metadata(
    path,
    volume,
    kind,
    name
):

    readable, writable = _directory_permissions(
        path
    )

    available = (
        volume.get("available") is True
        and volume.get("readable") is True
        and readable
    )

    return {
        "name": name,
        "path": path,
        "kind": kind,
        "volume_id": volume["id"],
        "external": volume["type"] == "external",
        "available": available,
        "directory_writable": (
            available
            and volume.get("writable") is True
            and writable
        ),
        "max_file_size_bytes": volume.get(
            "max_file_size_bytes"
        )
    }


def get_root_catalog(storage=None):

    if storage is None:
        storage = get_storage_volumes()

    volumes = storage.get("volumes", [])

    internal = next(
        (
            volume
            for volume in volumes
            if volume["id"] == "internal"
        ),
        {
            "id": "internal",
            "type": "internal",
            "available": False
        }
    )

    roots = {}

    for root_id, config in FILE_ROOTS.items():

        roots[root_id] = _root_metadata(
            config["path"],
            internal,
            root_id,
            config["name"]
        )

    if not storage.get("discovery_available"):

        return roots

    for volume in volumes:

        if volume.get("type") != "external":

            continue

        volume_id = volume.get("volume_id")

        if (
            not isinstance(volume_id, str)
            or not re.fullmatch(
                r"[A-Za-z0-9-]{1,64}",
                volume_id
            )
            or volume.get("id") != f"external-{volume_id}"
        ):

            continue

        base = (
            PUBLIC_STORAGE_DIR
            / volume_id
            / BETA_EXTERNAL_SUFFIX
        )

        for kind, folder in ROOT_FOLDERS.items():

            root_id = f"{kind}-external-{volume_id}"

            name = (
                ("Torrents-Externo (" if kind == "torrents"
                 else ROOT_NAMES[kind] + " - Externo (")
                + volume_id
                + ")"
            )

            roots[root_id] = _root_metadata(
                base / folder,
                volume,
                kind,
                name
            )

    return roots



def get_external_read_roots(storage=None):

    return [
        {
            "id": root_id,
            "name": root["name"],
            "kind": root["kind"],
            "volume_id": root["volume_id"],
            "external": True,
            "available": root["available"],
            "read_only": True
        }
        for root_id, root in get_root_catalog(storage).items()
        if root["external"]
    ]



def can_create_external_directory(root_id):

    import os
    import sqlite3

    from homehub_web.filecore.services import external_root_access as access

    try:

        kind, _ = access.parse_external_root(root_id)

        if kind != "files":

            return False

        with access.open_external_directory(
            root_id,
            writable=True
        ) as descriptor:

            directory_path = access.external_root_path(
                root_id
            )

            opened_metadata = os.fstat(descriptor)

            if not os.path.samestat(
                opened_metadata,
                directory_path.lstat()
            ):

                return False

            allowed = os.access(
                directory_path,
                os.W_OK | os.X_OK
            )

            if not os.path.samestat(
                opened_metadata,
                directory_path.lstat()
            ):

                return False

        return allowed

    except (OSError, ValueError, sqlite3.Error, NotImplementedError):

        return False


def get_external_roots_with_capabilities(storage=None):

    if storage is None:

        storage = get_storage_volumes()

    roots = get_external_read_roots(storage)

    limits = {
        volume["id"]: volume.get("max_file_size_bytes")
        for volume in storage.get("volumes", [])
    }

    for root in roots:

        root["max_file_size_bytes"] = limits.get(
            root["volume_id"]
        )

        root["can_create_directory"] = (
            root["available"] is True
            and can_create_external_directory(root["id"])
        )

        operations_enabled = (
            EXTERNAL_FILE_OPERATIONS_ENABLED
            and root["kind"] == "files"
            and root["can_create_directory"]
        )

        root.update({
            "can_upload": (
                EXTERNAL_UPLOAD_ENABLED
                and root["can_create_directory"]
            ),
            "can_rename": operations_enabled,
            "can_delete": operations_enabled,
            "can_copy": operations_enabled,
            "can_move": operations_enabled
        })

    return roots
