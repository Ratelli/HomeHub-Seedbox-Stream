from homehub_web.filecore.services.media_protection import guard_nas_media_sources

from homehub_web.filecore.services import files

from homehub_web.filecore.services.file_operations import (
    MAX_SELECTION,
    MAX_COPY_ENTRIES,
    paths_overlap,
    check_pending_tree,
    check_torrent_conflicts,
    inspect_tree,
    get_operation_record,
    operation_directory,
    guard_operation,
    metadata_signature
)

from homehub_web.filecore.services.torrent_protection import (
    get_torrent_protection
)


def prepare_delete(
    source_paths,
    *,
    manifests=None,
    record=None
):

    if record is None:

        with guard_nas_media_sources(source_paths):

            return _prepare_delete(
                source_paths,
                manifests=manifests
            )

    from homehub_web.filecore.services.media_protection import (
        guard_transfer_media_sources
    )

    with guard_transfer_media_sources(
        record,
        source_paths
    ):

        return _prepare_delete(
            source_paths,
            manifests=manifests,
            record=record
        )


def _prepare_delete(
    source_paths,
    *,
    manifests=None,
    record=None
):

    if (
        not isinstance(source_paths, list)
        or not 1 <= len(source_paths) <= MAX_SELECTION
        or not all(
            isinstance(path, str)
            for path in source_paths
        )
    ):

        raise ValueError(
            "Selecao de arquivos invalida"
        )

    if record is None:

        root_id = "files"

        base = files.FILE_ROOTS[root_id]["path"]

    else:

        from homehub_web.filecore.services.transfer_scope import (
            get_transfer_scope,
            get_transfer_root_path
        )

        root_id, _ = get_transfer_scope(record)

        if root_id == "files":

            raise PermissionError(
                "Escopo externo invalido"
            )

        base = get_transfer_root_path(record)

    selection = []

    for path in source_paths:

        parts = files.validate_relative_path(path)

        if not parts:

            raise ValueError(
                "A raiz nao pode ser excluida"
            )

        absolute = base / path

        for previous in selection:

            if paths_overlap(
                absolute,
                base / previous
            ):

                raise ValueError(
                    "Selecao duplicada ou sobreposta"
                )

        selection.append(path)

    snapshot = get_torrent_protection()

    totals = {
        "files": 0,
        "directories": 0,
        "size_bytes": 0
    }

    entries = []

    with files.registry_lock:

        pending = (
            files.pending_file_keys(root_id)
            if record is not None
            else files.pending_file_keys()
        )

        for path in selection:

            check_pending_tree(
                path,
                pending
            )

            check_torrent_conflicts(
                base / path,
                snapshot
            )

            remaining = (
                MAX_COPY_ENTRIES
                - totals["files"]
                - totals["directories"]
            )

            manifest = (
                [] if manifests is not None
                else None
            )

            options = (
                {"record": record}
                if record is not None
                else {}
            )

            details = inspect_tree(
                root_id,
                path,
                remaining,
                manifest=manifest,
                **options
            )

            if manifests is not None:

                manifests.append(manifest)

            entries.append({
                "path": path,
                "name": path.split("/")[-1],
                **details
            })

            for key in totals:

                totals[key] += details[key]

    return {
        "success": True,
        "operation": "delete",
        "source_root": root_id,
        "selected_items": len(entries),
        "entries": entries,
        "estimated_released_bytes": totals["size_bytes"],
        "permanent": True,
        **totals
    }


import os
import stat
import json
import hmac
import hashlib

from homehub_web.filecore.services.uploads import (
    upload_slot,
    UploadBusy
)

from homehub_web.filecore.services.copy_execution import (
    identity,
    fingerprint,
    verify_source,
    verify_tree_contents,
    tree_children,
    split_path,
    SourceChanged
)


class DeletionPlanChanged(RuntimeError):
    pass


class DeletionIncomplete(RuntimeError):

    def __init__(self, report):

        super().__init__(
            "Exclusao parcialmente realizada. "
            "Confira os itens restantes."
        )

        self.report = report


def build_delete_plan(
    source_paths,
    *,
    record=None
):

    manifests = []

    options = (
        {"record": record}
        if record is not None
        else {}
    )

    plan = prepare_delete(
        source_paths,
        manifests=manifests,
        **options
    )

    root_id = plan["source_root"]

    if record is None:

        base = files.FILE_ROOTS["files"]["path"]

    else:

        from homehub_web.filecore.services.transfer_scope import (
            get_transfer_root_path
        )

        base = get_transfer_root_path(record)

    parents = {}

    records = []

    for manifest in manifests:

        for entry_record in manifest:

            path = entry_record["path"]

            metadata = entry_record["metadata"]

            if metadata.st_ino <= 0:

                raise PermissionError(
                    "Identidade do arquivo invalida"
                )

            parent, _ = split_path(path)

            if parent not in parents:

                with operation_directory(
                    root_id,
                    parent,
                    record=record
                ) as directory:

                    guard_operation(record, directory)

                    parents[parent] = identity(
                        os.fstat(directory)
                    )

                    guard_operation(record, directory)

            records.append((
                path,
                fingerprint(metadata),
                metadata.st_nlink
            ))

    payload = {
        "root": str(base),
        "selection": source_paths,
        "records": sorted(records),
        "parents": parents
    }

    if record is not None:

        payload["root_id"] = root_id

        payload["volume_identity"] = record[
            "volume_identity"
        ]

        guard_operation(record)

    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":")
    ).encode("utf-8")

    confirmation_token = hashlib.sha256(
        encoded
    ).hexdigest()

    plan["confirmation_token"] = confirmation_token

    return plan, manifests, parents


def prepare_delete_confirmation(
    source_paths,
    *,
    root_id="files",
    allow_external=False
):

    with files.registry_lock:

        record = get_operation_record(
            root_id,
            allow_external=allow_external
        )

        options = (
            {"record": record}
            if record is not None
            else {}
        )

        plan, _, _ = build_delete_plan(
            source_paths,
            **options
        )

    return plan


def verify_delete_manifest(
    manifest,
    *,
    volume_record=None
):

    if volume_record is not None:

        if not manifest:

            raise ValueError("Manifesto vazio")

        from homehub_web.filecore.services.transfer_scope import (
            get_transfer_scope
        )

        root_id, _ = get_transfer_scope(
            volume_record
        )

        actual = []

        inspect_tree(
            root_id,
            manifest[0]["path"],
            MAX_COPY_ENTRIES,
            manifest=actual,
            record=volume_record
        )

        expected_entries = {
            entry["path"]: metadata_signature(
                entry["metadata"]
            )
            for entry in manifest
        }

        actual_entries = {
            entry["path"]: metadata_signature(
                entry["metadata"]
            )
            for entry in actual
        }

        if (
            len(expected_entries) != len(manifest)
            or len(actual_entries) != len(actual)
            or expected_entries != actual_entries
        ):

            raise SourceChanged(
                "Conteudo alterado apos planejamento"
            )

        guard_operation(volume_record)

        return


    records = [
        (
            record["path"],
            record["metadata"]
        )
        for record in manifest
    ]

    verify_tree_contents(
        "files",
        records,
        tree_children(
            path for path, _ in records
        )
    )


def remove_record(record, parents):

    path = record["path"]

    expected = record["metadata"]

    parent, name = split_path(path)

    with files.open_directory(
        "files",
        parent
    ) as directory:

        if identity(
            os.fstat(directory)
        ) != parents[parent]:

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
                    "Pasta alterada"
                )

            os.rmdir(
                name,
                dir_fd=directory
            )

        else:

            verify_source(
                current,
                expected
            )

            if (
                not stat.S_ISREG(current.st_mode)
                or current.st_nlink > 1
            ):

                raise PermissionError(
                    "Arquivo especial ou link nao permitido"
                )

            os.unlink(
                name,
                dir_fd=directory
            )


def execute_delete(
    source_paths,
    confirmation_token,
    *,
    confirm=False,
    on_progress=None,
    root_id="files",
    allow_external=False
):

    if confirm is not True:

        raise ValueError(
            "Confirmacao explicita obrigatoria"
        )

    if (
        not isinstance(confirmation_token, str)
        or len(confirmation_token) != 64
        or any(
            char not in "0123456789abcdef"
            for char in confirmation_token
        )
    ):

        raise ValueError(
            "Identificador de planejamento invalido"
        )

    if not upload_slot.acquire(blocking=False):

        raise UploadBusy(
            "Existe outra transferencia em andamento"
        )

    try:

        volume_record = get_operation_record(
            root_id,
            allow_external=allow_external
        )

        if volume_record is None:

            media_guard = guard_nas_media_sources(
                source_paths
            )

        else:

            from homehub_web.filecore.services.media_protection import (
                guard_transfer_media_sources
            )

            media_guard = guard_transfer_media_sources(
                volume_record,
                source_paths
            )

        options = (
            {"volume_record": volume_record}
            if volume_record is not None
            else {}
        )

        with media_guard:

            with files.registry_lock:

                return _execute_delete(
                    source_paths,
                    confirmation_token,
                    on_progress=on_progress,
                    **options
                )

    finally:

        upload_slot.release()


def _execute_delete(
    source_paths,
    confirmation_token,
    *,
    on_progress,
    volume_record=None
):

    external = volume_record is not None

    plan_options = (
        {"record": volume_record}
        if external else {}
    )

    manifest_options = (
        {"volume_record": volume_record}
        if external else {}
    )

    plan, manifests, parents = build_delete_plan(
        source_paths,
        **plan_options
    )

    root_id = plan["source_root"]

    if not hmac.compare_digest(
        confirmation_token,
        plan["confirmation_token"]
    ):

        raise DeletionPlanChanged(
            "Os itens foram alterados. "
            "Realize um novo planejamento."
        )

    if external:

        from homehub_web.filecore.services.transfer_scope import (
            get_transfer_root_path
        )

        base = get_transfer_root_path(
            volume_record
        )

    else:

        base = files.FILE_ROOTS["files"]["path"]

    def current_pending():

        return (
            files.pending_file_keys(root_id)
            if external
            else files.pending_file_keys()
        )

    report = {
        "success": False,
        "operation": "delete",
        "deleted_files": 0,
        "deleted_directories": 0,
        "deleted_bytes": 0,
        "total_files": plan["files"],
        "total_directories": plan["directories"],
        "total_bytes": plan["size_bytes"],
        "completed_items": 0,
        "total_items": plan["selected_items"],
        "current_path": "",
        "completed_paths": []
    }

    if external:

        report["source_root"] = root_id

    def emit():

        if on_progress is not None:

            on_progress({
                **report,
                "completed_paths": list(
                    report["completed_paths"]
                )
            })

    # Valida toda a selecao antes da primeira exclusao.

    snapshot = get_torrent_protection()

    pending = current_pending()

    for manifest in manifests:

        source = manifest[0]["path"]

        check_pending_tree(
            source,
            pending
        )

        check_torrent_conflicts(
            base / source,
            snapshot
        )

        verify_delete_manifest(
            manifest, **manifest_options
        )

    for parent, expected in parents.items():

        with operation_directory(
            root_id,
            parent,
            record=volume_record
        ) as directory:

            guard_operation(
                volume_record,
                directory
            )

            if identity(os.fstat(directory)) != expected:

                raise SourceChanged(
                    "Diretorio alterado antes da exclusao"
                )

    emit()

    try:

        for manifest in manifests:

            source = manifest[0]["path"]

            # Atualiza a protecao antes de cada item
            # principal da selecao.

            snapshot = get_torrent_protection()

            pending = current_pending()

            check_pending_tree(
                source,
                pending
            )

            check_torrent_conflicts(
                base / source,
                snapshot
            )

            verify_delete_manifest(
                manifest, **manifest_options
            )

            # Ordem inversa: os arquivos e subpastas
            # sao removidos antes da pasta superior.

            for record in reversed(manifest):

                report["current_path"] = record["path"]

                metadata = record["metadata"]

                def count_removed():

                    if stat.S_ISDIR(metadata.st_mode):

                        report["deleted_directories"] += 1

                    else:

                        report["deleted_files"] += 1

                        report["deleted_bytes"] += (
                            metadata.st_size
                        )

                if external:

                    remove_external_record(
                        record,
                        parents,
                        volume_record=volume_record,
                        on_removed=count_removed
                    )

                else:

                    remove_record(
                        record,
                        parents
                    )

                    count_removed()

                emit()

            report["completed_items"] += 1

            report["completed_paths"].append(
                source
            )

            emit()

        if external:

            guard_operation(volume_record)

    except Exception as error:

        if (
            report["deleted_files"] > 0
            or report["deleted_directories"] > 0
        ):

            raise DeletionIncomplete(
                report
            ) from error

        raise

    report["success"] = True

    report["current_path"] = ""

    emit()

    return report


def remove_external_record(
    entry_record,
    parents,
    *,
    volume_record,
    on_removed
):

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_scope
    )

    root_id, _ = get_transfer_scope(
        volume_record
    )

    if root_id == "files":

        raise PermissionError(
            "Escopo externo obrigatorio"
        )

    path = entry_record["path"]

    if not files.validate_relative_path(path):

        raise ValueError(
            "A raiz nao pode ser excluida"
        )

    expected = entry_record["metadata"]

    parent, name = split_path(path)

    if not hasattr(os, "O_PATH"):

        raise PermissionError(
            "Inspecao segura indisponivel"
        )

    def verify(metadata):

        if stat.S_ISDIR(expected.st_mode):

            if (
                not stat.S_ISDIR(metadata.st_mode)
                or identity(metadata) != identity(expected)
            ):

                raise SourceChanged(
                    "Diretorio alterado"
                )

        else:

            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_nlink != 1
                or metadata_signature(metadata)
                != metadata_signature(expected)
            ):

                raise SourceChanged(
                    "Arquivo alterado"
                )

    with operation_directory(
        root_id,
        parent,
        record=volume_record
    ) as directory:

        guard_operation(
            volume_record,
            directory
        )

        if identity(os.fstat(directory)) != parents[parent]:

            raise SourceChanged(
                "Diretorio de origem alterado"
            )

        current = os.stat(
            name,
            dir_fd=directory,
            follow_symlinks=False
        )

        verify(current)

        descriptor = os.open(
            name,
            os.O_PATH | os.O_NOFOLLOW,
            dir_fd=directory
        )

        try:

            guard_operation(
                volume_record,
                directory,
                descriptor
            )

            verify(os.fstat(descriptor))

            current = os.stat(
                name,
                dir_fd=directory,
                follow_symlinks=False
            )

            verify(current)

            if stat.S_ISDIR(expected.st_mode):

                os.rmdir(
                    name,
                    dir_fd=directory
                )

            else:

                os.unlink(
                    name,
                    dir_fd=directory
                )

            # Registrar a remocao imediatamente.
            # Uma falha posterior nao pode esconder
            # uma exclusao ja realizada.

            on_removed()

            os.fsync(directory)

            guard_operation(
                volume_record,
                directory,
                descriptor
            )

        finally:

            os.close(descriptor)
