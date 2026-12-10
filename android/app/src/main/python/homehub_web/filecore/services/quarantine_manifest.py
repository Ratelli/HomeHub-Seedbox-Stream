import os
import stat
import json

from homehub_web.filecore.services.transfer_registry import database


MAX_MANIFEST_ENTRIES = 10000
MAX_MANIFEST_DEPTH = 64


class ManifestConflict(RuntimeError):
    pass


def fingerprint(metadata):

    return [
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns
    ]


def capture_manifest(parent_fd, name):

    records = []

    root_device = os.fstat(parent_fd).st_dev

    def visit(directory, entry_name, parts):

        if len(records) >= MAX_MANIFEST_ENTRIES:

            raise ManifestConflict(
                "Limite de itens do manifesto excedido"
            )

        if len(parts) > MAX_MANIFEST_DEPTH:

            raise ManifestConflict(
                "Profundidade maxima excedida"
            )

        metadata = os.stat(
            entry_name,
            dir_fd=directory,
            follow_symlinks=False
        )

        if (
            metadata.st_dev != root_device
            or metadata.st_ino <= 0
        ):

            raise ManifestConflict(
                "Identidade de armazenamento invalida"
            )

        is_file = stat.S_ISREG(metadata.st_mode)

        is_directory = stat.S_ISDIR(metadata.st_mode)

        if not (is_file or is_directory):

            raise ManifestConflict(
                "Tipo de arquivo nao permitido"
            )

        if is_file and metadata.st_nlink != 1:

            raise ManifestConflict(
                "Link fisico nao permitido"
            )

        record = {
            "parts": list(parts),
            "kind": (
                "directory" if is_directory else "file"
            ),
            "fingerprint": fingerprint(metadata)
        }

        records.append(record)

        if is_directory:

            descriptor = os.open(
                entry_name,
                os.O_RDONLY
                | os.O_DIRECTORY
                | os.O_NOFOLLOW,
                dir_fd=directory
            )

            try:

                if fingerprint(
                    os.fstat(descriptor)
                ) != record["fingerprint"]:

                    raise ManifestConflict(
                        "Diretorio alterado"
                    )

                with os.scandir(descriptor) as entries:

                    for entry in entries:

                        visit(
                            descriptor,
                            entry.name,
                            parts + (entry.name,)
                        )

                if fingerprint(
                    os.fstat(descriptor)
                ) != record["fingerprint"]:

                    raise ManifestConflict(
                        "Conteudo alterado durante inventario"
                    )

            finally:

                os.close(descriptor)

        current = os.stat(
            entry_name,
            dir_fd=directory,
            follow_symlinks=False
        )

        if fingerprint(current) != record["fingerprint"]:

            raise ManifestConflict(
                "Item alterado durante inventario"
            )

    visit(parent_fd, name, ())

    records.sort(
        key=lambda item: item["parts"]
    )

    return records


def capture_quarantine(folder_fd, name):

    before = fingerprint(
        os.fstat(folder_fd)
    )

    with os.scandir(folder_fd) as entries:

        names = []

        for entry in entries:

            names.append(entry.name)

            if len(names) > 1:

                raise ManifestConflict(
                    "Conteudo adicional na quarentena"
                )

    if names != [name]:

        raise ManifestConflict(
            "Conteudo da quarentena inconsistente"
        )

    records = capture_manifest(
        folder_fd,
        name
    )

    after = fingerprint(
        os.fstat(folder_fd)
    )

    if before != after:

        raise ManifestConflict(
            "Pasta de quarentena alterada"
        )

    return {
        "container": after,
        "records": records
    }


def ensure_manifest_schema(connection):

    connection.execute("""
        CREATE TABLE IF NOT EXISTS quarantine_manifests (
            id TEXT PRIMARY KEY,
            manifest_json TEXT NOT NULL,
            state TEXT NOT NULL
                CHECK (state IN ('prepared', 'sealed'))
        )
    """)


def register_manifest(item_id, records):

    with database() as connection:

        ensure_manifest_schema(connection)

        item = connection.execute("""
            SELECT state
            FROM quarantine_items
            WHERE id = ?
        """, (item_id,)).fetchone()

        if item is None or item["state"] != "prepared":

            raise ManifestConflict(
                "Registro de quarentena invalido"
            )

        connection.execute("""
            INSERT INTO quarantine_manifests (
                id,
                manifest_json,
                state
            )
            VALUES (?, ?, 'prepared')
        """, (
            item_id,
            json.dumps(
                records,
                separators=(",", ":")
            )
        ))


def get_manifest(item_id):

    with database() as connection:

        exists = connection.execute("""
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'quarantine_manifests'
        """).fetchone()

        if exists is None:
            return None

        row = connection.execute("""
            SELECT *
            FROM quarantine_manifests
            WHERE id = ?
        """, (item_id,)).fetchone()

        if row is None:
            return None

        return {
            "state": row["state"],
            "data": json.loads(
                row["manifest_json"]
            )
        }


def comparable_records(records):

    result = []

    for record in records:

        metadata = record["fingerprint"].copy()

        if not record["parts"]:

            # A movimentacao pode alterar o ctime
            # do item principal.
            metadata[-1] = None

            # No Android, a movimentacao de um diretorio
            # tambem pode alterar seu mtime.
            # Esta excecao vale somente na comparacao
            # antes e depois da movimentacao.
            if record["kind"] == "directory":
                metadata[-2] = None

        result.append({
            **record,
            "fingerprint": metadata
        })

    return result


def seal_manifest(item_id, folder_fd, name):

    current = capture_quarantine(
        folder_fd,
        name
    )

    with database() as connection:

        row = connection.execute("""
            SELECT *
            FROM quarantine_manifests
            WHERE id = ?
        """, (item_id,)).fetchone()

        if row is None or row["state"] != "prepared":

            raise ManifestConflict(
                "Manifesto preparado nao encontrado"
            )

        original = json.loads(
            row["manifest_json"]
        )

        if comparable_records(original) != comparable_records(
            current["records"]
        ):

            raise ManifestConflict(
                "Conteudo alterado durante movimentacao"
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
            item_id
        ))

        if result.rowcount != 1:

            raise ManifestConflict(
                "Confirmacao do manifesto falhou"
            )


def verify_manifest(item, folder_fd, name):

    # O chamador deve manter o bloqueio de operacoes.

    if item["state"] != "moved":

        raise ManifestConflict(
            "Quarentena ainda nao confirmada"
        )

    manifest = get_manifest(
        item["id"]
    )

    if (
        manifest is None
        or manifest["state"] != "sealed"
    ):

        raise ManifestConflict(
            "Manifesto nao confirmado"
        )

    current = capture_quarantine(
        folder_fd,
        name
    )

    if current != manifest["data"]:

        raise ManifestConflict(
            "Conteudo da quarentena alterado"
        )

    root = current["records"][0]

    metadata = root["fingerprint"]

    if (
        root["kind"] != item["kind"]
        or str(metadata[0]) != item["device"]
        or str(metadata[1]) != item["inode"]
    ):

        raise ManifestConflict(
            "Identidade da quarentena inconsistente"
        )

    return current
