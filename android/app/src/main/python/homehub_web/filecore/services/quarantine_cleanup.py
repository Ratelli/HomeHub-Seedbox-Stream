import os
import re
import time
import stat
import hmac
import json
import hashlib
import logging

from contextlib import contextmanager

from homehub_web.filecore.services import files

from homehub_web.filecore.services.transfer_scope import (
    get_transfer_scope,
    get_transfer_root_path,
    open_transfer_directory,
    verify_transfer_descriptors
)

from homehub_web.filecore.services.uploads import UploadBusy

from homehub_web.filecore.services.transfer_registry import (
    database,
    pending_uploads
)

from homehub_web.filecore.services.transfer_resolution import recovery_slot

from homehub_web.filecore.services.quarantine import (
    get_quarantine_items,
    calculate_expiration
)

from homehub_web.filecore.services.quarantine_policy import get_retention_days

from homehub_web.filecore.services.quarantine_reconciliation import validate_item

from homehub_web.filecore.services.quarantine_manifest import (
    fingerprint,
    get_manifest,
    verify_manifest,
    ManifestConflict
)

from homehub_web.filecore.services.media_protection import (
    guard_quarantine_media_sources,
    guard_transfer_media_sources
)

from homehub_web.filecore.services.torrent_protection import (
    get_torrent_protection
)

from homehub_web.filecore.services.file_operations import (
    check_torrent_conflicts
)


logger = logging.getLogger(__name__)


class QuarantineCleanupConflict(RuntimeError):
    pass


class QuarantineCleanupIncomplete(RuntimeError):
    pass


def ensure_cleanup_schema(connection):

    connection.execute("""
        CREATE TABLE IF NOT EXISTS quarantine_deletions (
            id TEXT PRIMARY KEY,
            started_at INTEGER NOT NULL,
            automatic INTEGER NOT NULL
        )
    """)


def get_interrupted_deletions():

    with database() as connection:

        exists = connection.execute("""
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'quarantine_deletions'
        """).fetchone()

        if exists is None:
            return []

        rows = connection.execute("""
            SELECT *
            FROM quarantine_deletions
            ORDER BY started_at
        """).fetchall()

        return [dict(row) for row in rows]


def find_item(item_id, *, allow_interrupted=False):

    if (
        not isinstance(item_id, str)
        or not re.fullmatch(
            r"\.ahs-recovery-[a-f0-9]{32}-[a-f0-9]{32}",
            item_id
        )
    ):

        raise ValueError(
            "Identificador invalido"
        )

    item = next(
        (
            row for row in get_quarantine_items()
            if row["id"] == item_id
        ),
        None
    )

    if item is None:

        raise QuarantineCleanupConflict(
            "Item nao encontrado"
        )

    if item["state"] != "moved":

        raise QuarantineCleanupConflict(
            "Quarentena ainda nao confirmada"
        )

    if not allow_interrupted and any(
        record["id"] == item_id
        for record in get_interrupted_deletions()
    ):

        raise QuarantineCleanupConflict(
            "Exclusao anterior interrompida. "
            "Necessaria revisao manual"
        )

    if any(
        record["id"] == item["transfer_id"]
        for record in pending_uploads()
    ):

        raise QuarantineCleanupConflict(
            "Transferencia residual nao reconciliada"
        )

    return item


@contextmanager
def open_quarantine(item, *, allow_external=False, removing=False):

    folder, _, name = validate_item(
        item,
        allow_external=allow_external
    )

    root_id, _ = get_transfer_scope(item)

    external = root_id != "files"

    with open_transfer_directory(
        item,
        writable=external
    ) as root_fd:

        verify_transfer_descriptors(
            item,
            root_fd
        )

        descriptor = os.open(
            folder,
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW,
            dir_fd=root_fd
        )

        try:

            verify_transfer_descriptors(
                item,
                root_fd,
                descriptor
            )

            yield root_fd, descriptor, folder, name

            if removing:
                # The container descriptor is no longer a live path.
                verify_container_absent(item, root_fd, folder)
            else:
                verify_transfer_descriptors(
                    item, root_fd, descriptor
                )

        finally:

            os.close(descriptor)


def build_plan(item, folder_fd, name):

    manifest = verify_manifest(
        item,
        folder_fd,
        name
    )

    records = manifest["records"]

    payload = {
        "item": item,
        "manifest": manifest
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
        "id": item["id"],
        "original_path": item["original_path"],
        "files": sum(
            row["kind"] == "file"
            for row in records
        ),
        "directories": sum(
            row["kind"] == "directory"
            for row in records
        ),
        "size_bytes": sum(
            row["fingerprint"][4]
            for row in records
            if row["kind"] == "file"
        ),
        "token": token
    }, manifest


def prepare_quarantine_delete(
    item_id,
    *,
    allow_external=False
):

    with recovery_slot():

        item = find_item(item_id, allow_interrupted=True)
        marker = interrupted_marker(item_id)
        if marker is not None:
            return review_interrupted_locked(
                item, marker, allow_external=allow_external
            )

        context = (
            open_quarantine(
                item,
                allow_external=True
            )
            if allow_external
            else open_quarantine(item)
        )

        with context as (
            root_fd, folder_fd, folder, name
        ):

            plan, _ = build_plan(
                item,
                folder_fd,
                name
            )

            root_id, _ = get_transfer_scope(item)

            if root_id != "files":

                plan["root_id"] = root_id

            return plan


def check_identity(metadata, expected):

    if (
        metadata.st_dev != expected[0]
        or metadata.st_ino != expected[1]
        or metadata.st_mode != expected[2]
    ):

        raise ManifestConflict(
            "Identidade alterada durante exclusao"
        )


def remove_manifest_tree(
    folder_fd,
    name,
    manifest,
    *,
    guard=None
):

    records = {
        tuple(record["parts"]): record
        for record in manifest["records"]
    }

    children = {}

    for parts in records:

        if parts:

            children.setdefault(
                parts[:-1], []
            ).append(parts[-1])

    def remove(directory, entry_name, parts):

        if guard is not None:

            guard(directory)

        record = records[parts]

        expected = record["fingerprint"]

        metadata = os.stat(
            entry_name,
            dir_fd=directory,
            follow_symlinks=False
        )

        if fingerprint(metadata) != expected:

            raise ManifestConflict(
                "Item alterado durante exclusao"
            )

        if record["kind"] == "file":

            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_nlink != 1
            ):

                raise ManifestConflict(
                    "Arquivo nao autorizado"
                )

            if guard is None:

                os.unlink(
                    entry_name,
                    dir_fd=directory
                )

            else:

                descriptor = os.open(
                    entry_name,
                    os.O_RDONLY
                    | os.O_NOFOLLOW
                    | os.O_NONBLOCK,
                    dir_fd=directory
                )

                try:

                    if fingerprint(
                        os.fstat(descriptor)
                    ) != expected:

                        raise ManifestConflict(
                            "Arquivo alterado antes da exclusao"
                        )

                    guard(directory, descriptor)

                    current = os.stat(
                        entry_name,
                        dir_fd=directory,
                        follow_symlinks=False
                    )

                    if fingerprint(current) != expected:

                        raise ManifestConflict(
                            "Arquivo alterado durante verificacao"
                        )

                    os.unlink(
                        entry_name,
                        dir_fd=directory
                    )

                    guard(directory)

                finally:

                    os.close(descriptor)

            return

        if (
            record["kind"] != "directory"
            or not stat.S_ISDIR(metadata.st_mode)
        ):

            raise ManifestConflict(
                "Tipo de item invalido"
            )

        descriptor = os.open(
            entry_name,
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW,
            dir_fd=directory
        )

        try:

            if guard is not None:

                guard(directory, descriptor)

            if fingerprint(
                os.fstat(descriptor)
            ) != expected:

                raise ManifestConflict(
                    "Diretorio alterado"
                )

            expected_names = set(
                children.get(parts, [])
            )

            with os.scandir(descriptor) as entries:

                current_names = set()

                for entry in entries:

                    if entry.name not in expected_names:

                        raise ManifestConflict(
                            "Conteudo adicional encontrado"
                        )

                    current_names.add(entry.name)

            if current_names != expected_names:

                raise ManifestConflict(
                    "Conteudo do diretorio alterado"
                )

            for child in sorted(expected_names):

                remove(
                    descriptor,
                    child,
                    parts + (child,)
                )

            current = os.stat(
                entry_name,
                dir_fd=directory,
                follow_symlinks=False
            )

            check_identity(current, expected)

            os.fsync(descriptor)

            if guard is not None:

                guard(directory, descriptor)

            # rmdir falha se houver conteudo adicional.
            os.rmdir(
                entry_name,
                dir_fd=directory
            )

            if guard is not None:

                guard(directory)

        finally:

            os.close(descriptor)

    remove(folder_fd, name, ())


def mark_deletion(item_id, automatic):

    with database() as connection:

        ensure_cleanup_schema(connection)

        connection.execute("""
            INSERT INTO quarantine_deletions (
                id,
                started_at,
                automatic
            )
            VALUES (?, ?, ?)
        """, (
            item_id,
            int(time.time()),
            int(automatic)
        ))


def finish_deletion(item_id):

    with database() as connection:

        connection.execute("""
            DELETE FROM quarantine_manifests
            WHERE id = ?
        """, (item_id,))

        connection.execute("""
            DELETE FROM quarantine_items
            WHERE id = ?
        """, (item_id,))

        connection.execute("""
            DELETE FROM quarantine_deletions
            WHERE id = ?
        """, (item_id,))


def interrupted_marker(item_id):
    return next(
        (row for row in get_interrupted_deletions() if row["id"] == item_id),
        None
    )


def verify_container_absent(item, root_fd, folder):
    # Only live descriptors are checked after unlink/rmdir. Never relax
    # the mount identity check for a descriptor with a deleted path.
    verify_transfer_descriptors(item, root_fd)
    try:
        os.stat(folder, dir_fd=root_fd, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        raise ManifestConflict("Pasta da quarentena ainda existe")
    verify_transfer_descriptors(item, root_fd)


def remove_empty_container(item, root_fd, folder_fd, folder, expected):
    verify_transfer_descriptors(item, root_fd, folder_fd)
    os.fsync(folder_fd)
    current = os.stat(folder, dir_fd=root_fd, follow_symlinks=False)
    check_identity(current, expected)
    check_identity(os.fstat(folder_fd), expected)
    if not os.path.samestat(current, os.fstat(folder_fd)):
        raise ManifestConflict("Descritor da pasta alterado")
    verify_transfer_descriptors(item, root_fd, folder_fd)
    current = os.stat(folder, dir_fd=root_fd, follow_symlinks=False)
    check_identity(current, expected)
    if not os.path.samestat(current, os.fstat(folder_fd)):
        raise ManifestConflict("Nome da pasta alterado")
    # rmdir refuses a nonempty directory; no recursive cleanup here.
    os.rmdir(folder, dir_fd=root_fd)
    os.fsync(root_fd)
    verify_container_absent(item, root_fd, folder)


def review_interrupted_locked(item, marker, *, allow_external=False, token=None):
    # Caller owns the same recovery slot as normal deletion.
    # Only previously sealed single-file operations are eligible.
    # A missing object proves absence at the registered path, not its fate.
    if item.get("kind") != "file" or item.get("state") != "moved":
        raise QuarantineCleanupConflict("Revisao assistida apenas para arquivo individual")
    if marker != interrupted_marker(item["id"]):
        raise QuarantineCleanupConflict("Registro de exclusao alterado")
    stored = get_manifest(item["id"])
    if stored is None or stored["state"] != "sealed":
        raise ManifestConflict("Manifesto original nao confirmado")
    manifest = stored["data"]
    records = manifest["records"]
    if len(records) != 1 or records[0]["parts"] != [] or records[0]["kind"] != "file":
        raise ManifestConflict("Manifesto de arquivo inconsistente")
    expected = records[0]["fingerprint"]
    container = manifest["container"]
    if (
        len(expected) != 7 or len(container) != 7
        or not stat.S_ISREG(expected[2]) or expected[3] != 1
        or str(expected[0]) != item["device"]
        or str(expected[1]) != item["inode"]
        or expected[4] != item["actual_size"]
        or not stat.S_ISDIR(container[2])
        or container[0] != expected[0]
    ):
        raise ManifestConflict("Identidade original inconsistente")
    folder, _, name = validate_item(item, allow_external=allow_external)
    root_id, _ = get_transfer_scope(item)
    external = root_id != "files"
    root = get_transfer_root_path(item)
    media_guard = (
        guard_transfer_media_sources(item, [folder], quarantine=True)
        if external else guard_quarantine_media_sources([folder])
    )
    with media_guard:
        with open_transfer_directory(item, writable=external) as root_fd:
            verify_transfer_descriptors(item, root_fd)
            check_torrent_conflicts(root / folder, get_torrent_protection())
            folder_fd = None
            try:
                try:
                    folder_fd = os.open(
                        folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=root_fd
                    )
                except FileNotFoundError:
                    verify_container_absent(item, root_fd, folder)
                    mode = "missing"
                    observed = None
                else:
                    verify_transfer_descriptors(item, root_fd, folder_fd)
                    current = os.stat(folder, dir_fd=root_fd, follow_symlinks=False)
                    check_identity(current, container)
                    check_identity(os.fstat(folder_fd), container)
                    if not os.path.samestat(current, os.fstat(folder_fd)):
                        raise ManifestConflict("Pasta de quarentena alterada")
                    with os.scandir(folder_fd) as entries:
                        names = []
                        for entry in entries:
                            names.append(entry.name)
                            if len(names) > 1:
                                raise ManifestConflict("Conteudo adicional encontrado")
                    if not names:
                        mode = "empty"
                        observed = fingerprint(os.fstat(folder_fd))
                    elif names == [name]:
                        mode = "intact"
                        observed = verify_manifest(item, folder_fd, name)
                        # Verify the individual file's mount and live identity
                        # before presenting a retry plan, as during deletion.
                        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                     dir_fd=folder_fd)
                        try:
                            if fingerprint(os.fstat(fd)) != expected:
                                raise ManifestConflict("Arquivo da quarentena alterado")
                            verify_transfer_descriptors(item, root_fd, folder_fd, fd)
                            if fingerprint(os.stat(name, dir_fd=folder_fd, follow_symlinks=False)) != expected:
                                raise ManifestConflict("Nome da quarentena alterado")
                        finally:
                            os.close(fd)
                    else:
                        raise ManifestConflict("Conteudo inesperado na quarentena")
                    verify_transfer_descriptors(item, root_fd, folder_fd)

                payload = {
                    "item": item, "marker": marker, "manifest": manifest,
                    "mode": mode, "observed": observed
                }
                review_token = hashlib.sha256(json.dumps(
                    payload, sort_keys=True, ensure_ascii=False
                ).encode("utf-8")).hexdigest()
                plan = {
                    "success": True, "id": item["id"], "root_id": root_id,
                    "original_path": item["original_path"],
                    "review_mode": mode, "files": int(mode == "intact"),
                    "directories": int(mode != "missing"),
                    "size_bytes": expected[4] if mode == "intact" else 0,
                    "token": review_token
                }
                if token is None:
                    return plan
                if not hmac.compare_digest(token, review_token):
                    raise QuarantineCleanupConflict("Plano de revisao alterado. Prepare novamente")

                # No filesystem or database mutation before explicit token match.
                if mode == "intact":
                    verify_manifest(item, folder_fd, name)
                    def guard(*descriptors):
                        verify_transfer_descriptors(item, root_fd, folder_fd, *descriptors)
                    remove_manifest_tree(
                        folder_fd, name, manifest,
                        guard=guard if external else None
                    )
                    remove_empty_container(item, root_fd, folder_fd, folder, container)
                elif mode == "empty":
                    if fingerprint(os.fstat(folder_fd)) != observed:
                        raise ManifestConflict("Pasta vazia alterada")
                    remove_empty_container(item, root_fd, folder_fd, folder, container)
                else:
                    verify_container_absent(item, root_fd, folder)
                    os.fsync(root_fd)
                    verify_container_absent(item, root_fd, folder)
            finally:
                if folder_fd is not None:
                    os.close(folder_fd)

            # Verify live parent before leaving the authorized storage scope.
            verify_container_absent(item, root_fd, folder)

    if external:
        verify_transfer_descriptors(item)
    # Existing marker remains in place until successful verification.
    finish_deletion(item["id"])
    return {
        "success": True, "status": "reconciled", "id": item["id"],
        "root_id": root_id, "review_mode": mode,
        "deleted_bytes": plan["size_bytes"],
        "deleted_files": plan["files"],
        "deleted_directories": plan["directories"]
    }


def delete_quarantine_item(
    item_id,
    *,
    token=None,
    confirm=False,
    automatic=False,
    allow_external=False
):

    if type(automatic) is not bool:

        raise ValueError("Modo invalido")

    if not automatic:

        if confirm is not True:

            raise ValueError(
                "Confirmacao obrigatoria"
            )

        if (
            not isinstance(token, str)
            or not re.fullmatch(r"[a-f0-9]{64}", token)
        ):

            raise ValueError("Token invalido")

    with recovery_slot():

        item = find_item(item_id, allow_interrupted=not automatic)
        marker = interrupted_marker(item_id)
        if marker is not None:
            if automatic:
                raise QuarantineCleanupConflict("Exclusao interrompida requer revisao manual")
            return review_interrupted_locked(
                item, marker, allow_external=allow_external, token=token
            )

        if automatic:

            expiration = calculate_expiration(
                item,
                get_retention_days()
            )

            if (
                expiration is None
                or expiration > time.time()
            ):

                return {
                    "success": False,
                    "status": "not_expired",
                    "id": item_id
                }

        folder, _, _ = validate_item(
            item,
            allow_external=allow_external
        )

        root_id, _ = get_transfer_scope(item)

        external = root_id != "files"

        root = get_transfer_root_path(item)

        media_guard = (
            guard_transfer_media_sources(
                item,
                [folder],
                quarantine=True
            )
            if external
            else guard_quarantine_media_sources(
                [folder]
            )
        )

        context = (
            open_quarantine(
                item,
                allow_external=True,
                removing=True
            )
            if external
            else open_quarantine(item, removing=True)
        )

        marked = False

        try:

            with media_guard:

                with context as (
                    root_fd,
                    folder_fd,
                    folder,
                    name
                ):

                    def guard(*descriptors):

                        verify_transfer_descriptors(
                            item,
                            root_fd,
                            folder_fd,
                            *descriptors
                        )

                    guard()

                    snapshot = get_torrent_protection()

                    check_torrent_conflicts(
                        root / folder,
                        snapshot
                    )

                    plan, manifest = build_plan(
                        item,
                        folder_fd,
                        name
                    )

                    if (
                        not automatic
                        and not hmac.compare_digest(
                            plan["token"], token
                        )
                    ):

                        raise QuarantineCleanupConflict(
                            "Plano alterado. Prepare novamente"
                        )

                    guard()

                    mark_deletion(
                        item_id,
                        automatic
                    )

                    marked = True

                    verify_manifest(
                        item,
                        folder_fd,
                        name
                    )

                    guard()

                    if external:

                        remove_manifest_tree(
                            folder_fd,
                            name,
                            manifest,
                            guard=guard
                        )

                    else:

                        remove_manifest_tree(
                            folder_fd,
                            name,
                            manifest
                        )

                    remove_empty_container(
                        item, root_fd, folder_fd, folder, manifest["container"]
                    )

            # Confirmar somente depois de sair
            # dos contextos de verificacao.

            if external:

                verify_transfer_descriptors(item)

            finish_deletion(item_id)

        except Exception as error:

            if not marked:

                raise

            logger.exception(
                "Exclusao da quarentena interrompida: %s",
                item_id
            )

            raise QuarantineCleanupIncomplete(
                "Exclusao nao confirmada. "
                "Registro preservado para revisao"
            ) from error

        logger.info(
            "Quarentena removida: %s; automatico=%s",
            item_id,
            automatic
        )

        result = {
            "success": True,
            "status": "deleted",
            "id": item_id,
            "deleted_bytes": plan["size_bytes"],
            "deleted_files": plan["files"],
            "deleted_directories": plan["directories"]
        }

        if external:

            result["root_id"] = root_id

        return result


def cleanup_expired_quarantine(
    *,
    after_key=None,
    allow_external=False
):

    days = get_retention_days()
    now = time.time()

    interrupted = {
        row["id"]
        for row in get_interrupted_deletions()
    }

    candidates = []

    for item in get_quarantine_items():

        expiration = calculate_expiration(
            item, days
        )

        if (
            expiration is not None
            and expiration <= now
            and item["id"] not in interrupted
        ):

            candidates.append(item)

    def candidate_key(item):

        return (
            item["quarantined_at"],
            item["id"]
        )

    candidates.sort(key=candidate_key)

    if after_key is not None:

        candidates = (
            [
                item for item in candidates
                if candidate_key(item) > after_key
            ]
            + [
                item for item in candidates
                if candidate_key(item) <= after_key
            ]
        )

    results = []

    next_cursor = after_key

    # Limitar o trabalho de cada ciclo automatico.
    for item in candidates[:10]:

        try:

            if allow_external:

                result = delete_quarantine_item(
                    item["id"],
                    automatic=True,
                    allow_external=True
                )

            else:

                result = delete_quarantine_item(
                    item["id"],
                    automatic=True
                )

        except UploadBusy:

            results.append({
                "id": item["id"],
                "status": "busy"
            })

            break

        except (
            OSError,
            ValueError,
            RuntimeError
        ):

            logger.exception(
                "Limpeza da quarentena bloqueada: %s",
                item["id"]
            )

            result = {
                "id": item["id"],
                "status": "blocked"
            }

        results.append(result)

        next_cursor = candidate_key(item)

    return {
        "success": True,
        "eligible": len(candidates),
        "next_cursor": next_cursor,
        "deleted": sum(
            item["status"] == "deleted"
            for item in results
        ),
        "items": results
    }
