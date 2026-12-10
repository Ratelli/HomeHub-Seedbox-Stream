import os
import stat
import sqlite3

from homehub_web.filecore.config import EXTERNAL_QUARANTINE_ENABLED

from homehub_web.filecore.services.transfer_scope import (
    open_transfer_directory,
    transfer_storage_available
)

from homehub_web.filecore.services import files

from homehub_web.filecore.services.uploads import (
    upload_slot,
    UploadBusy
)

from homehub_web.filecore.services.transfer_registry import (
    registry_lock,
    pending_uploads
)


def inspect_pending_transfer(record):

    result = {
        "id": record["id"],
        "root_id": record.get("root_id", "files"),
        "path": record["filename"],
        "expected_size": record["expected_size"],
        "created_at": record["created_at"],
        "actual_size": None,
        "identity_matches": None,
        "kind": None,
        "status": "unavailable"
    }

    try:

        parts = files.validate_relative_path(
            record["filename"]
        )

        if not parts:
            raise ValueError("Caminho vazio")

    except ValueError:

        result["status"] = "invalid_path"

        return result

    parent = "/".join(parts[:-1])
    name = parts[-1]

    try:

        with open_transfer_directory(
            record,
            parent
        ) as directory:

            try:

                metadata = os.stat(
                    name,
                    dir_fd=directory,
                    follow_symlinks=False
                )

            except FileNotFoundError:

                result["status"] = "missing"

                return result

    except (OSError, ValueError, sqlite3.Error):

        result["status"] = "unavailable"

        return result

    if stat.S_ISREG(metadata.st_mode):

        result["kind"] = "file"

        result["actual_size"] = metadata.st_size

        if metadata.st_nlink > 1:

            result["status"] = "unsafe_type"

            return result

    elif stat.S_ISDIR(metadata.st_mode):

        result["kind"] = "directory"

    else:

        result["status"] = "unsafe_type"

        return result

    device = record.get("device")
    inode = record.get("inode")

    if device is None or inode is None:

        result["status"] = "unverified_identity"

        return result

    matches = (
        metadata.st_ino > 0
        and str(metadata.st_dev) == str(device)
        and str(metadata.st_ino) == str(inode)
    )

    result["identity_matches"] = matches

    if not matches:

        result["status"] = "identity_changed"

        return result

    if result["kind"] == "directory":

        result["status"] = "pending_directory"

        return result

    expected = record["expected_size"]
    actual = result["actual_size"]

    if actual < expected:

        result["status"] = "incomplete"

    elif actual == expected:

        result["status"] = "unverified_complete"

    else:

        result["status"] = "unexpected_size"

    return result


def get_pending_transfers():

    if not upload_slot.acquire(blocking=False):

        raise UploadBusy(
            "Existe uma operacao de arquivos em andamento"
        )

    try:

        with registry_lock:

            records = pending_uploads()

            items = []

            for record in records:

                item = inspect_pending_transfer(record)

                enrich_pending_item(record, item)

                items.append(item)

            return {
                "success": True,
                "total": len(items),
                "items": items
            }

    finally:

        upload_slot.release()


def enrich_pending_item(record, item):

    root_id = item["root_id"]

    item["storage_available"] = (
        item["status"] != "unavailable"
        and transfer_storage_available(record)
    )

    item["can_recover"] = (
        item["storage_available"]
        and (
            root_id == "files"
            or EXTERNAL_QUARANTINE_ENABLED
        )
        and item["status"] in {
            "missing",
            "incomplete",
            "unverified_complete",
            "unexpected_size",
            "pending_directory"
        }
    )

    return item
