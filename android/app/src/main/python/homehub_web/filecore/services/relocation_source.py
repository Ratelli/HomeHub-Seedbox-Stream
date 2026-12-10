import os
import stat

from homehub_web.filecore.services import files

from homehub_web.filecore.services.file_operations import (
    operation_directory,
    guard_operation,
    paths_overlap
)

from homehub_web.filecore.services.transfer_scope import (
    get_transfer_scope,
    get_transfer_root_path
)

from homehub_web.filecore.services.copy_execution import (
    identity,
    split_path,
    verify_copy_metadata,
    verify_tree_contents,
    tree_children,
    destination_parent,
    SourceChanged
)


def validate_scope(root_id, record):

    if record is None:

        if root_id != "files":

            raise PermissionError(
                "Escopo de movimentacao invalido"
            )

        return files.FILE_ROOTS["files"]["path"]

    scoped_root, _ = get_transfer_scope(record)

    if scoped_root != root_id or root_id == "files":

        raise PermissionError(
            "Identidade do armazenamento invalida"
        )

    return get_transfer_root_path(record)


def source_entries(source, manifest):

    if not files.validate_relative_path(source):

        raise ValueError(
            "A raiz nao pode ser movimentada"
        )

    if not manifest or manifest[0]["path"] != source:

        raise ValueError("Manifesto de origem invalido")

    records = [
        (entry["path"], entry["metadata"])
        for entry in manifest
    ]

    paths = set()

    for path, metadata in records:

        files.validate_relative_path(path)

        if path != source and not path.startswith(
            source + "/"
        ):

            raise ValueError(
                "Item fora da origem autorizada"
            )

        if path in paths:

            raise ValueError(
                "Item duplicado no manifesto"
            )

        paths.add(path)

        if (
            metadata.st_ino <= 0
            or not (
                stat.S_ISREG(metadata.st_mode)
                or stat.S_ISDIR(metadata.st_mode)
            )
        ):

            raise PermissionError(
                "Identidade de origem invalida"
            )

    return records


def capture_relocation_parents(
    source_root,
    source,
    manifest,
    *,
    source_record=None
):

    validate_scope(
        source_root,
        source_record
    )

    records = source_entries(
        source,
        manifest
    )

    verify_tree_contents(
        source_root,
        records,
        tree_children(
            path for path, _ in records
        ),
        volume_record=source_record
    )

    parents = {
        path: identity(metadata)
        for path, metadata in records
        if stat.S_ISDIR(metadata.st_mode)
    }

    outer_parent, _ = split_path(source)

    with operation_directory(
        source_root,
        outer_parent,
        record=source_record
    ) as directory:

        guard_operation(
            source_record,
            directory
        )

        parents[outer_parent] = identity(
            os.fstat(directory)
        )

    guard_operation(source_record)

    return parents


def verify_parent(
    directory,
    parent,
    parents
):

    expected = parents.get(parent)

    if (
        expected is None
        or identity(os.fstat(directory)) != expected
    ):

        raise SourceChanged(
            "Diretorio de origem alterado"
        )


def verify_removal_entry(
    current,
    expected,
    record
):

    if stat.S_ISDIR(expected.st_mode):

        # A exclusao dos filhos altera os
        # metadados da pasta. A identidade
        # deve permanecer a mesma.

        if identity(current) != identity(expected):

            raise SourceChanged(
                "Pasta de origem alterada"
            )

    else:

        if (
            not stat.S_ISREG(current.st_mode)
            or current.st_nlink != 1
        ):

            raise SourceChanged(
                "Arquivo de origem invalido"
            )

        verify_copy_metadata(
            current,
            expected,
            record
        )


def remove_multivolume_source(
    source_root,
    source,
    destination_root,
    target,
    manifest,
    verified,
    source_parents,
    destination_owned,
    *,
    source_record=None,
    destination_record=None
):

    # Funcao interna: o chamador deve manter
    # os bloqueios de transferencia, registro
    # e configuracao de midia.

    if (
        source_record is None
        and destination_record is None
    ):

        raise ValueError(
            "Operacao multivolume obrigatoria"
        )

    source_base = validate_scope(
        source_root,
        source_record
    )

    destination_base = validate_scope(
        destination_root,
        destination_record
    )

    if not files.validate_relative_path(target):

        raise ValueError("Destino invalido")

    if paths_overlap(
        source_base / source,
        destination_base / target
    ):

        raise ValueError(
            "Origem e destino sobrepostos"
        )

    if not hasattr(os, "O_PATH"):

        raise PermissionError(
            "Inspecao segura indisponivel"
        )

    records = source_entries(
        source,
        manifest
    )

    targets = dict(verified)

    expected_targets = {
        target + path[len(source):]
        for path, _ in records
    }

    if (
        len(targets) != len(verified)
        or set(targets) != expected_targets
    ):

        raise SourceChanged(
            "Destino verificado incompleto"
        )

    for path, metadata in records:

        destination = target + path[len(source):]

        expected = targets[destination]

        if stat.S_IFMT(
            metadata.st_mode
        ) != stat.S_IFMT(
            expected.st_mode
        ):

            raise SourceChanged(
                "Tipo de destino divergente"
            )

        if (
            stat.S_ISREG(metadata.st_mode)
            and metadata.st_size != expected.st_size
        ):

            raise SourceChanged(
                "Tamanho de destino divergente"
            )

    # Validar as duas arvores integralmente
    # antes de remover qualquer item.

    verify_tree_contents(
        source_root,
        records,
        tree_children(
            path for path, _ in records
        ),
        volume_record=source_record
    )

    verify_tree_contents(
        destination_root,
        verified,
        tree_children(
            path for path, _ in verified
        ),
        volume_record=destination_record
    )

    for parent in {
        split_path(path)[0]
        for path, _ in records
    }:

        with operation_directory(
            source_root,
            parent,
            record=source_record
        ) as directory:

            guard_operation(
                source_record,
                directory
            )

            verify_parent(
                directory,
                parent,
                source_parents
            )

    # Remover arquivos e subpastas antes
    # dos respectivos diretorios superiores.

    for path, expected in reversed(records):

        destination = target + path[len(source):]

        target_expected = targets[destination]

        parent, name = split_path(path)

        with destination_parent(
            destination,
            destination_owned,
            destination_root=destination_root,
            volume_record=destination_record
        ) as (target_dir, target_name):

            target_fd = os.open(
                target_name,
                os.O_PATH | os.O_NOFOLLOW,
                dir_fd=target_dir
            )

            try:

                def verify_target():

                    guard_operation(
                        destination_record,
                        target_dir,
                        target_fd
                    )

                    current = os.fstat(target_fd)

                    named = os.stat(
                        target_name,
                        dir_fd=target_dir,
                        follow_symlinks=False
                    )

                    verify_copy_metadata(
                        current,
                        target_expected,
                        destination_record
                    )

                    verify_copy_metadata(
                        named,
                        target_expected,
                        destination_record
                    )

                    if (
                        stat.S_ISREG(current.st_mode)
                        and current.st_nlink != 1
                    ):

                        raise SourceChanged(
                            "Link fisico no destino"
                        )

                verify_target()

                with operation_directory(
                    source_root,
                    parent,
                    record=source_record
                ) as source_dir:

                    guard_operation(
                        source_record,
                        source_dir
                    )

                    verify_parent(
                        source_dir,
                        parent,
                        source_parents
                    )

                    source_fd = os.open(
                        name,
                        os.O_PATH | os.O_NOFOLLOW,
                        dir_fd=source_dir
                    )

                    try:

                        guard_operation(
                            source_record,
                            source_dir,
                            source_fd
                        )

                        verify_removal_entry(
                            os.fstat(source_fd),
                            expected,
                            source_record
                        )

                        verify_removal_entry(
                            os.stat(
                                name,
                                dir_fd=source_dir,
                                follow_symlinks=False
                            ),
                            expected,
                            source_record
                        )

                        # Ultima verificacao antes
                        # de remover a origem.

                        verify_target()

                        guard_operation(
                            source_record,
                            source_dir,
                            source_fd
                        )

                        verify_removal_entry(
                            os.stat(
                                name,
                                dir_fd=source_dir,
                                follow_symlinks=False
                            ),
                            expected,
                            source_record
                        )

                        if stat.S_ISDIR(
                            expected.st_mode
                        ):

                            os.rmdir(
                                name,
                                dir_fd=source_dir
                            )

                        else:

                            os.unlink(
                                name,
                                dir_fd=source_dir
                            )

                        os.fsync(source_dir)

                        guard_operation(
                            source_record,
                            source_dir,
                            source_fd
                        )

                        verify_target()

                    finally:

                        os.close(source_fd)

            finally:

                os.close(target_fd)

    guard_operation(source_record)

    guard_operation(destination_record)

    verify_tree_contents(
        destination_root,
        verified,
        tree_children(
            path for path, _ in verified
        ),
        volume_record=destination_record
    )
