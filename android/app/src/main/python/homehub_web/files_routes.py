import errno

from flask import (
    Blueprint,
    jsonify,
    request,
    current_app
)

from homehub_web.filecore.services.files import (
    DirectoryTooLarge,
    PendingUpload,
    get_file_roots,
    get_directory_with_protection,
    get_external_directory_with_protection
)

from homehub_web.filecore.services.storage import (
    get_storage_info,
    get_storage_volumes
)


files_bp = Blueprint(
    "files",
    __name__,
    url_prefix="/api/files"
)


def file_error(message, status):

    return jsonify({
        "available": False,
        "success": False,
        "message": message
    }), status


from homehub_web.filecore.services.file_roots import (
    get_external_roots_with_capabilities
)


@files_bp.get("/roots")
def roots():

    data = get_file_roots()
    from homehub_web.filecore.services.storage import internal_base, internal_file_limit
    from homehub_web.storage_access import FAT_LIMIT
    internal_limit = FAT_LIMIT
    try:
        internal_base(writable=True)
        internal_limit = internal_file_limit()
        internal_write = True
    except (OSError, RuntimeError):
        internal_write = False
    for root in data["roots"]:
        root.update(kind=root["id"], volume_id="internal", external=False,
                    max_file_size_bytes=internal_limit, can_download=root["available"], can_upload=internal_write and root["id"]=="files",
                    can_create_directory=internal_write and root["id"]=="files",
                    can_copy=internal_write and root["id"]=="files", can_move=internal_write and root["id"]=="files",
                    can_rename=internal_write and root["id"]=="files", can_delete=internal_write and root["id"]=="files")

    data["storage"] = get_storage_info()
    data["storage_volumes"] = get_storage_volumes()

    data["roots"].extend(
        get_external_roots_with_capabilities(
            data["storage_volumes"]
        )
    )

    for root in data["roots"]:
        root["can_download"] = root["available"]
        if root.get("kind") in ("torrents", "downloads"):
            root["read_only"] = True
    return jsonify(data)


@files_bp.get("/list")
def directory_contents():

    root_id = request.args.get("root", "")

    relative_path = request.args.get("path", "")

    try:

        page = int(
            request.args.get("page", "1")
        )

        handler = (
            get_external_directory_with_protection
            if root_id.startswith((
                "files-external-",
                "torrents-external-"
            ))
            else get_directory_with_protection
        )

        from . import retained_files_beta
        data = handler(root_id, relative_path, page)
        return jsonify(retained_files_beta.annotate(root_id, data))

    except ValueError as error:

        return file_error(str(error), 400)

    except DirectoryTooLarge as error:

        return file_error(str(error), 409)

    except PendingUpload:

        return file_error(
            "Arquivo possui uma transferencia pendente",
            409
        )

    except PermissionError:

        return file_error(
            "Acesso ao diretorio nao permitido",
            403
        )

    except (FileNotFoundError, NotADirectoryError):

        return file_error(
            "Diretorio inexistente ou nao autorizado",
            404
        )

    except OSError as error:

        if error.errno == errno.ELOOP:

            return file_error(
                "Link simbolico nao permitido",
                403
            )

        current_app.logger.exception(
            "Erro ao consultar armazenamento"
        )

        return file_error(
            "Armazenamento indisponivel",
            503
        )


from threading import BoundedSemaphore
from flask import send_file
from homehub_web.filecore.services.files import (
    open_download,
    open_external_download
)


DOWNLOAD_LIMIT = 2

download_slots = BoundedSemaphore(
    DOWNLOAD_LIMIT
)


@files_bp.get("/download")
def download_file():

    root_id = request.args.get("root", "")

    relative_path = request.args.get("path", "")

    if not download_slots.acquire(blocking=False):

        return file_error(
            "Limite de downloads simultaneos atingido",
            429
        )

    stream = None
    released = False

    def release_download():

        nonlocal released

        if released:
            return

        released = True

        try:

            if stream is not None:
                stream.close()

        finally:

            download_slots.release()

    try:

        handler = (
            open_external_download
            if root_id.startswith((
                "files-external-",
                "torrents-external-"
            ))
            else open_download
        )

        stream, filename, size = handler(
            root_id,
            relative_path
        )

        response = send_file(
            stream,
            mimetype="application/octet-stream",
            as_attachment=True,
            download_name=filename,
            conditional=False,
            etag=False,
            max_age=0
        )

        response.content_length = size

        response.headers["Cache-Control"] = "no-store"

        response.headers["X-Content-Type-Options"] = "nosniff"

        response.direct_passthrough = False

        response.call_on_close(release_download)

        return response

    except ValueError as error:

        release_download()

        return file_error(str(error), 400)

    except PendingUpload:

        release_download()

        return file_error(
            "Arquivo possui uma transferencia pendente",
            409
        )

    except PermissionError:

        release_download()

        return file_error(
            "Acesso ao arquivo nao permitido",
            403
        )

    except (FileNotFoundError, NotADirectoryError):

        release_download()

        return file_error(
            "Arquivo inexistente ou nao autorizado",
            404
        )

    except OSError as error:

        release_download()

        if error.errno == errno.ELOOP:

            return file_error(
                "Link simbolico nao permitido",
                403
            )

        current_app.logger.exception(
            "Erro ao abrir arquivo para download"
        )

        return file_error(
            "Nao foi possivel acessar o arquivo",
            503
        )

    except BaseException:

        release_download()

        raise


import sqlite3

from werkzeug.exceptions import ClientDisconnected

from homehub_web.filecore.config import EXTERNAL_UPLOAD_ENABLED

from homehub_web.filecore.services.uploads import (
    upload_file,
    UploadBusy,
    InsufficientStorage,
    IncompleteUpload
)


class ContentLengthUploadStream:
    """EOF at the validated HTTP body boundary; never read the next request."""
    def __init__(self, source, length):
        self.source = source
        self.remaining = length

    def read(self, size):
        if size < 0:
            raise ValueError("Leitura sem limite")
        if self.remaining == 0:
            return b""
        chunk = self.source.read(min(size, self.remaining))
        if len(chunk) > min(size, self.remaining):
            raise ValueError("Corpo HTTP excede tamanho informado")
        self.remaining -= len(chunk)
        return chunk


@files_bp.post("/upload")
def receive_file():

    expected_origin = f"http://{request.host}"

    if request.headers.get("Origin") != expected_origin:

        return file_error(
            "Origem da solicitacao nao autorizada",
            403
        )

    if request.headers.get("X-Home-Server-Action") != "1":

        return file_error(
            "Solicitacao nao autorizada",
            403
        )

    if request.mimetype != "application/octet-stream":

        return file_error(
            "Formato de transferencia nao suportado",
            415
        )

    root_id = request.args.get("root", "")

    path = request.args.get("path", "")

    filename = request.args.get("filename", "")

    external = root_id != "files"

    if external:

        import re

        if (
            not EXTERNAL_UPLOAD_ENABLED
            or not re.fullmatch(
                r"files-external-[A-Za-z0-9-]{1,64}",
                root_id
            )
        ):

            return file_error(
                "Upload nao autorizado neste armazenamento",
                403
            )

    if request.headers.get("Transfer-Encoding"):
        return file_error("Transfer-Encoding nao suportado neste upload", 400)

    if request.content_length is None:

        return file_error(
            "Tamanho da transferencia obrigatorio",
            411
        )

    try:

        expected_size = int(
            request.args.get("size", "")
        )

        if (
            expected_size < 0
            or expected_size > 2**63 - 1
            or expected_size != request.content_length
        ):

            raise ValueError(
                "Tamanho da transferencia invalido"
            )

        if len(filename.encode("utf-8")) > 255:

            raise ValueError(
                "Nome de arquivo muito longo"
            )

        options = (
            {
                "root_id": root_id,
                "allow_external": True
            }
            if external
            else {}
        )

        request.max_content_length = expected_size
        result = upload_file(
            filename,
            ContentLengthUploadStream(request.stream, expected_size),
            expected_size,
            relative_path=path,
            **options
        )

        return jsonify(result), 201

    except ValueError as error:

        return file_error(str(error), 400)

    except UploadBusy:

        return file_error(
            "Ja existe um upload em andamento",
            429
        )

    except FileExistsError:

        return file_error(
            "Ja existe um arquivo ou transferencia com este nome",
            409
        )

    except InsufficientStorage:

        return file_error(
            "Espaco insuficiente no armazenamento",
            507
        )

    except (IncompleteUpload, ClientDisconnected):

        message = (
            "Transferencia interrompida. "
            "Consulte Transferencias interrompidas "
            "antes de reenviar."
            if external
            else "Transferencia incompleta ou interrompida"
        )

        return file_error(message, 400)

    except PendingUpload:

        return file_error(
            "Diretorio possui uma transferencia pendente",
            409
        )

    except PermissionError:

        return file_error(
            "Acesso ao armazenamento nao permitido",
            403
        )

    except (FileNotFoundError, NotADirectoryError):

        return file_error(
            "Diretorio de destino inexistente ou nao autorizado",
            404
        )

    except sqlite3.Error:

        current_app.logger.exception(
            "Falha no registro de transferencias"
        )

        return file_error(
            "Registro de transferencias indisponivel",
            503
        )

    except OSError as error:

        if error.errno in (errno.ENOSPC, errno.EDQUOT):

            return file_error(
                "Espaco insuficiente no armazenamento",
                507
            )

        current_app.logger.exception(
            "Erro durante upload"
        )

        return file_error(
            "Nao foi possivel concluir o upload",
            503
        )

    except RuntimeError:

        current_app.logger.exception(
            "Falha interna na transferencia"
        )

        return file_error(
            "Nao foi possivel concluir a transferencia",
            503
        )


import sqlite3

from homehub_web.filecore.services.volume_identity import (
    MissingVolumeIdentity
)

from homehub_web.filecore.services.files import (
    create_directory,
    create_external_directory
)


@files_bp.post("/mkdir")
def make_directory():

    if request.headers.get("Origin") != f"http://{request.host}":

        return file_error(
            "Origem da solicitacao nao autorizada",
            403
        )

    if request.headers.get("X-Home-Server-Action") != "1":

        return file_error(
            "Solicitacao nao autorizada",
            403
        )

    if not request.is_json:

        return file_error(
            "Formato JSON obrigatorio",
            415
        )

    data = request.get_json(silent=True)

    if (
        not isinstance(data, dict)
        or set(data) != {"root", "path", "name"}
        or not all(
            isinstance(value, str)
            for value in data.values()
        )
    ):

        return file_error(
            "Dados da solicitacao invalidos",
            400
        )

    try:

        handler = (
            create_external_directory
            if data["root"].startswith((
                "files-external-",
                "torrents-external-"
            ))
            else create_directory
        )

        result = handler(
            data["root"],
            data["path"],
            data["name"]
        )

        return jsonify(result), 201

    except ValueError as error:

        return file_error(
            str(error),
            400
        )

    except PendingUpload:

        return file_error(
            "Existe uma transferencia pendente neste caminho",
            409
        )

    except FileExistsError:

        return file_error(
            "Ja existe um arquivo ou pasta com este nome",
            409
        )

    except (PermissionError, MissingVolumeIdentity):

        return file_error(
            "Criacao de pasta nao autorizada",
            403
        )

    except (FileNotFoundError, NotADirectoryError):

        return file_error(
            "Diretorio de destino inexistente",
            404
        )

    except sqlite3.Error:

        current_app.logger.exception(
            "Registro de armazenamentos indisponivel"
        )

        return file_error(
            "Nao foi possivel verificar o armazenamento",
            503
        )

    except OSError as error:

        if error.errno == errno.ELOOP:

            return file_error(
                "Link simbolico nao permitido",
                403
            )

        if error.errno in (errno.ENOSPC, errno.EDQUOT):

            return file_error(
                "Espaco insuficiente",
                507
            )

        current_app.logger.exception(
            "Erro ao criar diretorio"
        )

        return file_error(
            "Nao foi possivel criar a pasta",
            503
        )


from homehub_web.filecore.services.file_operations import (
    prepare_copy,
    MAX_SELECTION
)

from homehub_web.filecore.services.copy_jobs import (
    copy_jobs,
    copy_error_info
)


def copy_request():

    if request.headers.get("Origin") != f"http://{request.host}":

        return None, file_error(
            "Origem nao autorizada",
            403
        )

    if request.headers.get("X-Home-Server-Action") != "1":

        return None, file_error(
            "Solicitacao nao autorizada",
            403
        )

    if not request.is_json:

        return None, file_error(
            "Formato JSON obrigatorio",
            415
        )

    if request.content_length is None:

        return None, file_error(
            "Tamanho da solicitacao obrigatorio",
            411
        )

    if request.content_length > 1024 * 1024:

        return None, file_error(
            "Solicitacao muito grande",
            413
        )

    data = request.get_json(silent=True)

    if not isinstance(data, dict):

        return None, file_error(
            "Dados invalidos",
            400
        )

    return data, None


from homehub_web.filecore.config import EXTERNAL_FILE_OPERATIONS_ENABLED


def file_operation_options(
    source_root,
    destination_root,
    *,
    operation,
    start=False
):

    import re

    def external_files_root(root_id):

        return re.fullmatch(
            r"files-external-[A-Za-z0-9-]{1,64}",
            root_id
        ) is not None

    if operation not in (
        "copy", "move", "rename", "delete"
    ):

        raise ValueError("Operacao invalida")

    if source_root == "torrents":

        if operation != "copy":

            raise PermissionError(
                "Origem protegida"
            )

    elif (
        source_root != "files"
        and not external_files_root(source_root)
    ):

        raise ValueError("Origem nao autorizada")

    if (
        destination_root != "files"
        and not external_files_root(
            destination_root
        )
    ):

        raise PermissionError(
            "Destino nao autorizado"
        )

    if operation in ("rename", "delete"):

        if source_root != destination_root:

            raise ValueError(
                "Operacao restrita ao mesmo armazenamento"
            )

    external = (
        external_files_root(source_root)
        or external_files_root(destination_root)
    )

    if not external:

        return {}

    if not EXTERNAL_FILE_OPERATIONS_ENABLED:

        raise PermissionError(
            "Operacoes externas ainda nao habilitadas"
        )

    if not start:

        return {"allow_external": True}

    if operation == "delete":

        return {"allow_external_delete": True}

    options = {
        "allow_external_copy": True
    }

    if operation in ("move", "rename"):

        options["allow_external_relocation"] = True

    return options


def copy_parameters(data):

    if set(data) != {
        "source_root",
        "source_paths",
        "destination_root",
        "destination_path"
    }:

        raise ValueError(
            "Parametros da copia invalidos"
        )

    for key in (
        "source_root",
        "destination_root",
        "destination_path"
    ):

        if not isinstance(data[key], str):

            raise ValueError(
                "Parametro invalido: " + key
            )

    paths = data["source_paths"]

    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= MAX_SELECTION
        or not all(
            isinstance(path, str)
            for path in paths
        )
    ):

        raise ValueError(
            "Selecao de arquivos invalida"
        )

    return data


@files_bp.post("/copy/prepare")
def prepare_file_copy():

    data, error = copy_request()

    if error is not None:

        return error

    try:

        parameters = copy_parameters(data)

        options = file_operation_options(
            parameters["source_root"],
            parameters["destination_root"],
            operation="copy"
        )

        return jsonify(
            prepare_copy(
                **parameters,
                **options
            )
        )

    except Exception as error:

        code, message = copy_error_info(error)

        if code == 503:

            current_app.logger.exception(
                "Falha no planejamento da copia"
            )

        return file_error(message, code)


@files_bp.post("/copy/start")
def start_file_copy():

    data, error = copy_request()

    if error is not None:

        return error

    try:

        parameters = copy_parameters(data)

        options = file_operation_options(
            parameters["source_root"],
            parameters["destination_root"],
            operation="copy",
            start=True
        )

        job = copy_jobs.start(
            **parameters,
            **options
        )

        return jsonify({
            "success": True,
            "job": job
        }), 202

    except Exception as error:

        code, message = copy_error_info(error)

        if code == 503:

            current_app.logger.exception(
                "Falha ao iniciar copia"
            )

        return file_error(message, code)


@files_bp.get("/copy/status")
def file_copy_status():

    job_id = request.args.get("id")

    try:

        job = copy_jobs.status(job_id)

    except KeyError:

        return file_error(
            "Operacao nao encontrada",
            404
        )

    return jsonify({
        "success": True,
        "job": job
    })


@files_bp.post("/copy/cancel")
def cancel_file_copy():

    data, error = copy_request()

    if error is not None:

        return error

    if (
        set(data) != {"id"}
        or not isinstance(data["id"], str)
        or len(data["id"]) != 32
    ):

        return file_error(
            "Identificador invalido",
            400
        )

    try:

        job = copy_jobs.cancel(
            data["id"]
        )

    except DeletionNotCancellable:

        return file_error(
            "A exclusao nao permite cancelamento",
            409
        )

    except KeyError:

        return file_error(
            "Operacao nao encontrada",
            404
        )

    return jsonify({
        "success": True,
        "job": job
    })


from homehub_web.filecore.services.relocation import (
    prepare_move,
    prepare_rename
)

from homehub_web.filecore.services.files import (
    validate_relative_path as relocation_path_parts
)

from homehub_web.filecore.services.file_operations import (
    validate_new_name
)


def move_parameters(data):

    expected = {
        "source_paths",
        "destination_path"
    }

    extended = expected | {
        "source_root",
        "destination_root"
    }

    if set(data) not in (expected, extended):

        raise ValueError(
            "Parametros de movimentacao invalidos"
        )

    if not all(
        isinstance(data.get(key, "files"), str)
        for key in (
            "source_root",
            "destination_root"
        )
    ):

        raise ValueError(
            "Armazenamento invalido"
        )

    paths = data["source_paths"]

    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= MAX_SELECTION
        or not all(
            isinstance(path, str)
            for path in paths
        )
        or not isinstance(
            data["destination_path"], str
        )
    ):

        raise ValueError(
            "Selecao ou destino invalido"
        )

    for path in paths:

        if not relocation_path_parts(path):

            raise ValueError(
                "A raiz nao pode ser movida"
            )

    relocation_path_parts(
        data["destination_path"]
    )

    return data


def rename_parameters(data):

    expected = {
        "source_path",
        "new_name"
    }

    if set(data) not in (
        expected,
        expected | {"source_root"}
    ):

        raise ValueError(
            "Parametros de renomeacao invalidos"
        )

    if not isinstance(
        data.get("source_root", "files"),
        str
    ):

        raise ValueError(
            "Armazenamento invalido"
        )

    if not isinstance(
        data["source_path"], str
    ):

        raise ValueError("Origem invalida")

    parts = relocation_path_parts(
        data["source_path"]
    )

    if not parts:

        raise ValueError(
            "A raiz nao pode ser renomeada"
        )

    validate_new_name(data["new_name"])

    if (
        parts[-1].casefold()
        == data["new_name"].casefold()
    ):

        raise ValueError(
            "O novo nome deve ser diferente do atual"
        )

    return data


def prepare_scoped_relocation(
    source_root,
    source_paths,
    destination_root,
    destination_path,
    *,
    rename_to=None
):

    from homehub_web.filecore.services.file_operations import (
        get_operation_record
    )

    from homehub_web.filecore.services.media_protection import (
        guard_nas_media_sources,
        guard_transfer_media_sources
    )

    source_record = (
        None
        if source_root == "files"
        else get_operation_record(
            source_root,
            allow_external=True
        )
    )

    destination_record = (
        None
        if destination_root == "files"
        else get_operation_record(
            destination_root,
            allow_external=True
        )
    )

    if source_record is None:

        guard = guard_nas_media_sources(
            source_paths
        )

    else:

        guard = guard_transfer_media_sources(
            source_record,
            source_paths
        )

    with guard:

        result = prepare_copy(
            source_root,
            source_paths,
            destination_root,
            destination_path,
            rename_to=rename_to,
            allow_external=True,
            expected_records=(
                source_record,
                destination_record
            )
        )

    result.update({
        "operation": (
            "rename"
            if rename_to is not None
            else "move"
        ),
        "remove_source_after_verification": True
    })

    if rename_to is not None:

        result.update({
            "old_name": relocation_path_parts(
                source_paths[0]
            )[-1],
            "new_name": rename_to
        })

    return result


def relocation_request(operation, start=False):

    data, error = copy_request()

    if error is not None:

        return error

    try:

        if operation == "move":

            parameters = move_parameters(data)

            source_root = parameters.get(
                "source_root", "files"
            )

            destination_root = parameters.get(
                "destination_root", "files"
            )

            options = file_operation_options(
                source_root,
                destination_root,
                operation="move",
                start=start
            )

            if not start:

                if options:

                    return jsonify(
                        prepare_scoped_relocation(
                            source_root,
                            parameters["source_paths"],
                            destination_root,
                            parameters["destination_path"]
                        )
                    )

                return jsonify(
                    prepare_move(
                        parameters["source_paths"],
                        parameters["destination_path"]
                    )
                )

            job = copy_jobs.start(
                source_root=source_root,
                source_paths=parameters["source_paths"],
                destination_root=destination_root,
                destination_path=parameters["destination_path"],
                operation="move",
                **options
            )

        elif operation == "rename":

            parameters = rename_parameters(data)

            source_root = parameters.get(
                "source_root", "files"
            )

            options = file_operation_options(
                source_root,
                source_root,
                operation="rename",
                start=start
            )

            parts = relocation_path_parts(
                parameters["source_path"]
            )

            parent = "/".join(parts[:-1])

            if not start:

                if options:

                    return jsonify(
                        prepare_scoped_relocation(
                            source_root,
                            [parameters["source_path"]],
                            source_root,
                            parent,
                            rename_to=parameters["new_name"]
                        )
                    )

                return jsonify(
                    prepare_rename(
                        parameters["source_path"],
                        parameters["new_name"]
                    )
                )

            job = copy_jobs.start(
                source_root=source_root,
                source_paths=[
                    parameters["source_path"]
                ],
                destination_root=source_root,
                destination_path=parent,
                operation="rename",
                new_name=parameters["new_name"],
                **options
            )

        else:

            raise ValueError("Operacao invalida")

        return jsonify({
            "success": True,
            "job": job
        }), 202

    except Exception as error:

        code, message = copy_error_info(error)

        if code == 503:

            current_app.logger.exception(
                "Falha na operacao de arquivos"
            )

        return file_error(message, code)


@files_bp.post("/move/prepare")
def prepare_file_move():

    return relocation_request("move")


@files_bp.post("/move/start")
def start_file_move():

    return relocation_request(
        "move", start=True
    )


@files_bp.post("/rename/prepare")
def prepare_file_rename():

    return relocation_request("rename")


@files_bp.post("/rename/start")
def start_file_rename():

    return relocation_request(
        "rename", start=True
    )


from homehub_web.filecore.services.deletion import (
    prepare_delete_confirmation
)

from homehub_web.filecore.services.copy_jobs import (
    DeletionNotCancellable
)


def delete_parameters(data, start=False):

    expected = {"source_paths"}

    if start:

        expected.update({
            "confirmation_token",
            "confirm"
        })

    if set(data) not in (
        expected,
        expected | {"source_root"}
    ):

        raise ValueError(
            "Parametros de exclusao invalidos"
        )

    if not isinstance(
        data.get("source_root", "files"),
        str
    ):

        raise ValueError(
            "Armazenamento invalido"
        )

    paths = data["source_paths"]

    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= MAX_SELECTION
        or not all(
            isinstance(path, str)
            for path in paths
        )
    ):

        raise ValueError(
            "Selecao de arquivos invalida"
        )

    for path in paths:

        if not relocation_path_parts(path):

            raise ValueError(
                "A raiz nao pode ser excluida"
            )

    if start:

        if data["confirm"] is not True:

            raise ValueError(
                "Confirmacao explicita obrigatoria"
            )

        token = data["confirmation_token"]

        if (
            not isinstance(token, str)
            or len(token) != 64
            or any(
                char not in "0123456789abcdef"
                for char in token
            )
        ):

            raise ValueError(
                "Identificador de planejamento invalido"
            )

    return data


def deletion_request(start=False):

    data, error = copy_request()

    if error is not None:

        return error

    try:

        parameters = delete_parameters(
            data,
            start=start
        )

        source_root = parameters.get(
            "source_root", "files"
        )

        options = file_operation_options(
            source_root,
            source_root,
            operation="delete",
            start=start
        )

        if not start:

            if options:

                options["root_id"] = source_root

            return jsonify(
                prepare_delete_confirmation(
                    parameters["source_paths"],
                    **options
                )
            )

        job = copy_jobs.start(
            source_root=source_root,
            source_paths=parameters["source_paths"],
            destination_root=source_root,
            destination_path="",
            operation="delete",
            confirmation_token=parameters[
                "confirmation_token"
            ],
            **options
        )

        return jsonify({
            "success": True,
            "job": job
        }), 202

    except Exception as error:

        code, message = copy_error_info(error)

        if code == 503:

            current_app.logger.exception(
                "Falha na operacao de exclusao"
            )

        return file_error(message, code)


@files_bp.post("/delete/prepare")
def prepare_file_delete():

    return deletion_request()


@files_bp.post("/delete/start")
def start_file_delete():

    return deletion_request(start=True)


from homehub_web.filecore.config import EXTERNAL_QUARANTINE_ENABLED

from homehub_web.filecore.services.transfer_scope import (
    transfer_storage_available
)

from homehub_web.filecore.services.quarantine import (
    get_quarantine_overview
)

from homehub_web.filecore.services.quarantine_policy import (
    get_retention_days
)

from homehub_web.filecore.services.quarantine_cleanup import (
    get_interrupted_deletions,
    prepare_quarantine_delete,
    delete_quarantine_item,
    QuarantineCleanupConflict,
    QuarantineCleanupIncomplete
)

from homehub_web.filecore.services.quarantine_manifest import (
    ManifestConflict
)

from homehub_web.filecore.services.transfer_resolution import (
    RecoveryConflict
)

from homehub_web.filecore.services.media_protection import (
    MediaFolderProtected,
    MediaProtectionUnavailable
)


def quarantine_operation_options():

    return (
        {"allow_external": True}
        if EXTERNAL_QUARANTINE_ENABLED
        else {}
    )


def quarantine_error(error):

    if isinstance(error, UploadBusy):

        return file_error(
            "Existe uma operacao em andamento. "
            "Tente novamente posteriormente.",
            429
        )

    if isinstance(error, QuarantineCleanupIncomplete):

        return file_error(
            "Exclusao interrompida. "
            "Registro preservado para revisao manual.",
            409
        )

    if isinstance(error, (
        QuarantineCleanupConflict,
        ManifestConflict,
        RecoveryConflict,
        MediaFolderProtected,
        PendingUpload
    )):

        return file_error(str(error), 409)

    if isinstance(error, ValueError):

        return file_error(str(error), 400)

    if isinstance(error, FileNotFoundError):

        return file_error(
            "Item inexistente ou indisponivel",
            404
        )

    if isinstance(error, PermissionError):

        return file_error(
            "Operacao nao autorizada",
            403
        )

    current_app.logger.exception(
        "Falha na operacao da quarentena"
    )

    return file_error(
        "Quarentena temporariamente indisponivel",
        503
    )


def quarantine_request(expected):

    if request.args:

        return None, file_error(
            "Parametros externos nao permitidos",
            400
        )

    if (
        request.content_length is not None
        and request.content_length > 4096
    ):

        return None, file_error(
            "Solicitacao muito grande",
            413
        )

    data, error = copy_request()

    if error is not None:

        return None, error

    if set(data) != expected:

        return None, file_error(
            "Parametros invalidos",
            400
        )

    item_id = data.get("id")

    if (
        not isinstance(item_id, str)
        or not 1 <= len(item_id) <= 128
        or "/" in item_id
        or chr(92) in item_id
        or any(ord(char) < 32 for char in item_id)
    ):

        return None, file_error(
            "Identificador invalido",
            400
        )

    return data, None


@files_bp.get("/quarantine")
def quarantine_inventory():

    try:

        overview = get_quarantine_overview(
            retention_days=get_retention_days()
        )

        interrupted = get_interrupted_deletions()

        interrupted_ids = {
            row["id"] for row in interrupted
        }

        overview["interrupted_deletions"] = len(
            interrupted_ids
        )

        for item in overview["items"]:

            item["deletion_interrupted"] = (
                item["id"] in interrupted_ids
            )

        return jsonify(
            enrich_quarantine_inventory(overview)
        )

    except Exception as error:

        return quarantine_error(error)


@files_bp.post("/quarantine/delete/prepare")
def quarantine_delete_prepare():

    data, error = quarantine_request({"id"})

    if error is not None:

        return error

    try:

        return jsonify(
            prepare_quarantine_delete(
                data["id"],
                **quarantine_operation_options()
            )
        )

    except Exception as error:

        return quarantine_error(error)


@files_bp.post("/quarantine/delete/confirm")
def quarantine_delete_confirm():

    data, error = quarantine_request({
        "id", "token", "confirm"
    })

    if error is not None:

        return error

    if data["confirm"] is not True:

        return file_error(
            "Confirmacao explicita obrigatoria",
            400
        )

    token = data["token"]

    if (
        not isinstance(token, str)
        or len(token) != 64
        or any(
            char not in "0123456789abcdef"
            for char in token
        )
    ):

        return file_error("Token invalido", 400)

    try:

        return jsonify(
            delete_quarantine_item(
                data["id"],
                token=token,
                confirm=True,
                automatic=False,
                **quarantine_operation_options()
            )
        )

    except Exception as error:

        return quarantine_error(error)


from homehub_web.filecore.services.transfer_resolution import (
    prepare_recovery,
    execute_recovery
)


@files_bp.post("/recovery/prepare")
def recovery_prepare():

    data, error = quarantine_request({"id"})

    if error is not None:

        return error

    try:

        return jsonify(
            prepare_recovery(
                data["id"],
                **quarantine_operation_options()
            )
        )

    except Exception as error:

        return quarantine_error(error)


@files_bp.post("/recovery/confirm")
def recovery_confirm():

    data, error = quarantine_request({
        "id",
        "action",
        "token",
        "confirm"
    })

    if error is not None:

        return error

    if data["confirm"] is not True:

        return file_error(
            "Confirmacao explicita obrigatoria",
            400
        )

    action = data["action"]

    if action not in (
        "clear_missing",
        "quarantine"
    ):

        return file_error(
            "Acao de recuperacao invalida",
            400
        )

    token = data["token"]

    if (
        not isinstance(token, str)
        or len(token) != 64
        or any(
            char not in "0123456789abcdef"
            for char in token
        )
    ):

        return file_error(
            "Token invalido",
            400
        )

    try:

        return jsonify(
            execute_recovery(
                data["id"],
                action,
                token,
                confirm=True,
                **quarantine_operation_options()
            )
        )

    except Exception as error:

        return quarantine_error(error)


from homehub_web.filecore.services.transfer_recovery import (
    get_pending_transfers
)

from homehub_web.filecore.services.transfer_registry import (
    pending_uploads
)

from homehub_web.filecore.services.quarantine_manifest import (
    get_manifest
)


@files_bp.get("/recovery/pending")
def recovery_diagnostics():

    try:

        return jsonify(
            get_pending_transfers()
        )

    except Exception as error:

        return quarantine_error(error)


def enrich_quarantine_inventory(overview):

    pending_ids = {
        row["id"]
        for row in pending_uploads()
    }

    known_bytes = 0
    unknown_sizes = 0

    for item in overview["items"]:

        item["recorded_size_bytes"] = None
        item["manifest_state"] = "missing"

        try:

            manifest = get_manifest(item["id"])

            if manifest is not None:

                item["manifest_state"] = manifest["state"]

                if manifest["state"] == "sealed":

                    records = manifest["data"]["records"]

                    sizes = [
                        row["fingerprint"][4]
                        for row in records
                        if row["kind"] == "file"
                    ]

                    if not all(
                        type(size) is int and size >= 0
                        for size in sizes
                    ):

                        raise ValueError(
                            "Tamanho de manifesto invalido"
                        )

                    item["recorded_size_bytes"] = sum(sizes)

        except (ValueError, TypeError, KeyError, IndexError):

            item["manifest_state"] = "invalid"
            item["recorded_size_bytes"] = None

        size = item["recorded_size_bytes"]

        if size is None:

            unknown_sizes += 1

        else:

            known_bytes += size

        item["residual_pending"] = (
            item.get("transfer_id") in pending_ids
        )

        item["requires_review"] = (
            item.get("state") != "moved"
            or item["manifest_state"] != "sealed"
            or item.get("deletion_interrupted", False)
            or item["residual_pending"]
        )

        item["root_id"] = item.get("root_id", "files")

        item["storage_available"] = (
            transfer_storage_available(item)
        )

        item["can_delete"] = (
            item["storage_available"]
            and not item["requires_review"]
            and (
                item["root_id"] == "files"
                or EXTERNAL_QUARANTINE_ENABLED
            )
        )

        # An interrupted single-file deletion can be reviewed, never auto-retried.
        # The plan endpoint revalidates the sealed manifest and the live volume.
        item["can_review_deletion"] = (
            item["storage_available"]
            and item.get("state") == "moved"
            and item.get("kind") == "file"
            and item["manifest_state"] == "sealed"
            and item.get("deletion_interrupted") is True
            and not item["residual_pending"]
            and (
                item["root_id"] == "files"
                or EXTERNAL_QUARANTINE_ENABLED
            )
        )
        # A identidade persistente e de uso interno.
        item.pop("volume_identity", None)

    overview["recorded_size_bytes"] = known_bytes
    overview["unknown_size_items"] = unknown_sizes

    return overview


@files_bp.post("/download-zip")
def download_zip():
    from flask import Response, stream_with_context
    from .filecore.services import archive_beta18 as archive
    # A navigation POST may omit Origin (or send null under no-referrer).
    # The global auth hook requires a valid session and CSRF token for every POST.
    if (request.headers.get("Origin") not in (None, "null", request.host_url.rstrip('/'))
            or request.headers.get("Sec-Fetch-Site") not in (None, "same-origin")):
        return file_error("Origem não autorizada", 403)
    if request.args or set(request.form) != {"root", "path", "csrf_token"} or len(request.form.getlist("root")) != 1:
        return file_error("Seleção inválida", 400)
    root = request.form.get("root", "")
    paths = request.form.getlist("path")
    if not download_slots.acquire(blocking=False):
        return file_error("Limite de downloads simultâneos atingido", 429)
    released=False
    def release():
        nonlocal released
        if not released:
            released=True
            download_slots.release()
    try:
        identity, entries = archive.prepare(root, paths)
        def generate():
            try:
                yield from archive.stream_zip(root, identity, entries)
            finally:
                release()
        name = "HomeHub-arquivos.zip" if len(paths)!=1 else paths[0].rsplit('/',1)[-1]+".zip"
        # ASCII fallback plus UTF-8 filename, without injecting raw Unicode in WSGI headers.
        from urllib.parse import quote
        header = "attachment; filename=HomeHub-arquivos.zip; filename*=UTF-8''"+quote(name,safe='')
        response = Response(stream_with_context(generate()), mimetype="application/zip")
        response.headers["Content-Disposition"] = header
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.call_on_close(release)
        return response
    except ValueError as exc:
        release(); return file_error(str(exc),400)
    except (DirectoryTooLarge, PendingUpload, RuntimeError) as exc:
        release(); return file_error(str(exc),409)
    except PermissionError:
        release(); return file_error("Acesso não autorizado",403)
    except (FileNotFoundError, NotADirectoryError):
        release(); return file_error("Item indisponível",404)
    except OSError:
        release(); current_app.logger.exception("ZIP preparation failed"); return file_error("Armazenamento indisponível",503)
    except BaseException:
        release(); raise


@files_bp.post("/retained-delete/prepare")
def retained_delete_prepare():
    from . import retained_files_beta as retained
    if request.headers.get('Origin') != f'http://{request.host}':
        return file_error('Origem invalida',403)
    data = request.get_json(silent=True)
    if not isinstance(data,dict) or set(data) != {'root','paths'}:
        return file_error('Parametros invalidos',400)
    try:
        return jsonify(retained.prepare(data['root'],data['paths']))
    except ValueError as exc:
        return file_error(str(exc),400)
    except PermissionError as exc:
        return file_error(str(exc),403)
    except Exception as exc:
        current_app.logger.warning('Retained deletion preparation blocked: %s',type(exc).__name__)
        return file_error('Nao foi possivel verificar os dados preservados. Atualize o explorador.',503)


@files_bp.post("/retained-delete/execute")
def retained_delete_execute():
    from . import retained_files_beta as retained
    if request.headers.get('Origin') != f'http://{request.host}':
        return file_error('Origem invalida',403)
    data = request.get_json(silent=True)
    if not isinstance(data,dict) or set(data) != {'token'}:
        return file_error('Parametros invalidos',400)
    slots = 0
    try:
        # Avoid deleting while a file or archive is being downloaded via the explorer.
        for _ in range(DOWNLOAD_LIMIT):
            if not download_slots.acquire(blocking=False):
                return file_error('Aguarde os downloads em andamento; prepare novamente.',409)
            slots += 1
        return jsonify(retained.execute(data['token']))
    except ValueError as exc:
        return file_error(str(exc),400)
    except PermissionError as exc:
        return file_error(str(exc)+'; se a exclusao iniciou, pode ter sido parcial. Atualize o explorador.',403)
    except Exception as exc:
        current_app.logger.warning('Retained deletion not confirmed: %s',type(exc).__name__)
        return file_error('Exclusao nao confirmada; pode ter sido parcial. Atualize o explorador.',503)
    finally:
        for _ in range(slots):
            download_slots.release()
