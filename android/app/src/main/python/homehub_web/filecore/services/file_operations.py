import os
import stat

from homehub_web.filecore.services import files

from homehub_web.filecore.services.uploads import (
    validate_upload_size
)

from homehub_web.filecore.services.torrent_protection import (
    get_torrent_protection,
    find_conflicts,
    path_keys,
    is_prefix,
    TorrentProtected
)


MAX_SELECTION = 200

MAX_COPY_ENTRIES = 10000

MAX_COPY_DEPTH = 64


def paths_overlap(first, second):

    return any(
        is_prefix(a, b) or is_prefix(b, a)
        for a in path_keys(first)
        for b in path_keys(second)
    )


def check_torrent_conflicts(path, snapshot):

    conflicts = find_conflicts(
        path,
        snapshot
    )

    if conflicts:

        if any(item.kind == "reserved_root" for item in conflicts):
            raise TorrentProtected("Raiz Torrents reservada ate a integracao RPC")
        ids = sorted({
            item.torrent_id
            for item in conflicts
        })

        raise TorrentProtected(
            "Caminho vinculado ao Transmission. IDs: "
            + ", ".join(map(str, ids))
        )


def check_pending_tree(relative_path, pending):

    files.ensure_not_pending(
        relative_path,
        pending
    )

    key = relative_path.casefold()

    prefix = key + "/" if key else ""

    if any(
        item.startswith(prefix)
        for item in pending
    ):

        raise files.PendingUpload(
            "O caminho contem transferencias pendentes"
        )


def get_operation_record(
    root_id,
    *,
    allow_external=False
):

    if root_id == "files":

        return None

    if not allow_external:

        raise PermissionError(
            "Operacao externa ainda nao habilitada"
        )

    from homehub_web.filecore.services.external_root_access import (
        parse_external_root
    )

    from homehub_web.filecore.services.volume_registry import (
        get_registered_identity
    )

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_scope
    )

    kind, volume_id = parse_external_root(root_id)

    if kind != "files":

        raise PermissionError(
            "Operacao permitida somente em Arquivos gerais"
        )

    record = {
        "root_id": root_id,
        "volume_identity": get_registered_identity(
            volume_id
        )
    }

    get_transfer_scope(record)

    return record


def operation_directory(
    root_id,
    relative_path="",
    *,
    record=None
):

    if record is None:

        return files.open_directory(
            root_id,
            relative_path
        )

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_scope,
        open_transfer_directory
    )

    scoped_root, _ = get_transfer_scope(record)

    if (
        scoped_root != root_id
        or scoped_root == "files"
    ):

        raise PermissionError(
            "Escopo do armazenamento invalido"
        )

    return open_transfer_directory(
        record,
        relative_path,
        writable=True
    )


def guard_operation(record, *descriptors):

    if record is not None:

        from homehub_web.filecore.services.transfer_scope import (
            verify_transfer_descriptors
        )

        verify_transfer_descriptors(
            record,
            *descriptors
        )


def metadata_signature(metadata):

    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns
    )


def inspect_external_entry(
    root_id,
    parent,
    name,
    record
):

    if not hasattr(os, "O_PATH"):

        raise PermissionError(
            "Inspecao segura indisponivel neste sistema"
        )

    with operation_directory(
        root_id,
        parent,
        record=record
    ) as directory:

        guard_operation(record, directory)

        metadata = os.stat(
            name,
            dir_fd=directory,
            follow_symlinks=False
        )

        if metadata.st_ino <= 0:

            raise PermissionError(
                "Identidade do arquivo invalida"
            )

        if not (
            stat.S_ISDIR(metadata.st_mode)
            or stat.S_ISREG(metadata.st_mode)
        ):

            raise PermissionError(
                "Link ou arquivo especial nao permitido"
            )

        if (
            stat.S_ISREG(metadata.st_mode)
            and metadata.st_nlink != 1
        ):

            raise PermissionError(
                "Link fisico nao permitido"
            )

        descriptor = os.open(
            name,
            os.O_PATH | os.O_NOFOLLOW,
            dir_fd=directory
        )

        try:

            guard_operation(
                record,
                directory,
                descriptor
            )

            opened = os.fstat(descriptor)

            current = os.stat(
                name,
                dir_fd=directory,
                follow_symlinks=False
            )

            expected = metadata_signature(metadata)

            if (
                metadata_signature(opened) != expected
                or metadata_signature(current) != expected
            ):

                raise RuntimeError(
                    "Item alterado durante a inspecao"
                )

            guard_operation(
                record,
                directory,
                descriptor
            )

        finally:

            os.close(descriptor)

    return metadata


def get_entry_metadata(
    root_id,
    relative_path,
    *,
    record=None
):

    parts = files.validate_relative_path(
        relative_path
    )

    if not parts:

        raise ValueError(
            "A raiz nao pode ser selecionada"
        )

    parent = "/".join(parts[:-1])

    if record is not None:

        return inspect_external_entry(
            root_id,
            parent,
            parts[-1],
            record
        )

    with files.open_directory(
        root_id,
        parent
    ) as directory:

        metadata = os.stat(
            parts[-1],
            dir_fd=directory,
            follow_symlinks=False
        )

    if stat.S_ISDIR(metadata.st_mode):

        return metadata

    if not stat.S_ISREG(metadata.st_mode):

        raise PermissionError(
            "Link simbolico ou arquivo especial nao permitido"
        )

    if metadata.st_nlink > 1:

        raise PermissionError(
            "Link fisico nao permitido"
        )

    return metadata


def inspect_tree(
    root_id,
    relative_path,
    budget,
    *,
    manifest=None,
    record=None
):

    result = {
        "files": 0,
        "directories": 0,
        "size_bytes": 0
    }

    stack = [(relative_path, 0)]

    while stack:

        path, depth = stack.pop()

        if depth > MAX_COPY_DEPTH:

            raise ValueError(
                "Limite de profundidade excedido"
            )

        count = (
            result["files"]
            + result["directories"]
        )

        if count >= budget:

            raise ValueError(
                "Limite de itens para copia excedido"
            )

        options = (
            {"record": record}
            if record is not None
            else {}
        )

        metadata = get_entry_metadata(
            root_id,
            path,
            **options
        )

        if manifest is not None:

            manifest.append({
                "path": path,
                "metadata": metadata
            })

        if stat.S_ISREG(metadata.st_mode):

            result["files"] += 1

            result["size_bytes"] += metadata.st_size

            continue

        result["directories"] += 1

        with operation_directory(
            root_id,
            path,
            record=record
        ) as directory:

            if record is not None:

                guard_operation(record, directory)

                if (
                    metadata_signature(os.fstat(directory))
                    != metadata_signature(metadata)
                ):

                    raise RuntimeError(
                        "Diretorio alterado durante a inspecao"
                    )

            with os.scandir(directory) as entries:

                for entry in entries:

                    files.validate_relative_path(
                        entry.name
                    )

                    child = path + "/" + entry.name

                    files.validate_relative_path(child)

                    stack.append(
                        (child, depth + 1)
                    )

                    if (
                        result["files"]
                        + result["directories"]
                        + len(stack)
                        > budget
                    ):

                        raise ValueError(
                            "Limite de itens para copia excedido"
                        )

            if record is not None:

                guard_operation(record, directory)

                if (
                    metadata_signature(os.fstat(directory))
                    != metadata_signature(metadata)
                ):

                    raise RuntimeError(
                        "Diretorio alterado durante a inspecao"
                    )

    return result


def prepare_copy(
    source_root,
    source_paths,
    destination_root,
    destination_path="",
    *,
    manifests=None,
    rename_to=None,
    allow_external=False,
    expected_records=None
):

    if not isinstance(source_root, str):

        raise ValueError("Origem nao autorizada")

    source_record = None
    destination_record = None

    if source_root not in files.FILE_ROOTS:

        if allow_external is not True:

            raise ValueError(
                "Origem nao autorizada"
            )

        source_record = get_operation_record(
            source_root,
            allow_external=True
        )

    if destination_root != "files":

        if allow_external is not True:

            raise PermissionError(
                "Destino permitido somente em Arquivos gerais"
            )

        destination_record = get_operation_record(
            destination_root,
            allow_external=True
        )

    if (
        source_record is not None
        and source_root == destination_root
        and source_record != destination_record
    ):

        raise PermissionError(
            "Identidade do volume alterada"
        )

    if expected_records is not None:

        if expected_records != (
            source_record,
            destination_record
        ):

            raise PermissionError(
                "Identidade dos volumes alterada"
            )

    files.validate_relative_path(destination_path)

    if (
        not isinstance(source_paths, list)
        or not 1 <= len(source_paths) <= MAX_SELECTION
    ):

        raise ValueError(
            "Selecao de arquivos invalida"
        )

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_root_path
    )

    source_base = (
        get_transfer_root_path(source_record)
        if source_record is not None
        else files.FILE_ROOTS[source_root]["path"]
    )

    destination_base = (
        get_transfer_root_path(destination_record)
        if destination_record is not None
        else files.FILE_ROOTS[destination_root]["path"]
    )

    # Retain all the existing tree/name checks even for a large-file filesystem.
    from homehub_web.filecore.services.storage import internal_file_limit
    max_file_size = (2 ** 63 - 1)
    if destination_record is None:
        internal_limit = internal_file_limit()
        if internal_limit is not None:
            max_file_size = internal_limit

    if destination_record is not None:

        from homehub_web.filecore.services.file_roots import get_root_catalog

        root = get_root_catalog().get(
            destination_root
        )

        if (
            not root
            or not root["available"]
            or not root["directory_writable"]
        ):

            raise PermissionError(
                "Armazenamento de destino indisponivel"
            )

        max_file_size = root["max_file_size_bytes"]

        if max_file_size is not None and (
            type(max_file_size) is not int
            or max_file_size <= 0
        ):

            raise ValueError(
                "Limite do sistema de arquivos invalido"
            )

    destination_directory = (
        destination_base / destination_path
    )

    if rename_to is not None:

        if len(source_paths) != 1:

            raise ValueError(
                "Renomeacao exige um unico item"
            )

        validate_new_name(rename_to)

    selection = []

    for path in source_paths:

        parts = files.validate_relative_path(path)

        if not parts:

            raise ValueError(
                "A raiz nao pode ser copiada"
            )

        name = (
            rename_to
            if rename_to is not None
            else parts[-1]
        )

        target_path = "/".join(
            part
            for part in (destination_path, name)
            if part
        )

        files.validate_relative_path(target_path)

        source = source_base / path

        target = destination_base / target_path

        for previous in selection:

            if paths_overlap(
                source,
                source_base / previous["source"]
            ):

                raise ValueError(
                    "Selecao duplicada ou sobreposta"
                )

            if (
                name.casefold()
                == previous["name"].casefold()
            ):

                raise FileExistsError(
                    "Itens selecionados possuem nomes iguais"
                )

        if paths_overlap(source, target):

            raise ValueError(
                "Origem e destino possuem caminhos sobrepostos"
            )

        if paths_overlap(
            source,
            destination_directory
        ) and any(
            is_prefix(a, b)
            for a in path_keys(source)
            for b in path_keys(destination_directory)
        ):

            raise ValueError(
                "Destino esta dentro da origem"
            )

        selection.append({
            "name": name,
            "source": path,
            "destination": target_path
        })

    snapshot = get_torrent_protection()

    plan = []

    totals = {
        "files": 0,
        "directories": 0,
        "size_bytes": 0
    }

    with files.registry_lock:

        destination_pending = (
            files.pending_file_keys(destination_root)
            if destination_record is not None
            else files.pending_file_keys()
        )

        source_pending = (
            destination_pending
            if source_root == destination_root
            else (
                files.pending_file_keys(source_root)
                if source_record is not None
                else (
                    files.pending_file_keys()
                    if source_root == "files"
                    else set()
                )
            )
        )

        files.ensure_not_pending(
            destination_path,
            destination_pending
        )

        with operation_directory(
            destination_root,
            destination_path,
            record=destination_record
        ) as directory:

            guard_operation(
                destination_record,
                directory
            )

            existing_names = set()

            with os.scandir(directory) as entries:

                for index, entry in enumerate(entries):

                    if index >= MAX_COPY_ENTRIES:

                        raise ValueError(
                            "Diretorio de destino muito grande"
                        )

                    existing_names.add(
                        entry.name.casefold()
                    )

            for item in selection:

                source = source_base / item["source"]

                target = (
                    destination_base
                    / item["destination"]
                )

                if (
                    item["name"].casefold()
                    in existing_names
                ):

                    raise FileExistsError(
                        "Ja existe um item no destino: "
                        + item["name"]
                    )

                if (
                    source_root == "files"
                    or source_record is not None
                ):

                    check_pending_tree(
                        item["source"],
                        source_pending
                    )

                check_pending_tree(
                    item["destination"],
                    destination_pending
                )

                check_torrent_conflicts(
                    source,
                    snapshot
                )

                check_torrent_conflicts(
                    target,
                    snapshot
                )

                remaining = (
                    MAX_COPY_ENTRIES
                    - totals["files"]
                    - totals["directories"]
                )

                manifest = (
                    []
                    if (
                        manifests is not None
                        or max_file_size is not None
                        or destination_record is not None
                    )
                    else None
                )

                source_options = (
                    {"record": source_record}
                    if source_record is not None
                    else {}
                )

                details = inspect_tree(
                    source_root,
                    item["source"],
                    remaining,
                    manifest=manifest,
                    **source_options
                )

                if max_file_size is not None or destination_record is not None:

                    target_keys = set()

                    for entry in manifest:

                        metadata = entry["metadata"]

                        relative_target = (
                            item["destination"]
                            + entry["path"][
                                len(item["source"]):
                            ]
                        )

                        parts = files.validate_relative_path(
                            relative_target
                        )

                        validate_new_name(parts[-1])

                        key = relative_target.casefold()

                        if key in target_keys:

                            raise FileExistsError(
                                "Nomes incompatíveis no destino"
                            )

                        target_keys.add(key)

                        if (
                            max_file_size is not None
                            and stat.S_ISREG(metadata.st_mode)
                            and metadata.st_size > max_file_size
                        ):

                            raise ValueError(
                                "Arquivo excede o limite "
                                "do sistema de arquivos: "
                                + entry["path"]
                            )

                if manifests is not None:

                    manifests.append(manifest)

                plan.append({
                    **item,
                    **details
                })

                for key in totals:

                    totals[key] += details[key]

            guard_operation(
                destination_record,
                directory
            )

            validate_upload_size(
                directory,
                totals["size_bytes"]
            )

            storage = os.fstatvfs(directory)

            free = (
                storage.f_bavail
                * storage.f_frsize
            )

            guard_operation(
                destination_record,
                directory
            )

    guard_operation(source_record)

    return {
        "success": True,
        "source_root": source_root,
        "destination_root": destination_root,
        "destination_path": destination_path,
        "selected_items": len(plan),
        "entries": plan,
        "free_bytes": free,
        **totals
    }



def validate_new_name(name):

    if not isinstance(name, str):

        raise ValueError("Nome invalido")

    parts = files.validate_relative_path(name)

    if (
        len(parts) != 1
        or not name.strip()
        or name != name.strip()
        or name.endswith(".")
        or len(name.encode("utf-8")) > 255
    ):

        raise ValueError("Nome invalido")

    if any(
        char in '<>:"|?*'
        or ord(char) < 32
        for char in name
    ):

        raise ValueError(
            "Nome incompativel com o Windows"
        )

    reserved = {
        "CON", "PRN", "AUX", "NUL",
        "CONIN$", "CONOUT$"
    }

    reserved.update(
        f"COM{number}"
        for number in range(1, 10)
    )

    reserved.update(
        f"LPT{number}"
        for number in range(1, 10)
    )

    stem = name.split(".", 1)[0].rstrip().upper()

    if stem in reserved:

        raise ValueError(
            "Nome reservado pelo Windows"
        )

    return name
