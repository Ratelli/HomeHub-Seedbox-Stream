import os
import errno
import logging
import secrets
import hashlib

from contextlib import contextmanager


UPLOAD_CHUNK_SIZE = 1024 * 1024

UPLOAD_RESERVE_BYTES = 256 * 1024 * 1024


def reopen_created_external(directory, filename, descriptor, metadata, guard):
    """Retry a just-created FUSE descriptor without waiving any guard."""
    guard(directory)
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or metadata.st_ino <= 0 or metadata.st_size != 0:
        raise PermissionError('Arquivo recem-criado irregular')
    if not os.path.samestat(metadata, os.fstat(descriptor)):
        raise PermissionError('Descritor original alterado')
    fresh = os.open(filename, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        current = os.fstat(fresh)
        if (not os.path.samestat(metadata, current) or not stat.S_ISREG(current.st_mode)
                or current.st_nlink != 1 or current.st_size != 0
                or not os.path.samestat(current, os.stat(filename, dir_fd=directory, follow_symlinks=False))):
            raise PermissionError('Identidade do arquivo recem-criado divergente')
        guard(directory, fresh)
        if not os.path.samestat(current, os.stat(filename, dir_fd=directory, follow_symlinks=False)):
            raise PermissionError('Nome alterado durante reabertura')
        return fresh
    except BaseException:
        os.close(fresh)
        raise


class InsufficientStorage(RuntimeError):
    pass


class IncompleteUpload(RuntimeError):
    pass


def get_free_bytes(directory):

    storage = os.fstatvfs(directory)

    return storage.f_bavail * storage.f_frsize


def validate_upload_size(
    directory,
    expected_size,
    *,
    max_file_size_bytes=None
):

    if (
        type(expected_size) is not int
        or expected_size < 0
    ):

        raise ValueError("Tamanho de arquivo invalido")

    if max_file_size_bytes is not None:

        if (
            type(max_file_size_bytes) is not int
            or max_file_size_bytes <= 0
        ):

            raise ValueError(
                "Limite do sistema de arquivos invalido"
            )

        if expected_size > max_file_size_bytes:

            raise ValueError(
                "Arquivo excede o limite de tamanho "
                "do sistema de arquivos de destino"
            )

    free = get_free_bytes(directory)

    required = expected_size + UPLOAD_RESERVE_BYTES

    if required > free:

        raise InsufficientStorage(
            "Espaco insuficiente para receber o arquivo"
        )



def receive_upload(
    source,
    target,
    expected_size,
    *,
    on_chunk=None
):

    received = 0

    digest = hashlib.sha256()

    while received < expected_size:

        remaining = expected_size - received

        chunk = source.read(
            min(UPLOAD_CHUNK_SIZE, remaining)
        )

        if not chunk:

            raise IncompleteUpload(
                "Transferencia incompleta"
            )

        if len(chunk) > remaining:

            raise ValueError(
                "Arquivo maior que o tamanho informado"
            )

        target.write(chunk)

        digest.update(chunk)

        received += len(chunk)

        if on_chunk is not None:

            on_chunk(len(chunk))

    if source.read(1):

        raise ValueError(
            "Arquivo maior que o tamanho informado"
        )

    target.flush()

    os.fsync(target.fileno())

    return {
        "size_bytes": received,
        "sha256": digest.hexdigest()
    }


@contextmanager
def stage_upload(directory, source, expected_size):

    validate_upload_size(
        directory,
        expected_size
    )

    temporary_name = (
        ".ahs-upload-"
        + secrets.token_hex(16)
        + ".part"
    )

    descriptor = os.open(
        temporary_name,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | os.O_NOFOLLOW,
        0o600,
        dir_fd=directory
    )

    try:

        with os.fdopen(descriptor, "wb") as target:

            result = receive_upload(
                source,
                target,
                expected_size
            )


        yield {
            "temporary_name": temporary_name,
            "size_bytes": result["size_bytes"],
            "sha256": result["sha256"]
        }

    finally:

        try:

            os.unlink(
                temporary_name,
                dir_fd=directory
            )

        except FileNotFoundError:

            pass


import stat

from threading import Lock

from homehub_web.filecore.services.files import (
    open_directory,
    validate_relative_path,
    pending_file_keys,
    ensure_not_pending
)

from homehub_web.filecore.services.transfer_registry import (
    registry_lock,
    register_upload,
    record_identity,
    release_upload
)


from homehub_web.filecore.services.transfer_lock import TransferLock


upload_slot = TransferLock()


class UploadBusy(RuntimeError):
    pass


def same_file(directory, filename, metadata):

    current = os.stat(
        filename,
        dir_fd=directory,
        follow_symlinks=False
    )

    return (
        stat.S_ISREG(current.st_mode)
        and current.st_dev == metadata.st_dev
        and current.st_ino == metadata.st_ino
    )


def remove_owned_file(directory, filename, metadata):

    if not same_file(
        directory,
        filename,
        metadata
    ):

        raise RuntimeError(
            "Arquivo alterado externamente. "
            "Limpeza automatica bloqueada"
        )

    os.unlink(
        filename,
        dir_fd=directory
    )


def get_upload_scope(root_id, *, allow_external=False):

    if root_id == "files":

        from homehub_web.filecore.services.storage import internal_file_limit
        return {
            "root_id": "files",
            "volume_identity": None
        }, internal_file_limit()

    if not allow_external:

        raise PermissionError(
            "Upload externo ainda nao habilitado"
        )

    from homehub_web.filecore.services.external_root_access import (
        parse_external_root
    )

    from homehub_web.filecore.services.file_roots import get_root_catalog

    from homehub_web.filecore.services.volume_registry import (
        get_registered_identity
    )

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_scope
    )

    kind, volume_id = parse_external_root(root_id)

    if kind != "files":

        raise PermissionError(
            "Upload permitido somente em Arquivos gerais"
        )

    root = get_root_catalog().get(root_id)

    if (
        root is None
        or not root["available"]
        or not root["directory_writable"]
    ):

        raise PermissionError(
            "Armazenamento externo indisponivel"
        )

    record = {
        "root_id": root_id,
        "volume_identity": get_registered_identity(
            volume_id
        )
    }

    get_transfer_scope(record)

    return record, root["max_file_size_bytes"]


def check_external_filename(directory, filename):

    if (
        filename.endswith((".", " "))
        or any(char in filename for char in '<>:"|?*')
    ):

        raise ValueError(
            "Nome incompativel com armazenamento externo"
        )

    with os.scandir(directory) as entries:

        for index, entry in enumerate(entries):

            if index >= 10000:

                raise ValueError(
                    "Diretorio excede o limite de entradas"
                )

            if entry.name.casefold() == filename.casefold():

                raise FileExistsError(
                    "Ja existe um arquivo com este nome"
                )


def upload_file(
    filename,
    source,
    expected_size,
    *,
    relative_path="",
    root_id="files",
    allow_external=False
):

    import time

    from homehub_web.filecore.services.transfer_scope import (
        open_transfer_directory,
        verify_transfer_descriptors
    )

    from homehub_web.filecore.services.file_operations import validate_new_name
    validate_new_name(filename)
    parts = validate_relative_path(filename)

    if len(parts) != 1:

        raise ValueError(
            "Nome de arquivo invalido"
        )

    parent_parts = validate_relative_path(
        relative_path
    )

    if len(filename.encode("utf-8")) > 255:

        raise ValueError("Nome de arquivo muito longo")

    full_path = "/".join(
        parent_parts + [filename]
    )

    validate_relative_path(full_path)

    if not upload_slot.acquire(blocking=False):

        raise UploadBusy(
            "Ja existe um upload em andamento"
        )

    stage = "scope"
    try:

        record, max_file_size = get_upload_scope(
            root_id,
            allow_external=allow_external
        )

        external = root_id != "files"

        def guard(*descriptors):

            if external:

                verify_transfer_descriptors(
                    record,
                    *descriptors
                )

        def check_pending():

            keys = (
                pending_file_keys(root_id)
                if external
                else pending_file_keys()
            )

            ensure_not_pending(
                relative_path,
                keys
            )

            if external:

                ensure_not_pending(
                    full_path,
                    keys
                )

        with registry_lock:

            check_pending()

        directory_context = (
            open_transfer_directory(
                record,
                relative_path,
                writable=True
            )
            if external
            else open_directory(
                "files",
                relative_path
            )
        )

        stage = "open_directory"
        with directory_context as directory:

            guard(directory)

            if external:

                validate_upload_size(
                    directory,
                    expected_size,
                    max_file_size_bytes=max_file_size
                )

            else:

                validate_upload_size(
                    directory,
                    expected_size, max_file_size_bytes=max_file_size
                )

            with registry_lock:

                check_pending()

                check_external_filename(directory, filename)

                if external:

                    guard(directory)

                    upload_id = register_upload(
                        full_path,
                        expected_size,
                        root_id=root_id,
                        volume_identity=record[
                            "volume_identity"
                        ],
                        allow_external=True
                    )

                else:

                    upload_id = register_upload(
                        full_path,
                        expected_size
                    )

                try:

                    guard(directory)

                    stage = "create_file"
                    descriptor = os.open(
                        filename,
                        os.O_RDWR
                        | os.O_CREAT
                        | os.O_EXCL
                        | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=directory
                    )

                except FileExistsError:

                    guard(directory)

                    release_upload(upload_id)

                    raise

                except OSError:

                    if not external:

                        release_upload(upload_id)

                    raise

                try:

                    stage = "guard_after_create"
                    metadata = os.fstat(descriptor)
                    try:
                        guard(directory, descriptor)
                    except OSError as exc:
                        if not external or exc.errno != errno.EXDEV:
                            raise
                        stage = "reopen_created_external"
                        fresh = reopen_created_external(
                            directory, filename, descriptor, metadata, guard
                        )
                        os.close(descriptor)
                        descriptor = fresh
                        metadata = os.fstat(descriptor)
                        logging.getLogger(__name__).info(
                            "Upload: external descriptor revalidated after EXDEV"
                        )

                    if (
                        not stat.S_ISREG(metadata.st_mode)
                        or metadata.st_ino <= 0
                        or (
                            external
                            and metadata.st_nlink != 1
                        )
                    ):

                        raise RuntimeError(
                            "Identidade do arquivo invalida"
                        )

                    record_identity(
                        upload_id,
                        metadata
                    )

                    if external:

                        os.fsync(directory)

                        guard(directory, descriptor)

                except BaseException:

                    os.close(descriptor)

                    raise

            try:

                last_check = time.monotonic()
                bytes_since_check = 0

                def check_progress(size):

                    nonlocal last_check
                    nonlocal bytes_since_check

                    bytes_since_check += size

                    now = time.monotonic()

                    if (
                        bytes_since_check >= 8 * 1024**2
                        or now - last_check >= 1
                    ):

                        guard(directory, descriptor)

                        last_check = now
                        bytes_since_check = 0

                try:

                    stage = "receive_upload"
                    with os.fdopen(
                        descriptor,
                        "wb",
                        closefd=False
                    ) as target:

                        guard(directory, descriptor)

                        if external:

                            result = receive_upload(
                                source,
                                target,
                                expected_size,
                                on_chunk=check_progress
                            )

                        else:

                            result = receive_upload(
                                source,
                                target,
                                expected_size
                            )

                    guard(directory, descriptor)

                    stage = "verify_size_and_sha256"
                    current = os.fstat(descriptor)

                    if current.st_size != expected_size:

                        raise IncompleteUpload(
                            "Tamanho final incorreto"
                        )

                    digest = hashlib.sha256()
                    position = 0
                    while position < expected_size:
                        chunk = os.pread(descriptor, min(UPLOAD_CHUNK_SIZE, expected_size-position), position)
                        if not chunk:
                            raise IncompleteUpload("Leitura de verificacao incompleta")
                        digest.update(chunk)
                        position += len(chunk)
                        if external:
                            check_progress(len(chunk))
                    guard(directory, descriptor)
                    if digest.hexdigest() != result["sha256"] or os.fstat(descriptor).st_size != expected_size:
                        raise IncompleteUpload("SHA-256 do destino divergente")

                    if external:

                        if current.st_nlink != 1:

                            raise RuntimeError(
                                "Identidade final invalida"
                            )

                        os.fsync(directory)

                        guard(directory, descriptor)

                except BaseException:

                    # Preservar o comportamento interno.
                    # No externo, manter o registro para
                    # recuperacao em caso de interrupcao.

                    if not external:

                        with registry_lock:

                            remove_owned_file(
                                directory,
                                filename,
                                metadata
                            )

                            release_upload(upload_id)

                    raise

                stage = "verify_final_identity"
                with registry_lock:

                    if not same_file(
                        directory,
                        filename,
                        metadata
                    ):

                        raise RuntimeError(
                            "Arquivo alterado externamente"
                        )

                    guard(directory, descriptor)

                    if not external:

                        os.fsync(directory)
                        release_upload(upload_id)

                response = {
                    "success": True,
                    "id": upload_id,
                    "filename": filename,
                    "path": full_path,
                    "directory": relative_path,
                    "size_bytes": result["size_bytes"],
                    "sha256": result["sha256"]
                }

            finally:

                os.close(descriptor)

        stage = "release_registry"
        if external:

            # Somente liberar o registro apos a saida
            # bem-sucedida do contexto de armazenamento.

            with registry_lock:

                guard()

                release_upload(upload_id)

            response["root_id"] = root_id

        return response

    except Exception as exc:
        logging.getLogger(__name__).warning(
            "Upload failed: stage=%s exception=%s errno=%s",
            stage, type(exc).__name__, getattr(exc, "errno", None)
        )
        raise

    finally:

        upload_slot.release()
