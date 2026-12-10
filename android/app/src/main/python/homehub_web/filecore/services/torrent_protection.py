import os

from pathlib import Path
from dataclasses import dataclass

from homehub_web.filecore.services.storage import get_storage_volumes
from homehub_web.filecore.config import FILE_ROOTS


class ProtectionUnavailable(RuntimeError):
    pass


class TorrentProtected(PermissionError):
    pass


@dataclass(frozen=True)
class ProtectedPath:

    torrent_id: int
    path: str
    kind: str
    keys: tuple


def path_keys(path):

    path = Path(path)

    if not path.is_absolute():

        raise ValueError(
            "Caminho absoluto obrigatorio"
        )

    original = os.path.normpath(path)

    resolved = os.path.realpath(
        original,
        strict=os.path.ALLOW_MISSING
    )

    return tuple({
        tuple(
            part.casefold()
            for part in Path(value).parts
        )
        for value in (original, resolved)
    })


def validate_torrent_filename(name):

    if (
        not isinstance(name, str)
        or not name
        or "\\" in name
        or "\0" in name
    ):

        raise ValueError(
            "Nome de arquivo do torrent invalido"
        )

    parts = name.split("/")

    if any(
        part in ("", ".", "..")
        for part in parts
    ):

        raise ValueError(
            "Caminho do torrent invalido"
        )

    return parts


def protected_path(torrent_id, path, kind):

    return ProtectedPath(
        torrent_id=torrent_id,
        path=str(path),
        kind=kind,
        keys=path_keys(path)
    )


def get_torrent_protection():
    # POC-014 has no Transmission integration. Protect every Torrents root
    # instead of treating a missing RPC as an empty torrent inventory.
    from homehub_web.filecore.services.external_root_access import external_root_path
    from homehub_web.filecore.config import TEST_FILES_ONLY
    if TEST_FILES_ONLY is not True:
        raise ProtectionUnavailable("Integracao de protecao RPC obrigatoria")
    storage = get_storage_volumes()
    if storage.get("discovery_available") is not True:
        raise ProtectionUnavailable("Descoberta de volumes indisponivel")
    reserved = [FILE_ROOTS["torrents"]["path"]]
    for volume in storage["volumes"]:
        if volume["type"] == "external":
            reserved.append(external_root_path("torrents-" + volume["id"]))
    return tuple(protected_path(0, p, "reserved_root") for p in reserved)


def is_prefix(first, second):

    return (
        len(first) <= len(second)
        and first == second[:len(first)]
    )


def find_conflicts(path, snapshot):

    candidates = path_keys(path)

    conflicts = []

    for item in snapshot:

        matches = any(
            is_prefix(candidate, protected)
            or is_prefix(protected, candidate)
            for candidate in candidates
            for protected in item.keys
        )

        if matches:

            conflicts.append(item)

    return conflicts


def require_unprotected(path):

    snapshot = get_torrent_protection()

    conflicts = find_conflicts(
        path,
        snapshot
    )

    if conflicts:

        torrent_ids = sorted({
            item.torrent_id
            for item in conflicts
        })

        raise TorrentProtected(
            "Caminho protegido pelo Transmission. "
            "Torrents: "
            + ", ".join(map(str, torrent_ids))
        )
