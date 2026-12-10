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


def find_item(item_id):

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

    if any(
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
def open_quarantine(item, *, allow_external=False):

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

            verify_transfer_descriptors(
                item,
                root_fd,
                descriptor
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

        item = find_item(item_id)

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

        item = find_item(item_id)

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
                allow_external=True
            )
            if external
            else open_quarantine(item)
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

                    os.fsync(folder_fd)

                    guard()

                    current = os.stat(
                        folder,
                        dir_fd=root_fd,
                        follow_symlinks=False
                    )

                    check_identity(
                        current,
                        manifest["container"]
                    )

                    guard()

                    os.rmdir(
                        folder,
                        dir_fd=root_fd
                    )

                    os.fsync(root_fd)

                    guard()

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
