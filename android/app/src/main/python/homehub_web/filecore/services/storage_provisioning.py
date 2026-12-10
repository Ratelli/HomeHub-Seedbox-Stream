import sqlite3

from homehub_web.filecore.services import external_root_access as access
from homehub_web.filecore.services import volume_identity as identity
from homehub_web.filecore.services import volume_registry as registry

from homehub_web.filecore.services.storage import get_storage_volumes
from homehub_web.filecore.services.transfer_lock import TransferLock


preparation_lock = TransferLock()


class PreparationBusy(RuntimeError):
    pass


def prepare_external_volume(
    volume_id,
    *,
    blocking=True
):

    # Serializa a preparacao com as operacoes
    # que utilizam o mesmo bloqueio de transferencias.

    if not preparation_lock.acquire(
        blocking=blocking
    ):

        raise PreparationBusy(
            "Operacoes de arquivos em andamento"
        )

    try:

        try:

            expected = registry.get_registered_identity(
                volume_id
            )

        except registry.UnknownVolume:

            expected = identity.enroll_volume_identity(
                volume_id
            )

            registered = registry.register_volume(
                volume_id,
                expected
            )

        else:

            registered = False

        roots = access.provision_external_roots(
            volume_id,
            expected_identity=expected
        )

        return {
            "volume_id": volume_id,
            "registered": registered,
            "available": True,
            "roots": roots
        }


    finally:

        preparation_lock.release()


def prepare_available_volumes(*, blocking=True):

    storage = get_storage_volumes()

    result = {
        "discovery_available": (
            storage.get("discovery_available") is True
        ),
        "volumes": []
    }

    if not result["discovery_available"]:

        return result

    for volume in storage.get("volumes", []):

        if volume.get("type") != "external":

            continue

        volume_id = volume.get("volume_id")

        item = {
            "volume_id": volume_id,
            "prepared": False
        }

        if not volume.get("available"):

            item["status"] = "unavailable"

        elif not volume.get("readable"):

            item["status"] = "access_denied"

        elif not volume.get("writable"):

            item["status"] = "read_only"

        else:

            try:

                prepared = prepare_external_volume(
                    volume_id,
                    blocking=blocking
                )

                item.update({
                    "prepared": True,
                    "status": "ready",
                    "registered": prepared["registered"],
                    "roots": prepared["roots"]
                })

            except PreparationBusy:

                item["status"] = "busy"

            except identity.VolumeIdentityMismatch:

                item["status"] = "identity_mismatch"

            except identity.MissingVolumeIdentity:

                item["status"] = "identity_missing"

            except PermissionError:

                item["status"] = "access_denied"

            except (sqlite3.Error, OSError, ValueError):

                item["status"] = "preparation_failed"

        result["volumes"].append(item)

    return result
