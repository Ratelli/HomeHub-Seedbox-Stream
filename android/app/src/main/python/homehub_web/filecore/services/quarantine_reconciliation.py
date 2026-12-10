import os
import re
import stat
import time

from homehub_web.filecore.services import files

from homehub_web.filecore.services.transfer_scope import (
    require_internal_recovery,
    get_transfer_scope,
    open_transfer_directory,
    verify_transfer_descriptors
)

from homehub_web.filecore.services.quarantine import ensure_schema

from homehub_web.filecore.services.transfer_registry import database

from homehub_web.filecore.services.transfer_resolution import (
    recovery_slot,
    inspect_target,
    RecoveryConflict
)


from homehub_web.filecore.services.quarantine_manifest import (
    capture_quarantine,
    comparable_records,
    ManifestConflict
)

import json


def reconcile_manifest(
    connection, item, folder_fd, name
):

    exists = connection.execute("""
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table'
          AND name = 'quarantine_manifests'
    """).fetchone()

    if exists is None:

        raise ManifestConflict(
            "Inventario de manifestos ausente"
        )

    row = connection.execute("""
        SELECT *
        FROM quarantine_manifests
        WHERE id = ?
    """, (item["id"],)).fetchone()

    if row is None:

        raise ManifestConflict(
            "Manifesto original ausente"
        )

    stored = json.loads(
        row["manifest_json"]
    )

    current = capture_quarantine(
        folder_fd,
        name
    )

    if row["state"] == "sealed":

        if stored != current:

            raise ManifestConflict(
                "Manifesto confirmado foi alterado"
            )

        return

    if (
        row["state"] != "prepared"
        or item["state"] != "prepared"
    ):

        raise ManifestConflict(
            "Estado do manifesto inconsistente"
        )

    if comparable_records(stored) != comparable_records(
        current["records"]
    ):

        raise ManifestConflict(
            "Conteudo alterado apos interrupcao"
        )

    result = connection.execute("""
        UPDATE quarantine_manifests
        SET state = 'sealed',
            manifest_json = ?
        WHERE id = ?
          AND state = 'prepared'
    """, (
        json.dumps(
            current,
            separators=(",", ":")
        ),
        item["id"]
    ))

    if result.rowcount != 1:

        raise ManifestConflict(
            "Confirmacao do manifesto falhou"
        )


def validate_item(item, *, allow_external=False):

    if not allow_external:

        require_internal_recovery(item)

    get_transfer_scope(item)

    transfer_id = item["transfer_id"]

    if not re.fullmatch(
        r"[a-f0-9]{32}", transfer_id
    ):

        raise RecoveryConflict(
            "Identificador invalido"
        )

    folder = item["id"]

    if not re.fullmatch(
        r"\.ahs-recovery-"
        + transfer_id
        + r"-[a-f0-9]{32}",
        folder
    ):

        raise RecoveryConflict(
            "Pasta de quarentena invalida"
        )

    parts = files.validate_relative_path(
        item["original_path"]
    )

    if not parts:

        raise RecoveryConflict(
            "Caminho original invalido"
        )

    name = parts[-1]

    if item["quarantine_path"] != (
        folder + "/" + name
    ):

        raise RecoveryConflict(
            "Caminho de quarentena inconsistente"
        )

    return folder, "/".join(parts[:-1]), name


def validate_pending(connection, item):

    item_scope = get_transfer_scope(item)

    records = connection.execute("""
        SELECT *
        FROM pending_uploads
    """).fetchall()

    key = item["original_path"].casefold()

    for row in records:

        record = dict(row)

        if record["id"] == item["transfer_id"]:

            if get_transfer_scope(record) != item_scope:

                raise RecoveryConflict(
                    "Armazenamento da transferencia inconsistente"
                )

            expected = {
                "filename": item["original_path"],
                "filename_key": key,
                "expected_size": item["expected_size"],
                "device": item["device"],
                "inode": item["inode"]
            }

            if any(
                record[field] != value
                for field, value in expected.items()
            ):

                raise RecoveryConflict(
                    "Registro original inconsistente"
                )

            continue

        if record.get("root_id", "files") != item_scope[0]:

            continue

        other = record["filename_key"]

        if (
            key == other
            or key.startswith(other + "/")
            or other.startswith(key + "/")
        ):

            raise RecoveryConflict(
                "Existem transferencias sobrepostas"
            )


def reconcile_item(
    connection,
    item,
    *,
    allow_external=False
):

    folder, parent, name = validate_item(
        item,
        allow_external=allow_external
    )

    validate_pending(connection, item)

    root_id, _ = get_transfer_scope(item)

    external = root_id != "files"

    with (
        open_transfer_directory(
            item,
            writable=external
        ) as root_fd,
        open_transfer_directory(
            item,
            parent,
            writable=external
        ) as original_fd
    ):

        verify_transfer_descriptors(
            item,
            root_fd,
            original_fd
        )

        original = inspect_target(
            item,
            original_fd,
            name
        )

        try:

            quarantine_fd = os.open(
                folder,
                os.O_RDONLY
                | os.O_DIRECTORY
                | os.O_NOFOLLOW,
                dir_fd=root_fd
            )

        except FileNotFoundError:

            return (
                "not_moved"
                if original is not None
                else "destination_missing"
            )

        try:

            verify_transfer_descriptors(
                item,
                root_fd,
                original_fd,
                quarantine_fd
            )

            target = inspect_target(
                item,
                quarantine_fd,
                name
            )

            if target is None:

                return (
                    "not_moved"
                    if original is not None
                    else "destination_missing"
                )

            if original is not None:

                raise RecoveryConflict(
                    "Origem e destino existem"
                )

            with os.scandir(
                quarantine_fd
            ) as entries:

                names = []

                for entry in entries:

                    names.append(entry.name)

                    if len(names) > 1:

                        raise RecoveryConflict(
                            "Conteudo adicional encontrado"
                        )

            if names != [name]:

                raise RecoveryConflict(
                    "Conteudo inesperado na quarentena"
                )

            if item["kind"] == "file":

                if (
                    not stat.S_ISREG(target.st_mode)
                    or target.st_size
                    != item["actual_size"]
                ):

                    raise RecoveryConflict(
                        "Arquivo de quarentena alterado"
                    )

            elif item["kind"] == "directory":

                if not stat.S_ISDIR(target.st_mode):

                    raise RecoveryConflict(
                        "Tipo de destino alterado"
                    )

            else:

                raise RecoveryConflict(
                    "Tipo de item invalido"
                )

            verify_transfer_descriptors(
                item,
                root_fd,
                original_fd,
                quarantine_fd
            )

            # Confirmar a persistencia da movimentacao.

            os.fsync(quarantine_fd)
            os.fsync(original_fd)
            os.fsync(root_fd)

            if inspect_target(
                item,
                original_fd,
                name
            ) is not None:

                raise RecoveryConflict(
                    "Caminho original ocupado"
                )

            reconcile_manifest(
                connection,
                item,
                quarantine_fd,
                name
            )

            verify_transfer_descriptors(
                item,
                root_fd,
                original_fd,
                quarantine_fd
            )

            if item["state"] == "prepared":

                connection.execute("""
                    UPDATE quarantine_items
                    SET state = 'moved',
                        quarantined_at = ?
                    WHERE id = ?
                      AND state = 'prepared'
                """, (
                    int(time.time()),
                    item["id"]
                ))

            connection.execute("""
                DELETE FROM pending_uploads
                WHERE id = ?
            """, (
                item["transfer_id"],
            ))

            verify_transfer_descriptors(
                item,
                root_fd,
                original_fd,
                quarantine_fd
            )

            return "reconciled"

        finally:

            os.close(quarantine_fd)


def reconcile_quarantine(*, allow_external=False):

    results = []

    with recovery_slot(), database() as connection:

        connection.execute("BEGIN IMMEDIATE")

        ensure_schema(connection)

        rows = connection.execute("""
            SELECT q.*
            FROM quarantine_items AS q
            WHERE q.state = 'prepared'
               OR EXISTS (
                   SELECT 1
                   FROM pending_uploads AS p
                   WHERE p.id = q.transfer_id
               )
            ORDER BY q.prepared_at, q.id
        """).fetchall()

        for row in rows:

            item = dict(row)

            result = {
                "id": item["id"],
                "original_path": item["original_path"]
            }

            connection.execute(
                "SAVEPOINT reconcile_item"
            )

            try:

                if allow_external:

                    result["status"] = reconcile_item(
                        connection,
                        item,
                        allow_external=True
                    )

                else:

                    result["status"] = reconcile_item(
                        connection,
                        item
                    )

            except (
                RecoveryConflict,
                ManifestConflict,
                ValueError
            ) as error:

                connection.execute(
                    "ROLLBACK TO reconcile_item"
                )

                result["status"] = "conflict"
                result["message"] = str(error)

            except OSError:

                connection.execute(
                    "ROLLBACK TO reconcile_item"
                )

                result["status"] = "unavailable"

            finally:

                connection.execute(
                    "RELEASE reconcile_item"
                )

            results.append(result)

    return {
        "success": True,
        "total": len(results),
        "reconciled": sum(
            item["status"] == "reconciled"
            for item in results
        ),
        "items": results
    }
