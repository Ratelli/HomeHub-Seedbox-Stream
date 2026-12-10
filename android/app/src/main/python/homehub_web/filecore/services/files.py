import os
import stat
import errno
import sqlite3

from contextlib import contextmanager

from homehub_web.filecore.config import FILE_ROOTS, DOWNLOADS_ROOT

from homehub_web.filecore.services.transfer_registry import (
    registry_lock,
    pending_uploads
)


PAGE_SIZE = 200
MAX_DIRECTORY_ENTRIES = 10000


class DirectoryTooLarge(RuntimeError):
    pass


def validate_relative_path(path):

    if not isinstance(path, str):

        raise ValueError("Caminho invalido")

    if path == "":

        return []

    try:

        encoded = path.encode("utf-8")

    except UnicodeError as error:

        raise ValueError("Caminho invalido") from error

    if (
        len(encoded) > 4096
        or path.startswith("/")
        or "\\" in path
        or any(
            ord(char) < 32 or ord(char) == 127
            for char in path
        )
    ):

        raise ValueError("Caminho invalido")

    parts = path.split("/")

    if len(parts) > 64:
        raise ValueError("Caminho muito profundo")

    for part in parts:

        if (
            not part
            or part.startswith(".")
            or len(part.encode("utf-8")) > 255
        ):

            raise ValueError("Caminho nao permitido")

    return parts


@contextmanager
def open_directory(root_id, relative_path=""):

    if (
        not isinstance(root_id, str)
        or (root_id not in FILE_ROOTS and root_id != "downloads")
    ):

        raise ValueError("Diretorio nao autorizado")

    parts = validate_relative_path(relative_path)

    flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
    )

    from homehub_web.filecore.services.storage import internal_base
    from homehub_web.storage_access import open_directory as native_open
    base = internal_base(writable=(root_id == "files"))
    before = base.stat()
    if root_id == "downloads":
        if base / "Download" != DOWNLOADS_ROOT:
            raise PermissionError("Pasta Downloads nao autorizada")
        components = ["Download", *parts]
    else:
        components = ["HomeHub-Beta", FILE_ROOTS[root_id]["path"].name, *parts]
    with native_open(base, components) as descriptor:
        if not os.path.samestat(before, internal_base().stat()):
            raise PermissionError("Armazenamento interno alterado")
        yield descriptor



def get_file_roots():

    roots = []

    for root_id, config in {**FILE_ROOTS, "downloads": {"name": "Downloads do Android", "path": DOWNLOADS_ROOT}}.items():

        try:

            with open_directory(root_id):

                available = True

        except OSError:

            available = False

        roots.append({
            "id": root_id,
            "name": config["name"],
            "available": available
        })

    return {
        "available": True,
        "roots": roots
    }


def _list_directory(
    root_id,
    relative_path="",
    page=1,
    *,
    hidden_names=(),
    directory_opener=None
):

    if type(page) is not int or page < 1:

        raise ValueError("Pagina invalida")

    parts = validate_relative_path(relative_path)

    entries = []
    flattened = False

    opener = directory_opener or open_directory

    with opener(
        root_id,
        relative_path
    ) as descriptor:

        with os.scandir(descriptor) as directory:

            for count, entry in enumerate(
                directory,
                start=1
            ):

                if count > MAX_DIRECTORY_ENTRIES:

                    raise DirectoryTooLarge(
                        "Diretorio excede o limite de listagem"
                    )

                try:

                    validate_relative_path(entry.name)

                    entry_key = "/".join(
                        parts + [entry.name]
                    ).casefold()

                    if entry_key in hidden_names:

                        continue

                    metadata = entry.stat(
                        follow_symlinks=False
                    )

                except (ValueError, FileNotFoundError):

                    continue

                if stat.S_ISDIR(metadata.st_mode):

                    entry_type = "directory"

                elif stat.S_ISREG(metadata.st_mode):

                    entry_type = "file"

                else:

                    continue

                entry_path = "/".join(
                    parts + [entry.name]
                )

                entries.append({
                    "name": entry.name,
                    "path": entry_path,
                    "type": entry_type,
                    "size_bytes": (
                        metadata.st_size
                        if entry_type == "file"
                        else None
                    ),
                    "modified_at": int(metadata.st_mtime)
                })

    if root_id == "torrents" or root_id.startswith("torrents-external-"):
        from homehub_web.filecore.services.torrent_presentation import flatten_entries, managed_container
        if not parts:
            entries = flatten_entries(root_id, entries, opener, hidden_names=hidden_names)
        else:
            flattened = managed_container(root_id, parts[0], opener)

    entries.sort(
        key=lambda entry: (
            entry["type"] != "directory",
            entry["name"].casefold(),
            entry["name"]
        )
    )

    total = len(entries)

    total_pages = max(
        1,
        (total + PAGE_SIZE - 1) // PAGE_SIZE
    )

    if page > total_pages:

        raise ValueError("Pagina inexistente")

    start = (page - 1) * PAGE_SIZE

    return {
        "available": True,
        "root": root_id,
        "path": relative_path,
        "display_parts": parts[1:] if flattened else parts,
        "hidden_container": parts[0] if flattened else None,
        "parent": (
            "" if flattened and len(parts) <= 2 else "/".join(parts[:-1])
            if parts
            else None
        ),
        "total_items": total,
        "page": page,
        "page_size": PAGE_SIZE,
        "total_pages": total_pages,
        "entries": entries[start:start + PAGE_SIZE]
    }


def _open_download(
    root_id,
    relative_path,
    *,
    directory_opener=None,
    file_guard=None
):

    parts = validate_relative_path(relative_path)

    if not parts:

        raise ValueError("Selecione um arquivo")

    parent = "/".join(parts[:-1])

    filename = parts[-1]

    opener = directory_opener or open_directory

    with opener(root_id, parent) as directory:

        descriptor = os.open(
            filename,
            os.O_RDONLY
            | os.O_NOFOLLOW
            | os.O_NONBLOCK,
            dir_fd=directory
        )

        try:

            if file_guard is not None:

                file_guard(
                    root_id,
                    directory,
                    descriptor
                )

            metadata = os.fstat(descriptor)

            if not stat.S_ISREG(metadata.st_mode):

                raise ValueError(
                    "Somente arquivos regulares podem ser baixados"
                )

            if metadata.st_nlink > 1:

                raise PermissionError(
                    "Links fisicos nao permitidos"
                )

            stream = os.fdopen(
                descriptor,
                "rb"
            )

        except BaseException:

            os.close(descriptor)

            raise

    return stream, filename, metadata.st_size



class PendingUpload(PermissionError):
    pass


def pending_file_keys(root_id="files"):

    try:

        return {
            item["filename_key"]
            for item in pending_uploads()
            if item.get("root_id", "files") == root_id
        }

    except (sqlite3.Error, OSError) as error:

        raise OSError(
            errno.EIO,
            "Registro de transferencias indisponivel"
        ) from error


def ensure_not_pending(relative_path, pending):

    parts = validate_relative_path(relative_path)

    for index in range(1, len(parts) + 1):

        key = "/".join(
            parts[:index]
        ).casefold()

        if key in pending:

            raise PendingUpload(
                "Arquivo possui uma transferencia pendente"
            )


def list_directory(
    root_id,
    relative_path="",
    page=1
):

    if root_id != "files":

        return _list_directory(
            root_id,
            relative_path,
            page
        )

    with registry_lock:

        pending = pending_file_keys()

        ensure_not_pending(
            relative_path,
            pending
        )

        return _list_directory(
            root_id,
            relative_path,
            page,
            hidden_names=pending
        )


def open_download(root_id, relative_path):

    if root_id != "files":

        return _open_download(
            root_id,
            relative_path
        )

    with registry_lock:

        pending = pending_file_keys()

        ensure_not_pending(
            relative_path,
            pending
        )

        return _open_download(
            root_id,
            relative_path
        )


def create_directory(
    root_id,
    relative_path,
    name
):

    if root_id != "files":

        raise PermissionError(
            "Criacao de pastas permitida somente em Arquivos gerais"
        )

    return _create_directory(
        root_id,
        relative_path,
        name
    )


def _create_directory(
    root_id,
    relative_path,
    name,
    *,
    directory_opener=None,
    directory_guard=None
):

    from homehub_web.filecore.services.file_operations import validate_new_name
    from homehub_web.filecore.services.uploads import check_external_filename
    validate_new_name(name)
    parent_parts = validate_relative_path(
        relative_path
    )

    name_parts = validate_relative_path(name)

    if (
        len(name_parts) != 1
        or len(name.encode("utf-8")) > 255
        or not name.strip()
        or name != name.strip()
    ):

        raise ValueError(
            "Nome de pasta invalido"
        )

    if any(
        char in name
        for char in '<>:"|?*'
    ) or name.endswith("."):

        raise ValueError(
            "Nome incompativel com o Windows"
        )

    new_path = "/".join(
        parent_parts + [name]
    )

    validate_relative_path(new_path)

    with registry_lock:

        pending = (
            pending_file_keys()
            if root_id == "files"
            else pending_file_keys(root_id)
        )

        ensure_not_pending(
            new_path,
            pending
        )

        if root_id != "files":

            prefix = new_path.casefold() + "/"

            if any(
                key.startswith(prefix)
                for key in pending
            ):

                raise PendingUpload(
                    "O caminho contem transferencias pendentes"
                )

        opener = directory_opener or open_directory

        with opener(
            root_id,
            relative_path
        ) as directory:

            if directory_guard is not None:

                directory_guard(
                    root_id,
                    directory
                )

            check_external_filename(directory, name)
            os.mkdir(
                name,
                mode=0o700,
                dir_fd=directory
            )

            if directory_guard is not None:

                directory_guard(
                    root_id,
                    directory
                )

    return {
        "success": True,
        "root": root_id,
        "name": name,
        "path": new_path,
        "type": "directory"
    }


def create_external_directory(
    root_id,
    relative_path,
    name
):

    from functools import partial

    from homehub_web.filecore.services import external_root_access as access

    kind, _ = access.parse_external_root(root_id)

    if kind != "files":

        raise PermissionError(
            "Criacao de pastas permitida somente em Arquivos gerais"
        )

    return _create_directory(
        root_id,
        relative_path,
        name,
        directory_opener=partial(
            access.open_external_directory,
            writable=True
        ),
        directory_guard=access.verify_external_directory
    )


from homehub_web.filecore.services.torrent_protection import (
    get_torrent_protection,
    find_conflicts,
    ProtectionUnavailable
)


def get_directory_with_protection(
    root_id,
    relative_path="",
    page=1
):

    data = list_directory(
        root_id,
        relative_path,
        page
    )

    root = DOWNLOADS_ROOT if root_id == "downloads" else FILE_ROOTS[root_id]["path"]

    return _apply_media_state(_apply_torrent_protection(data, root), root_id)


def _apply_torrent_protection(data, root):

    try:

        snapshot = get_torrent_protection()

        for entry in data["entries"]:

            path = root / entry["path"]

            conflicts = find_conflicts(
                path,
                snapshot
            )

            entry["torrent_protection"] = (
                "protected"
                if conflicts
                else "unlinked"
            )

            entry["torrent_ids"] = sorted({
                item.torrent_id
                for item in conflicts
                if item.torrent_id > 0
            })

        data["torrent_protection_available"] = True

    except (
        ProtectionUnavailable,
        OSError,
        ValueError
    ):

        data["torrent_protection_available"] = False

        for entry in data["entries"]:

            entry["torrent_protection"] = "unknown"

            entry["torrent_ids"] = []

    return data



def get_external_directory_with_protection(
    root_id,
    relative_path="",
    page=1
):

    from homehub_web.filecore.services import external_root_access as access

    root = access.external_root_path(root_id)

    with registry_lock:

        pending = pending_file_keys(root_id)

        ensure_not_pending(
            relative_path,
            pending
        )

        data = _list_directory(
            root_id,
            relative_path,
            page,
            hidden_names=pending,
            directory_opener=access.open_external_directory
        )

    return _apply_media_state(_apply_torrent_protection(data, root), root_id)


def open_external_download(
    root_id,
    relative_path
):

    from homehub_web.filecore.services import external_root_access as access

    access.parse_external_root(root_id)

    with registry_lock:

        pending = pending_file_keys(root_id)

        ensure_not_pending(
            relative_path,
            pending
        )

        return _open_download(
            root_id,
            relative_path,
            directory_opener=access.open_external_directory,
            file_guard=access.verify_external_file
        )


def _apply_media_state(data, root_id):
    if root_id != "files" and not root_id.startswith("files-external-"):
        return data
    from homehub_web import media_shares_beta as shares
    try:
        records = [r for r in shares.load() if r['root'] == root_id]
        for entry in data['entries']:
            if entry['type'] != 'directory':
                continue
            path = entry['path'].casefold()
            direct = next((r for r in records if r['relative'] == entry['path']), None)
            if direct:
                entry['media_share'] = 'direct'
            elif any(path.startswith(r['relative'].casefold() + '/') for r in records):
                entry['media_share'] = 'inherited'
            elif any(r['relative'].casefold().startswith(path + '/') or r['relative'].casefold() == path for r in records):
                entry['media_share'] = 'contains'
            else:
                entry['media_share'] = 'none'
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        # Missing or invalid state must never enable a mutation.
        pass
    return data
