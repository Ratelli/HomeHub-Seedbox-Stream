import os
import re
import stat
import json
import hmac
import hashlib
import secrets

from contextlib import contextmanager, nullcontext

from homehub_web.filecore.services import files

from homehub_web.filecore.services.transfer_scope import (
    require_internal_recovery,
    get_transfer_scope,
    open_transfer_directory,
    get_transfer_root_path,
    verify_transfer_descriptors
)

from homehub_web.filecore.services.uploads import (
    upload_slot,
    UploadBusy
)

from homehub_web.filecore.services.transfer_registry import (
    registry_lock,
    pending_uploads,
    release_upload
)

from homehub_web.filecore.services.media_protection import (
    guard_nas_media_sources,
    guard_transfer_media_sources
)

from homehub_web.filecore.services.torrent_protection import (
    get_torrent_protection
)

from homehub_web.filecore.services.file_operations import (
    check_torrent_conflicts
)


from homehub_web.filecore.services.quarantine import (
    register_quarantine,
    complete_quarantine,
    get_quarantine_items
)


from homehub_web.filecore.services.quarantine_manifest import (
    capture_manifest,
    register_manifest,
    seal_manifest
)


class RecoveryConflict(RuntimeError):
    pass


@contextmanager
def recovery_slot():

    if not upload_slot.acquire(blocking=False):

        raise UploadBusy(
            "Existe uma operacao em andamento"
        )

    try:

        yield

    finally:

        upload_slot.release()


def find_record(record_id, *, allow_external=False):

    if (
        not isinstance(record_id, str)
        or not re.fullmatch(r"[a-f0-9]{32}", record_id)
    ):

        raise ValueError("Identificador invalido")

    records = pending_uploads()

    record = next(
        (item for item in records
         if item["id"] == record_id),
        None
    )

    if record is None:

        raise RecoveryConflict(
            "Registro pendente nao encontrado"
        )

    if not allow_external:

        require_internal_recovery(record)

    root_id, _ = get_transfer_scope(record)

    path = record["filename"]

    parts = files.validate_relative_path(path)

    if (
        not parts
        or record["filename_key"] != path.casefold()
    ):

        raise RecoveryConflict(
            "Caminho do registro invalido"
        )

    key = path.casefold()

    for other in records:

        if other["id"] == record_id:
            continue

        if other.get("root_id", "files") != root_id:

            continue

        other_key = other["filename_key"]

        if (
            key == other_key
            or key.startswith(other_key + "/")
            or other_key.startswith(key + "/")
        ):

            raise RecoveryConflict(
                "Existem pendencias sobrepostas"
            )

    return record


def fingerprint(metadata):

    if metadata is None:
        return None

    return [
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns
    ]


def inspect_target(record, directory, name):

    aliases = []

    with os.scandir(directory) as entries:

        for index, entry in enumerate(entries):

            if index >= 10000:

                raise RecoveryConflict(
                    "Diretorio excede limite de analise"
                )

            if entry.name.casefold() == name.casefold():

                aliases.append(entry.name)

    if aliases not in ([], [name]):

        raise RecoveryConflict(
            "Nome ambiguo no armazenamento"
        )

    try:

        metadata = os.stat(
            name,
            dir_fd=directory,
            follow_symlinks=False
        )

    except FileNotFoundError:

        if aliases:

            raise RecoveryConflict(
                "Destino alterado durante a consulta"
            )

        return None

    if not aliases:

        raise RecoveryConflict(
            "Destino alterado durante a consulta"
        )

    if not (
        stat.S_ISREG(metadata.st_mode)
        or stat.S_ISDIR(metadata.st_mode)
    ):

        raise RecoveryConflict(
            "Tipo de destino nao permitido"
        )

    if (
        stat.S_ISREG(metadata.st_mode)
        and metadata.st_nlink != 1
    ):

        raise RecoveryConflict(
            "Link fisico nao permitido"
        )

    if (
        metadata.st_ino <= 0
        or record["device"] != str(metadata.st_dev)
        or record["inode"] != str(metadata.st_ino)
    ):

        raise RecoveryConflict(
            "Identidade do destino nao confirmada"
        )

    return metadata


def build_plan(record, directory, name):

    metadata = inspect_target(
        record,
        directory,
        name
    )

    action = (
        "clear_missing"
        if metadata is None
        else "quarantine"
    )

    parent = os.fstat(directory)

    payload = {
        "record": record,
        "parent": [
            parent.st_dev,
            parent.st_ino
        ],
        "metadata": fingerprint(metadata),
        "action": action
    }

    token = hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()

    return {
        "success": True,
        "id": record["id"],
        "path": record["filename"],
        "action": action,
        "expected_size": record["expected_size"],
        "actual_size": (
            metadata.st_size
            if metadata is not None
            and stat.S_ISREG(metadata.st_mode)
            else None
        ),
        "token": token
    }, metadata


def prepare_recovery(
    record_id,
    *,
    allow_external=False
):

    with recovery_slot(), registry_lock:

        record = find_record(
            record_id,
            allow_external=allow_external
        )

        root_id, _ = get_transfer_scope(record)

        parts = files.validate_relative_path(
            record["filename"]
        )

        with open_transfer_directory(
            record,
            "/".join(parts[:-1])
        ) as directory:

            plan, _ = build_plan(
                record,
                directory,
                parts[-1]
            )

        if root_id != "files":

            plan["root_id"] = root_id

        return plan


def move_to_quarantine(
    record,
    directory,
    name,
    metadata,
    *,
    allow_external=False
):

    if not allow_external:

        require_internal_recovery(record)

    root_id, _ = get_transfer_scope(record)

    external = root_id != "files"

    root = get_transfer_root_path(record)

    folder = (
        ".ahs-recovery-"
        + record["id"]
        + "-"
        + secrets.token_hex(16)
    )

    source_guard = (
        guard_transfer_media_sources(
            record,
            [record["filename"]]
        )
        if external
        else nullcontext()
    )

    target_guard = (
        guard_transfer_media_sources(
            record,
            [folder],
            quarantine=True
        )
        if external
        else nullcontext()
    )

    with source_guard, target_guard:

        snapshot = get_torrent_protection()

        check_torrent_conflicts(
            root / record["filename"],
            snapshot
        )

        check_torrent_conflicts(
            root / folder,
            snapshot
        )

        root_context = (
            open_transfer_directory(
                record,
                writable=True
            )
            if external
            else files.open_directory("files")
        )

        with root_context as root_fd:

            verify_transfer_descriptors(
                record, directory, root_fd
            )

            os.mkdir(
                folder,
                mode=0o700,
                dir_fd=root_fd
            )

            quarantine_fd = os.open(
                folder,
                os.O_RDONLY
                | os.O_DIRECTORY
                | os.O_NOFOLLOW,
                dir_fd=root_fd
            )

            try:

                verify_transfer_descriptors(
                    record,
                    directory,
                    root_fd,
                    quarantine_fd
                )

                current = inspect_target(
                    record,
                    directory,
                    name
                )

                if fingerprint(current) != fingerprint(metadata):

                    raise RecoveryConflict(
                        "Destino alterado. Operacao cancelada"
                    )

                try:

                    os.stat(
                        name,
                        dir_fd=quarantine_fd,
                        follow_symlinks=False
                    )

                except FileNotFoundError:

                    pass

                else:

                    raise RecoveryConflict(
                        "Destino de quarentena ocupado"
                    )

                manifest = capture_manifest(
                    directory,
                    name
                )

                if (
                    manifest[0]["fingerprint"]
                    != fingerprint(metadata)
                ):

                    raise RecoveryConflict(
                        "Destino alterado antes da quarentena"
                    )

                item_id = register_quarantine(
                    record,
                    folder,
                    name,
                    metadata
                )

                register_manifest(
                    item_id,
                    manifest
                )

                verify_transfer_descriptors(
                    record,
                    directory,
                    root_fd,
                    quarantine_fd
                )

                os.rename(
                    name,
                    name,
                    src_dir_fd=directory,
                    dst_dir_fd=quarantine_fd
                )

                verify_transfer_descriptors(
                    record,
                    directory,
                    root_fd,
                    quarantine_fd
                )

                moved = os.stat(
                    name,
                    dir_fd=quarantine_fd,
                    follow_symlinks=False
                )

                if (
                    moved.st_dev != metadata.st_dev
                    or moved.st_ino != metadata.st_ino
                    or moved.st_size != metadata.st_size
                ):

                    raise RecoveryConflict(
                        "Movimentacao realizada, mas identidade "
                        "final nao confirmada. Confira a quarentena"
                    )

                os.fsync(quarantine_fd)
                os.fsync(directory)
                os.fsync(root_fd)

                if inspect_target(
                    record,
                    directory,
                    name
                ) is not None:

                    raise RecoveryConflict(
                        "Caminho original voltou a ser ocupado"
                    )

                verify_transfer_descriptors(
                    record,
                    directory,
                    root_fd,
                    quarantine_fd
                )

                seal_manifest(
                    item_id,
                    quarantine_fd,
                    name
                )

                verify_transfer_descriptors(
                    record,
                    directory,
                    root_fd,
                    quarantine_fd
                )

            finally:

                os.close(quarantine_fd)

        verify_transfer_descriptors(
            record, directory
        )

        complete_quarantine(item_id)

        return folder + "/" + name


def execute_recovery(
    record_id,
    action,
    token,
    *,
    confirm,
    allow_external=False
):

    if confirm is not True:

        raise ValueError(
            "Confirmacao obrigatoria"
        )

    if action not in (
        "clear_missing",
        "quarantine"
    ):

        raise ValueError("Acao invalida")

    if (
        not isinstance(token, str)
        or not re.fullmatch(r"[a-f0-9]{64}", token)
    ):

        raise ValueError("Token invalido")

    with recovery_slot():

        with registry_lock:

            record = find_record(
                record_id,
                allow_external=allow_external
            )

            root_id, _ = get_transfer_scope(record)

            external = root_id != "files"

        media_guard = (
            guard_transfer_media_sources(
                record,
                [record["filename"]]
            )
            if external
            else guard_nas_media_sources(
                [record["filename"]]
            )
        )

        with media_guard:

            with registry_lock:

                current = find_record(
                    record_id,
                    allow_external=allow_external
                )

                if current != record:

                    raise RecoveryConflict(
                        "Registro alterado. Prepare novamente"
                    )

                record = current

                if external and any(
                    item["transfer_id"] == record_id
                    for item in get_quarantine_items()
                ):

                    raise RecoveryConflict(
                        "Quarentena anterior aguarda reconciliacao"
                    )

                parts = files.validate_relative_path(
                    record["filename"]
                )

                parent = "/".join(parts[:-1])

                quarantine_path = None

                with open_transfer_directory(
                    record,
                    parent,
                    writable=external
                ) as directory:

                    name = parts[-1]

                    plan, metadata = build_plan(
                        record,
                        directory,
                        name
                    )

                    if (
                        plan["action"] != action
                        or not hmac.compare_digest(
                            plan["token"],
                            token
                        )
                    ):

                        raise RecoveryConflict(
                            "Plano alterado. Prepare novamente"
                        )

                    verify_transfer_descriptors(
                        record,
                        directory
                    )

                    if action == "quarantine":

                        if external:

                            quarantine_path = move_to_quarantine(
                                record,
                                directory,
                                name,
                                metadata,
                                allow_external=True
                            )

                        else:

                            quarantine_path = move_to_quarantine(
                                record,
                                directory,
                                name,
                                metadata
                            )

                    verify_transfer_descriptors(
                        record,
                        directory
                    )

                # Remover o registro somente depois
                # da verificacao final do contexto.

                release_upload(record_id)

                result = {
                    "success": True,
                    "id": record_id,
                    "action": action,
                    "original_path": record["filename"],
                    "quarantine_path": quarantine_path
                }

                if external:

                    result["root_id"] = root_id

                return result
