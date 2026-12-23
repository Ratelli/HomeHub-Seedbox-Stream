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

SEED_BYTES=200*1024**3
SEED_FILES=5000
SEED_MANIFEST=4*1024**2
SEED_NODES=12000

@files_bp.post('/seed-preflight')
@files_bp.post('/seed-import')
def seed_import():
    from .auth_routes import is_valid_session,validate_csrf
    from . import torrent_manager_beta as tm
    from .filecore.services.uploads import upload_slot,reopen_created_external
    from .filecore.services.external_root_access import verify_external_file
    if (request.headers.get('Origin')!='http://'+request.host or
        request.headers.get('X-Home-Server-Action')!='1' or not is_valid_session() or not validate_csrf()):
        return file_error('Sessão ou origem inválida',403)
    if (request.mimetype!='application/octet-stream' or request.headers.get('Transfer-Encoding')
        or not request.content_length or not 4<request.content_length<=SEED_BYTES+(SEED_MANIFEST+4)):
        return file_error('Envio inválido ou acima do limite',400)
    preflight=request.path.endswith('/seed-preflight')
    if preflight and request.content_length>(SEED_MANIFEST+4):return file_error('Lista muito grande',400)
    request.max_content_length=request.content_length
    rid=request.args.get('root','')
    if not upload_slot.acquire(blocking=False):return file_error('Outra transferência em andamento',409)
    diag={'stage':'destino'}
    try:
        if rid!='torrents':tm.external_id(rid)
        diag['stage']='abrir volume'
        with tm.root_directory(rid) as (path,root):
            def check(fd):
                import os
                if not os.path.samestat(path.lstat(),os.fstat(root)):raise PermissionError()
                if rid!='torrents':verify_external_file(rid,root,fd)
            def reserve(size):
                with tm.service._guard:
                    tm.check_live()
                    if tm.preparation_running():raise ValueError()
                    tm.capacity(root,size,rid)
            def reopen(parent,name,fd,meta):
                def guard(*descriptors):
                    for d in descriptors:check(d)
                return reopen_created_external(parent,name,fd,meta,guard)
            diag['stage']='limite do volume'
            ceiling=tm.destination_file_limit(rid)
            result=_seed_write(request.stream,request.content_length,root,check,reserve,tm._reuse_parts,diag,reopen if rid!='torrents' else None,ceiling,preflight)
            diag['stage']='confirmar volume' 
        return jsonify(result),201
    except Exception as e:
        import errno,traceback
        last=traceback.extract_tb(e.__traceback__)[-1]
        code=errno.errorcode.get(getattr(e,'errno',None),'')
        detail=f"{diag['stage']} · {type(e).__name__} {code} · {last.name} L{last.lineno}"
        extra=' Verifique a pasta criada antes de repetir.' if diag.get('folder') else ''
        if type(e).__name__=='UnknownVolume':extra=' Use Preparar pastas do HomeHub no aplicativo.'
        if preflight:
            if isinstance(e,ValueError) and str(e).startswith(('O volume','Espaco insuficiente','O lote excede')):
                return file_error(str(e),409)
            return file_error('Pré-verificação recusada. Confira o destino, o espaço livre e o Transmission. '+detail,409)
        current_app.logger.exception('DEV04T import')
        return file_error('Importação interrompida em '+detail+extra,409)
    finally:upload_slot.release()

def _seed_write(stream,length,root,check,reserve,parts,diag=None,reopen=None,ceiling=None,preflight=False):
    import errno
    if diag is None:diag={}
    diag["stage"]="ler lista"
    import os,secrets,json,hashlib,stat
    from contextlib import ExitStack
    def read(n):
        b=stream.read(n)
        if len(b)!=n:raise ValueError()
        return b
    n=int.from_bytes(read(4),'big')
    if not 0<n<=SEED_MANIFEST:raise ValueError()
    rows=json.loads(read(n).decode('utf8'))
    if not isinstance(rows,list) or not 1<=len(rows)<=SEED_FILES:raise ValueError()
    plan=[];seen={};total=0
    for row in rows:
        if not isinstance(row,list) or len(row)!=2:raise ValueError()
        name,size=row
        if not isinstance(name,str) or type(size)!=int or not 0<=size<=SEED_BYTES:raise ValueError()
        if ceiling is not None and size>ceiling:
            raise ValueError('O volume não confirma suporte a arquivos desse tamanho. Verifique o sistema de arquivos.')
        path=parts(name)
        if not 1<=len(path)<=12 or len(name.encode())>768:raise ValueError()
        for i in range(1,len(path)+1):
            key='/'.join(path[:i])
            entry=(key,i==len(path))
            old=seen.get(key.casefold())
            if old is not None and (old!=entry or i==len(path)):raise ValueError()
            seen[key.casefold()]=entry
            if len(seen)>SEED_NODES:raise ValueError('O lote excede 12.000 arquivos e pastas somados.')
        plan.append((name,path,size));total+=size
    if (0 if preflight else total)+n+4!=length or total>SEED_BYTES or len(seen)>SEED_NODES:raise ValueError()
    diag["stage"]="reservar espaço"
    check(root);reserve(total+4096*len(seen))
    if preflight:return dict(success=True,bytes=total)
    batch='Importacao-'+secrets.token_hex(10)
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    from contextlib import contextmanager
    made=[];dirs={};hashes={}
    @contextmanager
    def parent_at(key,creating=False):
        parent=root
        with ExitStack() as stack:
            check(root)
            for depth,part in enumerate(key,1):
                prefix=key[:depth]
                if prefix not in dirs:
                    if not creating:raise PermissionError()
                    diag["stage"]="criar pasta"
                    os.mkdir(part,0o700,dir_fd=parent)
                    meta=os.stat(part,dir_fd=parent,follow_symlinks=False)
                    if not stat.S_ISDIR(meta.st_mode):raise PermissionError()
                    dirs[prefix]=meta
                    made.append((prefix[:-1],part,meta,True))
                child=os.open(part,flags,dir_fd=parent)
                stack.callback(os.close,child)
                if not os.path.samestat(dirs[prefix],os.fstat(child)):raise PermissionError()
                check(child)
                parent=child
            yield parent
    try:
        for name,path,size in plan:
            parent_key=(batch,*path[:-1])
            with parent_at(parent_key,True) as parent:
                diag["folder"]=batch
                diag["stage"]="criar arquivo"
                fd=os.open(path[-1],os.O_CREAT|os.O_EXCL|os.O_RDWR|os.O_NOFOLLOW,0o600,dir_fd=parent)
                with ExitStack() as handles:
                    f=handles.enter_context(os.fdopen(fd,'r+b'))
                    meta=os.fstat(fd);made.append((parent_key,path[-1],meta,False))
                    diag["stage"]="validar arquivo novo"
                    if not stat.S_ISREG(meta.st_mode) or meta.st_size or meta.st_nlink!=1:raise PermissionError()
                    try:check(fd)
                    except OSError as exc:
                        if exc.errno!=errno.EXDEV or reopen is None:raise
                        diag["stage"]="reabrir arquivo externo"
                        fd=reopen(parent,path[-1],fd,meta)
                        f=handles.enter_context(os.fdopen(fd,'r+b'))
                        check(fd)
                    diag["stage"]="gravar dados"
                    h=hashlib.sha256();left=size
                    while left:
                        b=read(min(left,262144));left-=len(b);h.update(b);f.write(b)
                    diag["stage"]="sincronizar arquivo"
                    f.flush();os.fsync(fd);f.seek(0)
                    diag["stage"]="conferir leitura"
                    copy=hashlib.sha256()
                    for b in iter(lambda:f.read(262144),b''):copy.update(b)
                    if copy.digest()!=h.digest() or os.fstat(fd).st_size!=size:raise OSError()
                    check(fd)
                    if len(plan)==1:hashes[name]=h.hexdigest()
        diag["stage"]="conferir destino"
        for key,name,meta,_ in made:
            with parent_at(key) as parent:
                if not os.path.samestat(meta,os.stat(name,dir_fd=parent,follow_symlinks=False)):raise PermissionError()
        return dict(success=True,folder=batch,bytes=total,sha256=hashes)
    except BaseException:
        for key,name,meta,isdir in reversed(made):
            try:
                with parent_at(key) as parent:
                    if os.path.samestat(meta,os.stat(name,dir_fd=parent,follow_symlinks=False)):
                        (os.rmdir if isdir else os.unlink)(name,dir_fd=parent)
            except OSError:pass
        raise

def _seed_pieces(streams, piece_size, hashes, report=None):
    import hashlib
    h=hashlib.sha1()
    index=valid=used=matched=done=0
    def finish():
        nonlocal index,valid,used,matched,h
        if h.digest()==hashes[index*20:index*20+20]:
            valid+=used
            matched+=1
        index+=1
        used=0
        h=hashlib.sha1()
    for stream,size in streams:
        while size:
            b=stream.read(min(size,piece_size-used,262144))
            if not b:raise ValueError('Arquivo incompleto durante a leitura')
            h.update(b);size-=len(b);used+=len(b)
            if used==piece_size:finish()
            done+=len(b)
            if report:report(done,index,matched)
    if used:finish()
    if report:report(done,index,matched)
    if not index or len(hashes)!=20*index:raise ValueError('Quantidade de peças divergente')
    return dict(pieces=index,matched=matched,verified_bytes=valid,complete=index==matched,started=False)

def _seed_verify(tm,rid,folder,data,register=False,progress=None,check_owner=None,*,structure=False,expected=None):
    import os,re,stat
    from contextlib import ExitStack,closing
    from .filecore.services.external_root_access import _descriptor_mount_id,verify_external_file
    if not re.fullmatch('Importacao-[0-9a-f]{20}',folder):raise ValueError('Selecione uma importação')
    m=tm.inspect(data)
    if m['total']>SEED_BYTES or len(m['files'])>SEED_FILES:raise ValueError('O lote excede 200 GiB ou 5.000 arquivos')
    info=tm.BencodeReader(data).parse()[b'info']
    for name in m['files']:
        if len(tm._reuse_parts(name))>12:raise ValueError('Estrutura excede o limite')
    pieces=len(info[b'pieces'])//20
    def report(done,index,matched,phase='read'):
        if progress:progress(phase,m['total'],done,pieces,index,matched)
    report(0,0,0,'scan')
    preview=tm.reuse_preview(data,rid,'manual',folder,'parent')['preview']
    if preview['same_size_files']!=preview['file_count'] or preview['part_files']:
        raise ValueError('Confira os nomes, a estrutura e o tamanho dos arquivos.')
    with tm.root_directory(rid) as (path,root),ExitStack() as outer:
        mount=_descriptor_mount_id(root)
        def guard(fd):
            if _descriptor_mount_id(fd)!=mount:raise PermissionError()
            if rid!='torrents':verify_external_file(rid,root,fd)
            if not os.path.samestat(path.lstat(),os.fstat(root)):raise PermissionError()
        def sub(parent,name,stack):
            d=os.open(name,tm.storage.DIR_FLAGS,dir_fd=parent)
            stack.callback(os.close,d);guard(d)
            return d
        batch=sub(root,folder,outer)
        def snapshot():
            if not os.path.samestat(os.fstat(batch),(path/folder).lstat()):raise PermissionError()
            stamps={}
            seen=tm._reuse_scan(batch,m['files'],guard,stamps)
            if seen!=m['files']:raise ValueError('Os arquivos da importação mudaram.')
            return stamps
        before=snapshot()
        if structure or register:
            # This preview authorizes only a paused add. Integrity belongs to the native verifier.
            import hashlib,json
            st=os.fstat(batch)
            identity=hashlib.sha256(json.dumps([m['hash'],mount,st.st_dev,st.st_ino,before],sort_keys=True).encode()).hexdigest()
            if expected is not None and expected!=identity:raise ValueError('Importação alterada')
            if check_owner:check_owner()
            if not register:
                return dict(success=True,files=len(m['files']),total=m['total'],identity=identity)
            report(0,0,0,'final')
        else:
            def sources():
                for name,size in m['files'].items():
                    parts=name.split('/')
                    with ExitStack() as stack:
                        parent=batch
                        for part in parts[:-1]:parent=sub(parent,part,stack)
                        fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
                        stack.callback(os.close,fd)
                        def check():
                            guard(fd);s=os.fstat(fd)
                            if (not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or
                               (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)!=before[name]):
                                raise PermissionError()
                        check()
                        with os.fdopen(fd,'rb',closefd=False) as f:yield f,size
                        check()
            with closing(sources()) as src:
                report(0,0,0)
                result=_seed_pieces(src,info[b'piece length'],info[b'pieces'],report)
            report(m['total'],pieces,result['matched'],'final')
            if check_owner:check_owner()
            if snapshot()!=before:raise PermissionError()
        if register:
            def validate_source(child):
                if check_owner:check_owner()
                guard(child)
                if not os.path.samestat(os.fstat(child),os.fstat(batch)) or snapshot()!=before:
                    raise PermissionError('Importação alterada')
            return tm.add(data,rid,expected_hash=m['hash'],seed_binding=(folder,validate_source))
    return dict(success=True,files=len(m['files']),**result)

@files_bp.post('/seed-register')
@files_bp.post('/seed-verify')
def seed_verify():
    from .auth_routes import is_valid_session,validate_csrf
    from . import torrent_manager_beta as tm
    from .filecore.services.uploads import upload_slot
    if (request.headers.get('Origin')!='http://'+request.host or
        request.headers.get('X-Home-Server-Action')!='1' or not is_valid_session() or not validate_csrf()):
        return file_error('Sessão ou origem inválida',403)
    if request.mimetype!='application/octet-stream' or not 0<(request.content_length or 0)<=2097152:
        return file_error('Escolha um .torrent v1 de até 2 MiB.',400)
    request.max_content_length=2097152
    data=request.get_data(cache=False)
    if not upload_slot.acquire(blocking=False):return file_error('Outra transferência em andamento',409)
    try:
        register=request.path.endswith('/seed-register')
        if register and request.args.get('confirm')!='inplace':return file_error('Confirmação necessária',400)
        return jsonify(_seed_verify(tm,request.args.get('root',''),request.args.get('folder',''),data,register))
    except tm.ImportEntryError as exc:return file_error(str(exc)[:200],409)
    except FileExistsError:return file_error('Esse torrent já tem cadastro ou pasta reservada. Confira Torrents.',409)
    except ValueError as exc:return file_error(str(exc)[:160],400)
    except Exception:
        return file_error('Verificação interrompida. Confira o volume e o acesso aos arquivos.',409)
    finally:upload_slot.release()


_import_plans={}

def _import_remove(tm,rid,path,token,owner):
    import os,stat,time,re,secrets,hashlib
    from .filecore.services.external_root_access import verify_external_file
    from .retained_files_beta import idle
    if not isinstance(path,str) or not isinstance(rid,str):raise ValueError()
    parts=tm._reuse_parts(path)
    if len(parts)!=2 or not re.fullmatch('Importacao-[0-9a-f]{20}',parts[0]):raise ValueError()
    folder,name=parts
    if rid!='torrents':tm.external_id(rid)
    with tm.service._guard:
        idle()
        now=time.monotonic()
        for k,v in list(_import_plans.items()):
            if v[0]<=now:_import_plans.pop(k,None)
        old=None
        if token is not None:
            if not isinstance(token,str) or len(token)>100:raise ValueError()
            old=_import_plans.pop(token,None)
            if not old or old[1:4]!=(owner,rid,path):raise PermissionError()
        with tm.root_directory(rid) as (base,root):
            target=base/folder
            with tm.open_child(rid,base,root,folder,None) as d:
                def check():
                    if not os.path.samestat(os.fstat(root),base.lstat()) or not os.path.samestat(os.fstat(d),target.lstat()):
                        raise PermissionError()
                    if rid!='torrents':verify_external_file(rid,root,d)
                check()
                for f in tm._registry_dir.glob('*.json'):
                    if re.fullmatch('[0-9a-f]{40}',f.stem):
                        r=tm.load_record(f.stem)
                        if r.get('root_id','torrents')==rid and r.get('import_folder')==folder:
                            raise PermissionError()
                dest=str(target).casefold()
                for t in tm.inventory():
                    loc=t['download_dir'].casefold().rstrip('/')
                    if not loc or loc==dest or loc.startswith(dest+'/') or dest.startswith(loc+'/'):raise PermissionError()
                def fingerprint():
                    check()
                    if tm.DIRECTORY_MARKER in os.listdir(d) or name not in os.listdir(d):raise PermissionError()
                    s=os.stat(name,dir_fd=d,follow_symlinks=False)
                    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size>SEED_BYTES:raise PermissionError()
                    return (os.fstat(d).st_dev,os.fstat(d).st_ino,s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
                stamp=fingerprint()
                fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=d)
                try:
                    if rid!='torrents':verify_external_file(rid,root,fd)
                    s=os.fstat(fd)
                    if not stat.S_ISREG(s.st_mode) or (s.st_dev,s.st_ino)!=stamp[2:4]:raise PermissionError()
                    digest=hashlib.sha256()
                    remaining=stamp[4]
                    while remaining:
                        b=os.read(fd,min(remaining,262144))
                        if not b:raise PermissionError()
                        digest.update(b);remaining-=len(b)
                    if os.read(fd,1) or stamp!=fingerprint():raise PermissionError()
                    sha=digest.hexdigest()
                    if old is None:
                        if len(_import_plans)>=64:raise PermissionError()
                        key=secrets.token_hex(24)
                        _import_plans[key]=(time.monotonic()+120,owner,rid,path,stamp,sha)
                        return dict(success=True,token=key,sha256=sha,bytes=stamp[4])
                    if old[4:]!=(stamp,sha) or old[0]<=time.monotonic() or stamp!=fingerprint():raise PermissionError()
                    os.unlink(name,dir_fd=d)
                finally:os.close(fd)
                identity=os.fstat(d)
            try:
                if os.path.samestat(identity,target.lstat()) and os.path.samestat(os.fstat(root),base.lstat()):
                    os.rmdir(folder,dir_fd=root)
            except OSError:pass
    return dict(success=True,message='Arquivo selecionado excluído.')

@files_bp.post('/import-delete/<step>')
def import_delete(step):
    from .auth_routes import is_valid_session,validate_csrf
    from . import torrent_manager_beta as tm
    from .filecore.services.uploads import upload_slot
    if (request.headers.get('Origin')!='http://'+request.host or
        request.headers.get('X-Home-Server-Action')!='1' or not is_valid_session() or not validate_csrf()):
        return file_error('Sessão ou origem inválida',403)
    data=request.get_json(silent=True)
    if step not in ('prepare','execute') or not isinstance(data,dict) or (step=='execute' and not data.get('token')):
        return file_error('Confirmação necessária',400)
    if not upload_slot.acquire(blocking=False):return file_error('Outra transferência em andamento',409)
    try:
        return jsonify(_import_remove(tm,data.get('root'),data.get('path'),data['token'] if step=='execute' else None,request.headers['X-CSRF-Token']))
    except Exception:
        return file_error('Exclusão não confirmada. Confira o volume, a seleção e os vínculos com torrents. Atualize a lista.',409)
    finally:upload_slot.release()

@files_bp.post('/seed-transfer/<op>')
def seed_transfer(op):
    from .seed_transfer import transfer
    return transfer(op,_seed_write)

@files_bp.post('/seed-monitor/<op>')
def seed_monitor_route(op):
    from flask import session
    from .auth_routes import is_valid_session,validate_csrf
    from .auth_service import get_auth_generation
    from . import torrent_manager_beta as tm
    from .filecore.services.uploads import upload_slot
    from .seed_monitor import monitor,Busy,Expired
    if (request.headers.get('Origin')!='http://'+request.host or
        request.headers.get('X-Home-Server-Action')!='1' or not is_valid_session() or not validate_csrf()):
        return file_error('Entre novamente para consultar a tarefa.',403)
    owner=(session['username'].casefold(),session['auth_generation'])
    def worker(root,folder,data,register,progress):
        def guard():
            if get_auth_generation()!=owner[1]:raise PermissionError()
        try:
            guard()
            expected=None
            if register and isinstance(data,tuple):data,expected=data
            result=_seed_verify(tm,root,folder,data,register,progress,guard,structure=True,expected=expected)
            if register:
                if result.get('started') is not False or not result.get('verifying'):raise RuntimeError()
                return dict(state='registered',torrent_hash=result['hash'])
            return dict(state='ready',files=result['files'],total=result['total'],_identity=result['identity'])
        except tm.ImportEntryError as e:return dict(state='error',message=str(e)[:240])
        except PermissionError:return dict(state='error',message='Confira o acesso ao disco e aguarde outras verificações. Consulte Torrents antes de repetir.')
        except FileExistsError:return dict(state='error',message='Cadastro ou pasta já existente. Confira Torrents.')
        except ValueError:return dict(state='error',message='Confira o .torrent v1, os nomes, tamanhos e a integridade dos arquivos.')
    try:
        if op=='status':
            job=monitor.status(owner)
        elif op=='scan':
            if request.mimetype!='application/octet-stream' or not 0<(request.content_length or 0)<=2097152:
                return file_error('Escolha um .torrent v1 de até 2 MiB.',400)
            request.max_content_length=2097152
            root=request.args.get('root','')
            folder=request.args.get('folder','')
            import re
            if not re.fullmatch(r'torrents(?:-external-[A-Za-z0-9-]{1,64})?',root) or not re.fullmatch(r'Importacao-[0-9a-f]{20}',folder):
                return file_error('Destino inválido.',400)
            job=monitor.start(owner,upload_slot,worker,root,folder,request.get_data(cache=False))
        elif op=='register' and request.args.get('confirm')=='inplace':
            job=monitor.start(owner,upload_slot,worker,ticket=request.args.get('id',''))
        else:return file_error('Operação inválida.',400)
        response=jsonify(success=True,job=job)
        response.headers['Cache-Control']='no-store'
        return response
    except Busy:return file_error('Outra operação em andamento. Atualize Arquivos para consultar.',409)
    except Expired:return file_error('Verificação expirada ou substituída. Verifique novamente.',409)

