import fcntl

from contextlib import contextmanager
from pathlib import Path

from homehub_web.filecore.config import FILE_ROOTS, TEST_FILES_ONLY


class MediaFolderProtected(PermissionError):
    pass


class MediaProtectionUnavailable(RuntimeError):
    pass


def path_keys(path):

    path = Path(path)

    if not path.is_absolute():
        raise ValueError("Caminho absoluto obrigatorio")

    return {
        tuple(
            part.casefold()
            for part in path.parts
        ),
        tuple(
            part.casefold()
            for part in path.resolve().parts
        )
    }


@contextmanager
def media_configuration_guard():
    # No DLNA configuration or daemon exists in this isolated POC.
    # Do not consult Alpha configuration. Native Torrents roots remain reserved.
    from homehub_web.filecore.services.torrent_protection import get_torrent_protection
    if TEST_FILES_ONLY is not True:
        raise MediaProtectionUnavailable("Integracao DLNA obrigatoria")
    try:
        from homehub_web.media_shares_beta import protected_paths
        paths = tuple(item.path for item in get_torrent_protection()) + protected_paths()
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as error:
        raise MediaProtectionUnavailable("Protecao de midia indisponivel") from error
    yield paths


def find_media_conflicts(path, shared_paths):

    candidates = path_keys(path)

    conflicts = []

    for shared_path in shared_paths:

        protected = path_keys(shared_path)

        if any(
            target == folder[:len(target)]
            for target in candidates
            for folder in protected
        ):
            conflicts.append(shared_path)

    return conflicts


def require_media_path_unprotected(
    path,
    shared_paths
):

    if find_media_conflicts(
        path,
        shared_paths
    ):

        raise MediaFolderProtected(
            "A pasta esta compartilhada pelo DLNA "
            "ou contem um compartilhamento. "
            "Remova o compartilhamento antes de "
            "mover, renomear ou excluir."
        )



@contextmanager
def guard_nas_media_sources(
    source_paths,
    *,
    _quarantine=False,
    _base=None
):

    from homehub_web.filecore.services import files

    from homehub_web.filecore.services.file_operations import MAX_SELECTION

    if (
        not isinstance(source_paths, list)
        or not 1 <= len(source_paths) <= MAX_SELECTION
    ):
        raise ValueError("Selecao de arquivos invalida")

    base = (
        files.FILE_ROOTS["files"]["path"]
        if _base is None
        else _base
    )

    absolute_paths = []

    for path in source_paths:

        if _quarantine is True:

            import re

            if (
                not isinstance(path, str)
                or not re.fullmatch(
                    r"\.ahs-recovery-[a-f0-9]{32}-[a-f0-9]{32}",
                    path
                )
            ):

                raise ValueError(
                    "Caminho de quarentena invalido"
                )

            parts = [path]

        else:

            parts = files.validate_relative_path(path)

        if not parts:
            raise ValueError(
                "A raiz nao pode ser selecionada"
            )

        absolute_paths.append(
            base.joinpath(*parts)
        )

    with media_configuration_guard() as shared_paths:

        for path in absolute_paths:

            require_media_path_unprotected(
                path,
                shared_paths
            )

        yield shared_paths



def guard_quarantine_media_sources(paths):

    return guard_nas_media_sources(
        paths,
        _quarantine=True
    )



def guard_transfer_media_sources(
    record,
    paths,
    *,
    quarantine=False
):

    from homehub_web.filecore.services.transfer_scope import (
        get_transfer_root_path
    )

    base = get_transfer_root_path(record)

    return guard_nas_media_sources(
        paths,
        _quarantine=quarantine,
        _base=base
    )
