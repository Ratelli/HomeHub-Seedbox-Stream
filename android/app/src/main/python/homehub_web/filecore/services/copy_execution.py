import os
import stat
import time

from contextlib import contextmanager

from homehub_web.filecore.services import files

from homehub_web.filecore.services.media_protection import (
    media_configuration_guard,
    guard_nas_media_sources
)

from homehub_web.filecore.services.file_operations import (
    prepare_copy,
    get_entry_metadata,
    check_torrent_conflicts,
    check_pending_tree,
    operation_directory,
    guard_operation,
    metadata_signature,
    get_operation_record
)

from homehub_web.filecore.services.torrent_protection import (
    get_torrent_protection
)

from homehub_web.filecore.services.uploads import (
    upload_slot,
    UploadBusy,
    receive_upload
)

from homehub_web.filecore.services.transfer_registry import (
    register_upload,
    record_identity,
    release_upload
)


class CopyCancelled(RuntimeError):
    pass


class SourceChanged(RuntimeError):
    pass


class CopyCleanupError(RuntimeError):
    pass


def identity(metadata):

    return (
        metadata.st_dev,
        metadata.st_ino,
        stat.S_IFMT(metadata.st_mode)
    )


def fingerprint(metadata):

    return (
        identity(metadata),
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns
    )


def verify_source(current, expected):

    if fingerprint(current) != fingerprint(expected):

        raise SourceChanged(
            "Arquivo ou diretorio de origem alterado"
        )


def split_path(path):

    parts = files.validate_relative_path(path)

    if not parts:

        raise ValueError("Caminho vazio")

    return "/".join(parts[:-1]), parts[-1]


def verify_copy_metadata(
    current,
    expected,
    volume_record=None
):

    verify_source(current, expected)

    if volume_record is not None:

        if (
            metadata_signature(current)
            != metadata_signature(expected)
        ):

            raise SourceChanged(
                "Metadados do item alterados"
            )


@contextmanager
def open_copy_source(
    root_id,
    path,
    expected,
    *,
    volume_record=None
):

    if volume_record is None:

        stream, _, size = files.open_download(
            root_id,
            path
        )

        with stream:

            verify_source(
                os.fstat(stream.fileno()),
                expected
            )

            if size != expected.st_size:

                raise SourceChanged(
                    "Tamanho da origem alterado"
                )

            yield stream, size

            verify_source(
                os.fstat(stream.fileno()),
                expected
            )

        return

    parent, name = split_path(path)

    with operation_directory(
        root_id,
        parent,
        record=volume_record
    ) as directory:

        guard_operation(
            volume_record,
            directory
        )

        current = os.stat(
            name,
            dir_fd=directory,
            follow_symlinks=False
        )

        verify_copy_metadata(
            current,
            expected,
            volume_record
        )

        if (
            not stat.S_ISREG(current.st_mode)
            or current.st_nlink != 1
            or current.st_ino <= 0
        ):

            raise PermissionError(
                "Origem externa invalida"
            )

        descriptor = os.open(
            name,
            os.O_RDONLY
            | os.O_NOFOLLOW
            | os.O_NONBLOCK,
            dir_fd=directory
        )

        try:

            guard_operation(
                volume_record,
                directory,
                descriptor
            )

            verify_copy_metadata(
                os.fstat(descriptor),
                expected,
                volume_record
            )

            with os.fdopen(
                descriptor,
                "rb",
                closefd=False
            ) as stream:

                yield stream, expected.st_size

                guard_operation(
                    volume_record,
                    directory,
                    descriptor
                )

                verify_copy_metadata(
                    os.fstat(descriptor),
                    expected,
                    volume_record
                )

                current = os.stat(
                    name,
                    dir_fd=directory,
                    follow_symlinks=False
                )

                verify_copy_metadata(
                    current,
                    expected,
                    volume_record
                )

        finally:

            os.close(descriptor)


@contextmanager
def destination_parent(
    path,
    owned,
    *,
    destination_root="files",
    volume_record=None
):

    parent, name = split_path(path)

    if (
        destination_root != "files"
        and volume_record is None
    ):

        raise PermissionError(
            "Identidade do destino obrigatoria"
        )

    with operation_directory(
        destination_root,
        parent,
        record=volume_record
    ) as directory:

        guard_operation(
            volume_record,
            directory
        )

        expected = owned.get(parent)

        if (
            expected is None
            or identity(os.fstat(directory)) != expected
        ):

            raise CopyCleanupError(
                "Diretorio de destino alterado externamente"
            )

        yield directory, name

        guard_operation(
            volume_record,
            directory
        )

        if volume_record is not None:

            if identity(os.fstat(directory)) != expected:

                raise CopyCleanupError(
                    "Diretorio de destino alterado"
                )


def cleanup_created(created, owned):

    for path, metadata in reversed(created):

        with destination_parent(
            path,
            owned
        ) as (directory, name):

            current = os.stat(
                name,
                dir_fd=directory,
                follow_symlinks=False
            )

            if identity(current) != identity(metadata):

                raise CopyCleanupError(
                    "Item alterado externamente. "
                    "Limpeza bloqueada"
                )

            if stat.S_ISDIR(metadata.st_mode):

                os.rmdir(
                    name,
                    dir_fd=directory
                )

            else:

                os.unlink(
                    name,
                    dir_fd=directory
                )


def execute_copy(
    source_root,
    source_paths,
    destination_root,
    destination_path="",
    *,
    on_progress=None,
    is_cancelled=None,
    relocate=False,
    rename_to=None,
    allow_external=False,
    allow_external_relocation=False,
    expected_records=None
):

    if relocate and (
        source_root != "files"
        or destination_root != "files"
    ):

        if not (
            allow_external is True
            and allow_external_relocation is True
            and (
                source_root == "files"
                or source_root not in files.FILE_ROOTS
            )
        ):

            raise PermissionError(
                "Movimentacao externa nao autorizada"
            )

    if rename_to is not None and not relocate:

        raise ValueError(
            "Renomeacao exige modo de movimentacao"
        )

    if not upload_slot.acquire(blocking=False):

        raise UploadBusy(
            "Existe uma transferencia em andamento"
        )

    try:

        options = {}

        source_record = None
        destination_record = None

        multivolume = (
            source_root not in files.FILE_ROOTS
            or destination_root != "files"
        )

        if multivolume:

            if allow_external is not True:

                raise PermissionError(
                    "Copia externa nao autorizada"
                )

            source_record = (
                get_operation_record(
                    source_root,
                    allow_external=True
                )
                if source_root not in files.FILE_ROOTS
                else None
            )

            destination_record = (
                get_operation_record(
                    destination_root,
                    allow_external=True
                )
                if destination_root != "files"
                else None
            )

            options["volume_records"] = (
                source_record,
                destination_record
            )

            if rename_to is not None:

                if (
                    source_root != destination_root
                    or len(source_paths) != 1
                    or split_path(
                        source_paths[0]
                    )[0] != destination_path
                ):

                    raise ValueError(
                        "Renomeacao deve permanecer "
                        "no mesmo diretorio"
                    )

        if expected_records is not None:

            if expected_records != (
                source_record,
                destination_record
            ):

                raise PermissionError(
                    "Identidade dos volumes alterada "
                    "apos solicitacao da operacao"
                )

        if relocate:

            if source_record is not None:

                from homehub_web.filecore.services.media_protection import (
                    guard_transfer_media_sources
                )

                guard = guard_transfer_media_sources(
                    source_record,
                    source_paths
                )

            else:

                guard = guard_nas_media_sources(
                    source_paths
                )

        else:

            guard = media_configuration_guard()

        with guard:

            return _execute_copy(
                source_root,
                source_paths,
                destination_root,
                destination_path,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
                relocate=relocate,
                rename_to=rename_to,
                **options
            )

    finally:

        upload_slot.release()


def _execute_copy(
    source_root,
    source_paths,
    destination_root,
    destination_path,
    *,
    on_progress,
    is_cancelled,
    relocate,
    rename_to,
    volume_records=None
):

    multivolume = volume_records is not None

    source_record, destination_record = (
        volume_records
        if multivolume
        else (None, None)
    )

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_root_path
    )

    source_base = (
        get_transfer_root_path(source_record)
        if source_record is not None
        else None
    )

    destination_base = (
        get_transfer_root_path(destination_record)
        if destination_record is not None
        else None
    )

    source_options = (
        {"record": source_record}
        if source_record is not None
        else {}
    )

    destination_options = (
        {
            "destination_root": destination_root,
            "volume_record": destination_record
        }
        if destination_record is not None
        else {}
    )

    source_tree_options = (
        {"volume_record": source_record}
        if source_record is not None
        else {}
    )

    destination_tree_options = (
        {"volume_record": destination_record}
        if destination_record is not None
        else {}
    )

    plan_options = (
        {
            "allow_external": True,
            "expected_records": volume_records
        }
        if multivolume
        else {}
    )

    def source_metadata(path):

        return get_entry_metadata(
            source_root,
            path,
            **source_options
        )

    def guard_volumes():

        guard_operation(source_record)

        guard_operation(destination_record)

    def destination_pending():

        return (
            files.pending_file_keys(destination_root)
            if destination_record is not None
            else files.pending_file_keys()
        )

    def check_source_pending(path):

        if source_record is not None:

            check_pending_tree(
                path,
                files.pending_file_keys(source_root)
            )

        elif source_root == "files":

            check_pending_tree(
                path,
                files.pending_file_keys()
            )

    manifests = []

    plan = prepare_copy(
        source_root,
        source_paths,
        destination_root,
        destination_path,
        manifests=manifests,
        rename_to=rename_to,
        **plan_options
    )

    if source_base is None:

        source_base = files.FILE_ROOTS[
            source_root
        ]["path"]

    if destination_base is None:

        destination_base = files.FILE_ROOTS[
            destination_root
        ]["path"]

    guard_volumes()

    completed = []
    hashes = []

    copied_bytes = 0
    copied_files = 0
    current_path = ""
    phase = "copying"

    def check_cancelled():

        if is_cancelled and is_cancelled():

            raise CopyCancelled(
                "Copia cancelada"
            )

    def emit():

        if on_progress:

            on_progress({
                "copied_bytes": copied_bytes,
                "total_bytes": plan["size_bytes"],
                "copied_files": copied_files,
                "total_files": plan["files"],
                "completed_items": len(completed),
                "total_items": plan["selected_items"],
                "current_path": current_path,
                "phase": phase
            })

    def on_chunk(size):

        nonlocal copied_bytes

        copied_bytes += size

        emit()

        check_cancelled()

    check_cancelled()

    emit()

    with operation_directory(
        destination_root,
        destination_path,
        record=destination_record
    ) as directory:

        guard_operation(
            destination_record,
            directory
        )

        base_identity = identity(
            os.fstat(directory)
        )

    for item, manifest in zip(
        plan["entries"],
        manifests,
        strict=True
    ):

        check_cancelled()

        phase = "copying"

        source = item["source"]
        target = item["destination"]

        snapshot = get_torrent_protection()

        check_torrent_conflicts(
            source_base / source,
            snapshot
        )

        check_torrent_conflicts(
            destination_base / target,
            snapshot
        )

        created = []

        owned = {
            destination_path: base_identity
        }

        untracked = False

        commit_started = False

        with files.registry_lock:

            pending = destination_pending()

            files.ensure_not_pending(
                target,
                pending
            )

            if multivolume:

                check_source_pending(source)

                check_pending_tree(target, pending)

                guard_volumes()

                if relocate:

                    from homehub_web.filecore.services.relocation_source import (
                        capture_relocation_parents
                    )

                    source_parents = (
                        capture_relocation_parents(
                            source_root,
                            source,
                            manifest,
                            source_record=source_record
                        )
                    )

            registry_options = (
                {
                    "root_id": destination_root,
                    "volume_identity": destination_record[
                        "volume_identity"
                    ],
                    "allow_external": True
                }
                if destination_record is not None
                else {}
            )

            upload_id = register_upload(
                target,
                item["size_bytes"],
                **registry_options
            )

        try:

            for record in manifest:

                check_cancelled()

                source_path = record["path"]

                expected = record["metadata"]

                verify_copy_metadata(
                    source_metadata(source_path),
                    expected,
                    source_record
                )

                suffix = source_path[len(source):]

                target_path = target + suffix

                current_path = target_path

                emit()

                is_directory = stat.S_ISDIR(
                    expected.st_mode
                )

                descriptor = None

                try:

                    with destination_parent(
                        target_path,
                        owned,
                        **destination_options
                    ) as (directory, name):

                        if multivolume:

                            guard_operation(source_record)

                            guard_operation(
                                destination_record,
                                directory
                            )

                        if destination_record is not None:

                            from homehub_web.filecore.services.uploads import (
                                check_external_filename
                            )

                            check_external_filename(
                                directory,
                                name
                            )

                        if is_directory:

                            os.mkdir(
                                name,
                                mode=0o700,
                                dir_fd=directory
                            )

                            untracked = True

                            metadata = os.stat(
                                name,
                                dir_fd=directory,
                                follow_symlinks=False
                            )

                            if not stat.S_ISDIR(
                                metadata.st_mode
                            ):

                                raise CopyCleanupError(
                                    "Destino invalido"
                                )

                        else:

                            descriptor = os.open(
                                name,
                                os.O_WRONLY
                                | os.O_CREAT
                                | os.O_EXCL
                                | os.O_NOFOLLOW,
                                0o600,
                                dir_fd=directory
                            )

                            untracked = True

                            metadata = os.fstat(
                                descriptor
                            )

                            if not stat.S_ISREG(
                                metadata.st_mode
                            ):

                                raise CopyCleanupError(
                                    "Destino invalido"
                                )

                        if metadata.st_ino <= 0:

                            raise CopyCleanupError(
                                "Identidade de destino invalida"
                            )

                        if destination_record is not None:

                            check_fd = (
                                os.open(
                                    name,
                                    os.O_PATH | os.O_NOFOLLOW,
                                    dir_fd=directory
                                )
                                if is_directory
                                else descriptor
                            )

                            try:

                                guard_operation(
                                    destination_record,
                                    directory,
                                    check_fd
                                )

                                current = os.fstat(
                                    check_fd
                                )

                                named = os.stat(
                                    name,
                                    dir_fd=directory,
                                    follow_symlinks=False
                                )

                                verify_copy_metadata(
                                    current,
                                    metadata,
                                    destination_record
                                )

                                verify_copy_metadata(
                                    named,
                                    metadata,
                                    destination_record
                                )

                                if (
                                    not is_directory
                                    and current.st_nlink != 1
                                ):

                                    raise CopyCleanupError(
                                        "Link fisico no destino"
                                    )

                            finally:

                                if is_directory:

                                    os.close(check_fd)

                        created.append((
                            target_path,
                            metadata
                        ))

                        owned[target_path] = identity(
                            metadata
                        )

                        untracked = False

                        if target_path == target:

                            record_identity(
                                upload_id,
                                metadata
                            )

                        if multivolume:

                            os.fsync(directory)

                            guard_operation(
                                destination_record,
                                directory
                            )

                    if is_directory:

                        continue

                    with open_copy_source(
                        source_root,
                        source_path,
                        expected,
                        volume_record=source_record
                    ) as (stream, size):

                        checked_bytes = 0

                        last_check = time.monotonic()

                        def guard_streams():

                            guard_operation(
                                source_record,
                                stream.fileno()
                            )

                            guard_operation(
                                destination_record,
                                descriptor
                            )

                        def transfer_chunk(size):

                            nonlocal checked_bytes
                            nonlocal last_check

                            checked_bytes += size

                            now = time.monotonic()

                            if multivolume and (
                                checked_bytes >= 8 * 1024 * 1024
                                or now - last_check >= 1
                            ):

                                guard_streams()

                                checked_bytes = 0

                                last_check = now

                            on_chunk(size)

                        if multivolume:

                            guard_streams()

                        with os.fdopen(
                            descriptor,
                            "wb",
                            closefd=False
                        ) as output:

                            result = receive_upload(
                                stream,
                                output,
                                size,
                                on_chunk=(
                                    transfer_chunk
                                    if multivolume
                                    else on_chunk
                                )
                            )

                        if multivolume:

                            guard_streams()

                            current = os.fstat(
                                descriptor
                            )

                            if (
                                destination_record is not None
                                and current.st_nlink != 1
                            ):

                                raise CopyCleanupError(
                                    "Link fisico no destino"
                                )

                    if (
                        os.fstat(descriptor).st_size
                        != expected.st_size
                    ):

                        raise RuntimeError(
                            "Tamanho da copia incorreto"
                        )

                    hashes.append({
                        "source": source_path,
                        "destination": target_path,
                        "sha256": result["sha256"]
                    })

                    copied_files += 1

                    emit()

                finally:

                    if descriptor is not None:

                        os.close(descriptor)

            check_cancelled()

            for record in manifest:

                verify_copy_metadata(
                    source_metadata(record["path"]),
                    record["metadata"],
                    source_record
                )

            for path, metadata in created:

                with destination_parent(
                    path,
                    owned,
                    **destination_options
                ) as (directory, name):

                    current = os.stat(
                        name,
                        dir_fd=directory,
                        follow_symlinks=False
                    )

                    if identity(current) != identity(metadata):

                        raise CopyCleanupError(
                            "Destino alterado externamente"
                        )

            if multivolume:

                phase = "verifying"

                emit()

                verified = verify_relocation_destination(
                    created,
                    owned,
                    hashes,
                    check_cancelled,
                    **destination_options
                )

                source_records = [
                    (
                        entry["path"],
                        entry["metadata"]
                    )
                    for entry in manifest
                ]

                with files.registry_lock:

                    snapshot = get_torrent_protection()

                    check_torrent_conflicts(
                        source_base / source,
                        snapshot
                    )

                    check_torrent_conflicts(
                        destination_base / target,
                        snapshot
                    )

                    check_source_pending(source)

                    if target.casefold() not in (
                        destination_pending()
                    ):

                        raise CopyCleanupError(
                            "Registro de destino ausente"
                        )

                    verify_tree_contents(
                        source_root,
                        source_records,
                        tree_children(
                            path for path, _
                            in source_records
                        ),
                        **source_tree_options
                    )

                    verify_tree_contents(
                        destination_root,
                        verified,
                        tree_children(
                            path for path, _ in verified
                        ),
                        **destination_tree_options
                    )

                    check_cancelled()

                    guard_volumes()

                    if relocate:

                        from homehub_web.filecore.services.relocation_source import (
                            remove_multivolume_source
                        )

                        # A partir deste ponto, o destino
                        # verificado nunca sera apagado
                        # como tentativa de rollback.

                        commit_started = True

                        release_upload(upload_id)

                        phase = "removing_source"

                        emit()

                        remove_multivolume_source(
                            source_root,
                            source,
                            destination_root,
                            target,
                            manifest,
                            verified,
                            source_parents,
                            owned,
                            source_record=source_record,
                            destination_record=destination_record
                        )

                    else:

                        release_upload(upload_id)

            if relocate and not multivolume:

                phase = "verifying"

                emit()

                verified = verify_relocation_destination(
                    created,
                    owned,
                    hashes,
                    check_cancelled
                )

                source_records = [
                    (
                        record["path"],
                        record["metadata"]
                    )
                    for record in manifest
                ]

                with files.registry_lock:

                    snapshot = get_torrent_protection()

                    base = files.FILE_ROOTS["files"]["path"]

                    check_torrent_conflicts(
                        base / source,
                        snapshot
                    )

                    check_torrent_conflicts(
                        base / target,
                        snapshot
                    )

                    pending = files.pending_file_keys()

                    check_pending_tree(source, pending)

                    if target.casefold() not in pending:

                        raise CopyCleanupError(
                            "Registro de destino ausente"
                        )

                    verify_tree_contents(
                        source_root,
                        source_records,
                        tree_children(
                            path for path, _ in source_records
                        )
                    )

                    verify_tree_contents(
                        "files",
                        verified,
                        tree_children(
                            path for path, _ in verified
                        )
                    )

                    check_cancelled()

                    # A partir daqui, nunca apagar o destino
                    # como tentativa de desfazer a operacao.

                    commit_started = True

                    phase = "removing_source"

                    emit()

                    release_upload(upload_id)

                    remove_relocation_source(
                        source_root,
                        source,
                        target,
                        manifest,
                        verified
                    )

        except Exception as error:

            if multivolume:

                if commit_started:

                    raise RelocationIncomplete(
                        "Destino verificado preservado. "
                        "Remocao da origem ou publicacao "
                        "nao confirmada integralmente. "
                        "Confira origem e destino."
                    ) from error

                # A origem permanece intacta.
                # O destino e o registro pendente
                # ficam disponiveis para recuperacao.
                # Nao tentar limpeza em outro volume.

                if untracked:

                    raise CopyCleanupError(
                        "Destino sem identidade confirmada. "
                        "Registro pendente preservado"
                    ) from error

                raise

            if commit_started:

                raise RelocationIncomplete(
                    "Destino verificado preservado. "
                    "Remocao da origem ou publicacao "
                    "nao confirmada integralmente. "
                    "Confira origem e destino."
                ) from error

            if untracked:

                raise CopyCleanupError(
                    "Destino sem identidade confirmada. "
                    "Registro pendente preservado"
                )

            try:

                with files.registry_lock:

                    cleanup_created(
                        created,
                        owned
                    )

                    release_upload(upload_id)

            except Exception as error:

                raise CopyCleanupError(
                    "Nao foi possivel limpar a copia. "
                    "Registro pendente preservado"
                ) from error

            raise

        if not relocate and not multivolume:

            # Original Alpha verifies relocation and multivolume copies.
            # Also verify ordinary internal copies before publishing.
            verify_relocation_destination(created, owned, hashes, check_cancelled)
            with files.registry_lock:

                release_upload(upload_id)

        completed.append(target)

        phase = "item_completed"

        emit()

    return {
        "success": True,
        "completed": completed,
        "copied_bytes": copied_bytes,
        "copied_files": copied_files,
        "hashes": hashes
    }


class RelocationIncomplete(RuntimeError):
    pass


def tree_children(paths):

    children = {}

    for path in paths:

        parent, name = split_path(path)

        children.setdefault(
            parent,
            set()
        ).add(name)

    return children


def verify_tree_contents(
    root_id,
    records,
    children,
    *,
    volume_record=None
):

    options = (
        {"record": volume_record}
        if volume_record is not None
        else {}
    )

    for path, metadata in records:

        current = get_entry_metadata(
            root_id,
            path,
            **options
        )

        verify_copy_metadata(
            current,
            metadata,
            volume_record
        )

        if stat.S_ISDIR(metadata.st_mode):

            with operation_directory(
                root_id,
                path,
                record=volume_record
            ) as directory:

                guard_operation(
                    volume_record,
                    directory
                )

                verify_copy_metadata(
                    os.fstat(directory),
                    metadata,
                    volume_record
                )

                with os.scandir(directory) as entries:

                    names = {
                        entry.name
                        for entry in entries
                    }

                if names != children.get(path, set()):

                    raise SourceChanged(
                        "Conteudo do diretorio alterado"
                    )

                if volume_record is not None:

                    guard_operation(
                        volume_record,
                        directory
                    )

                    verify_copy_metadata(
                        os.fstat(directory),
                        metadata,
                        volume_record
                    )

    guard_operation(volume_record)


def verify_relocation_destination(
    created,
    owned,
    hashes,
    check_cancelled,
    *,
    destination_root="files",
    volume_record=None
):

    import hashlib

    if (
        destination_root != "files"
        and volume_record is None
    ):

        raise PermissionError(
            "Identidade do destino obrigatoria"
        )

    verified = []

    options = (
        {
            "destination_root": destination_root,
            "volume_record": volume_record
        }
        if volume_record is not None
        else {}
    )

    expected_hashes = {
        item["destination"]: item["sha256"]
        for item in hashes
    }

    for path, original_metadata in created:

        check_cancelled()

        with destination_parent(
            path,
            owned,
            **options
        ) as (directory, name):

            current = os.stat(
                name,
                dir_fd=directory,
                follow_symlinks=False
            )

            if identity(current) != identity(original_metadata):

                raise SourceChanged(
                    "Destino alterado durante a copia"
                )

            if stat.S_ISREG(current.st_mode):

                if (
                    volume_record is not None
                    and current.st_nlink != 1
                ):

                    raise PermissionError(
                        "Link fisico no destino"
                    )

                descriptor = os.open(
                    name,
                    os.O_RDONLY
                    | os.O_NOFOLLOW
                    | os.O_NONBLOCK,
                    dir_fd=directory
                )

                with os.fdopen(descriptor, "rb") as stream:

                    before = os.fstat(
                        stream.fileno()
                    )

                    guard_operation(
                        volume_record,
                        directory,
                        stream.fileno()
                    )

                    verify_copy_metadata(
                        before,
                        current,
                        volume_record
                    )

                    digest = hashlib.sha256()

                    checked_bytes = 0

                    while chunk := stream.read(1024 * 1024):

                        check_cancelled()

                        digest.update(chunk)

                        checked_bytes += len(chunk)

                        if (
                            volume_record is not None
                            and checked_bytes >= 8 * 1024 * 1024
                        ):

                            guard_operation(
                                volume_record,
                                directory,
                                stream.fileno()
                            )

                            checked_bytes = 0

                    guard_operation(
                        volume_record,
                        directory,
                        stream.fileno()
                    )

                    verify_copy_metadata(
                        os.fstat(stream.fileno()),
                        before,
                        volume_record
                    )

                    if volume_record is not None:

                        verify_copy_metadata(
                            os.stat(
                                name,
                                dir_fd=directory,
                                follow_symlinks=False
                            ),
                            before,
                            volume_record
                        )

                    if digest.hexdigest() != expected_hashes[path]:

                        raise SourceChanged(
                            "Integridade SHA-256 do destino invalida"
                        )

            verified.append((path, current))

    tree_options = (
        {"volume_record": volume_record}
        if volume_record is not None
        else {}
    )

    verify_tree_contents(
        destination_root,
        verified,
        tree_children(
            path for path, _ in verified
        ),
        **tree_options
    )

    # Confirma a gravacao das entradas dos diretorios
    # antes de permitir a remocao da origem.

    directories = {
        split_path(path)[0]
        for path, _ in verified
    }

    directories.update(
        path
        for path, metadata in verified
        if stat.S_ISDIR(metadata.st_mode)
    )

    for path in directories:

        check_cancelled()

        with operation_directory(
            destination_root,
            path,
            record=volume_record
        ) as directory:

            guard_operation(
                volume_record,
                directory
            )

            if identity(os.fstat(directory)) != owned[path]:

                raise SourceChanged(
                    "Diretorio de destino alterado"
                )

            os.fsync(directory)

            guard_operation(
                volume_record,
                directory
            )

    guard_operation(volume_record)

    return verified


def remove_relocation_source(
    source_root,
    source,
    target,
    manifest,
    verified
):

    source_directories = {
        record["path"]: identity(record["metadata"])
        for record in manifest
        if stat.S_ISDIR(record["metadata"].st_mode)
    }

    outer_parent, _ = split_path(source)

    with files.open_directory(
        source_root,
        outer_parent
    ) as directory:

        source_directories[outer_parent] = identity(
            os.fstat(directory)
        )

    verified_targets = dict(verified)

    # Ordem inversa: arquivos e subpastas
    # sao removidos antes da pasta superior.

    for record in reversed(manifest):

        path = record["path"]

        expected = record["metadata"]

        destination = target + path[len(source):]

        verify_source(
            get_entry_metadata(
                "files",
                destination
            ),
            verified_targets[destination]
        )

        parent, name = split_path(path)

        with files.open_directory(
            source_root,
            parent
        ) as directory:

            if identity(os.fstat(directory)) != source_directories[parent]:

                raise SourceChanged(
                    "Diretorio de origem alterado"
                )

            current = os.stat(
                name,
                dir_fd=directory,
                follow_symlinks=False
            )

            if stat.S_ISDIR(expected.st_mode):

                if identity(current) != identity(expected):

                    raise SourceChanged(
                        "Pasta de origem alterada"
                    )

                os.rmdir(
                    name,
                    dir_fd=directory
                )

            else:

                verify_source(current, expected)

                os.unlink(
                    name,
                    dir_fd=directory
                )
