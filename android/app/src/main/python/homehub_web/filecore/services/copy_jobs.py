from homehub_web.filecore.services.media_protection import (
    MediaFolderProtected,
    MediaProtectionUnavailable
)

import errno
import time
import secrets
import logging
import sqlite3

from copy import deepcopy

from threading import (
    Thread,
    Lock,
    Event
)

from homehub_web.filecore.services import files

from homehub_web.filecore.services.files import PendingUpload

from homehub_web.filecore.services.uploads import (
    UploadBusy,
    InsufficientStorage
)

from homehub_web.filecore.services.torrent_protection import (
    TorrentProtected,
    ProtectionUnavailable
)

from homehub_web.filecore.services.copy_execution import (
    execute_copy,
    CopyCancelled,
    SourceChanged,
    CopyCleanupError,
    RelocationIncomplete
)

from homehub_web.filecore.services.relocation import (
    execute_move,
    execute_rename
)


from homehub_web.filecore.services.deletion import (
    execute_delete,
    DeletionPlanChanged,
    DeletionIncomplete
)


class DeletionNotCancellable(RuntimeError):
    pass


logger = logging.getLogger(__name__)


ACTIVE_STATES = {
    "running",
    "cancelling"
}


def copy_error_info(error):

    if isinstance(error, DeletionPlanChanged):

        return (
            409,
            "Os itens foram alterados. "
            "Realize um novo planejamento."
        )

    if isinstance(error, DeletionIncomplete):

        return (
            503,
            "Exclusao parcialmente realizada. "
            "Confira os itens restantes."
        )

    if isinstance(error, DeletionNotCancellable):

        return (
            409,
            "A exclusao nao permite cancelamento"
        )

    if isinstance(error, RelocationIncomplete):

        return (
            503,
            "Destino verificado preservado. "
            "Remocao da origem nao confirmada. "
            "Confira origem e destino antes de tentar novamente."
        )

    if isinstance(error, CopyCleanupError):

        return (
            503,
            "Limpeza incompleta. "
            "O destino permanece protegido."
        )

    if isinstance(error, SourceChanged):

        return (
            409,
            "A origem ou o destino foi alterado durante a operacao"
        )

    if isinstance(error, PendingUpload):

        return (
            409,
            "Existe uma transferencia pendente neste caminho"
        )

    if isinstance(error, MediaFolderProtected):

        return (
            409,
            "A pasta esta compartilhada pelo DLNA "
            "ou contem um compartilhamento. "
            "Remova o compartilhamento antes de "
            "mover, renomear ou excluir."
        )

    if isinstance(error, MediaProtectionUnavailable):

        return (
            503,
            "Nao foi possivel verificar os "
            "compartilhamentos do DLNA. "
            "Tente novamente."
        )

    if isinstance(error, TorrentProtected):

        return (
            409,
            "O caminho esta vinculado ao Transmission"
        )

    if isinstance(error, ProtectionUnavailable):

        return (
            503,
            "Nao foi possivel verificar o Transmission"
        )

    if isinstance(error, UploadBusy):

        return (
            429,
            "Existe outra transferencia em andamento"
        )

    if isinstance(error, InsufficientStorage):

        return 507, "Espaco insuficiente"

    if isinstance(error, FileExistsError):

        return 409, "Ja existe um item no destino"

    if isinstance(error, PermissionError):

        return 403, "Operacao nao autorizada"

    if isinstance(
        error,
        (FileNotFoundError, NotADirectoryError)
    ):

        return 404, "Origem ou destino inexistente"

    if isinstance(error, ValueError):

        return 400, str(error)

    if isinstance(error, OSError):

        if error.errno in (
            errno.ENOSPC,
            errno.EDQUOT
        ):

            return 507, "Espaco insuficiente"

    if isinstance(error, sqlite3.Error):

        return 503, "Registro de transferencias indisponivel"

    return 503, "Nao foi possivel concluir a copia"


class CopyJobManager:

    def __init__(self):

        self.lock = Lock()

        self.job = None

        self.cancel_event = None

        self.started = None

        self.finished = None


    def _snapshot(self):

        if self.job is None:

            return None

        result = deepcopy(self.job)

        end = (
            self.finished
            if self.finished is not None
            else time.monotonic()
        )

        elapsed = max(
            end - self.started,
            0
        )

        copied = result["copied_bytes"]

        total = result["total_bytes"]

        speed = (
            copied / elapsed
            if elapsed > 0
            else 0
        )

        result["elapsed_seconds"] = elapsed

        result["speed_bytes_per_second"] = speed

        result["remaining_seconds"] = (
            max(total - copied, 0) / speed
            if speed > 0
            and total > 0
            and result["status"] == "running"
            else None
        )

        result["percent"] = (
            min(copied / total * 100, 100)
            if total > 0
            else 0
        )

        if result["operation"] == "delete":

            removed = (
                result["deleted_files"]
                + result["deleted_directories"]
            )

            expected = (
                result["total_files"]
                + result["total_directories"]
            )

            result["percent"] = (
                min(removed / expected * 100, 100)
                if expected > 0
                else 0
            )

            result["speed_bytes_per_second"] = 0

            result["remaining_seconds"] = None

        if result["status"] == "completed":

            result["percent"] = 100

        return result


    def status(self, job_id=None):

        with self.lock:

            if job_id is not None:

                if (
                    self.job is None
                    or self.job["id"] != job_id
                ):

                    raise KeyError(job_id)

            return self._snapshot()


    def start(
        self,
        source_root,
        source_paths,
        destination_root,
        destination_path,
        *,
        operation="copy",
        new_name=None,
        confirmation_token=None,
        allow_external_delete=False,
        allow_external_copy=False,
        allow_external_relocation=False
    ):

        if operation not in (
            "copy", "move", "rename", "delete"
        ):

            raise ValueError("Operacao invalida")

        from homehub_web.filecore.services.file_operations import (
            get_operation_record
        )

        volume_records = None

        multivolume = (
            source_root not in files.FILE_ROOTS
            or destination_root != "files"
        )

        if operation == "delete":

            if (
                source_root != "files"
                or destination_root != "files"
            ):

                if not (
                    allow_external_delete is True
                    and source_root != "files"
                    and source_root == destination_root
                ):

                    raise PermissionError(
                        "Exclusao externa nao autorizada"
                    )

                get_operation_record(
                    source_root,
                    allow_external=True
                )

        else:

            if operation != "copy" and (
                source_root in files.FILE_ROOTS
                and source_root != "files"
            ):

                raise PermissionError(
                    "Movimentacao restrita "
                    "a Arquivos gerais"
                )

            if multivolume:

                if allow_external_copy is not True:

                    raise PermissionError(
                        "Copia externa nao autorizada"
                    )

                if (
                    operation != "copy"
                    and allow_external_relocation is not True
                ):

                    raise PermissionError(
                        "Movimentacao externa nao autorizada"
                    )

                source_record = (
                    get_operation_record(
                        source_root,
                        allow_external=True
                    )
                    if source_root not in files.FILE_ROOTS
                    else None
                )

                destination_record = (
                    get_operation_record(
                        destination_root,
                        allow_external=True
                    )
                    if destination_root != "files"
                    else None
                )

                if (
                    source_root == destination_root
                    and source_record != destination_record
                ):

                    raise PermissionError(
                        "Identidade do volume alterada"
                    )

                volume_records = (
                    source_record,
                    destination_record
                )

        if operation == "rename" and (
            len(source_paths) != 1
            or not isinstance(new_name, str)
        ):

            raise ValueError(
                "Parametros de renomeacao invalidos"
            )

        if (
            operation == "rename"
            and volume_records is not None
        ):

            from homehub_web.filecore.services.file_operations import (
                validate_new_name
            )

            parts = files.validate_relative_path(
                source_paths[0]
            )

            validate_new_name(new_name)

            if (
                not parts
                or source_root != destination_root
                or "/".join(parts[:-1]) != destination_path
                or parts[-1].casefold() == new_name.casefold()
            ):

                raise ValueError(
                    "Renomeacao externa invalida"
                )

        if operation != "rename" and new_name is not None:

            raise ValueError("Novo nome nao permitido")

        if operation == "delete":

            if (
                not isinstance(confirmation_token, str)
                or len(confirmation_token) != 64
                or any(
                    char not in "0123456789abcdef"
                    for char in confirmation_token
                )
            ):

                raise ValueError(
                    "Identificador de planejamento invalido"
                )

            if destination_path != "":

                raise ValueError(
                    "Exclusao nao possui destino"
                )

        elif confirmation_token is not None:

            raise ValueError(
                "Identificador de exclusao nao permitido"
            )

        with self.lock:

            if (
                self.job is not None
                and self.job["status"] in ACTIVE_STATES
            ):

                raise UploadBusy(
                    "Ja existe uma copia em andamento"
                )

            job_id = secrets.token_hex(16)

            cancel_event = Event()

            self.cancel_event = cancel_event

            self.started = time.monotonic()

            self.finished = None

            self.job = {
                "id": job_id,
                "operation": operation,
                "new_name": new_name,
                "phase": "preparing",
                "status": "running",
                "source_root": source_root,
                "source_paths": list(source_paths),
                "destination_root": destination_root,
                "destination_path": destination_path,
                "copied_bytes": 0,
                "total_bytes": 0,
                "copied_files": 0,
                "total_files": 0,
                "completed_items": 0,
                "total_items": len(source_paths),
                "current_path": "",
                "message": "Preparando operacao",
                "error_code": None
            }

            if operation == "delete":

                self.job.update({
                    "deleted_files": 0,
                    "deleted_directories": 0,
                    "deleted_bytes": 0,
                    "total_directories": 0,
                    "completed_paths": []
                })

            worker = Thread(
                target=self._run,
                args=(
                    job_id,
                    source_root,
                    list(source_paths),
                    destination_root,
                    destination_path,
                    cancel_event,
                    operation,
                    new_name,
                    confirmation_token,
                    allow_external_delete,
                    volume_records
                ),
                name="ahs-copy",
                daemon=True
            )

            try:

                worker.start()

            except Exception:

                self.job["status"] = "failed"

                self.job["message"] = (
                    "Nao foi possivel iniciar a copia"
                )

                self.job["error_code"] = 503

                self.finished = time.monotonic()

                raise

            return self._snapshot()


    def _run(
        self,
        job_id,
        source_root,
        source_paths,
        destination_root,
        destination_path,
        cancel_event,
        operation,
        new_name,
        confirmation_token,
        allow_external_delete=False,
        volume_records=None
    ):

        def progress(event):

            with self.lock:

                if self.job["id"] != job_id:

                    return

                if operation == "delete":

                    self.job.update({
                        key: value
                        for key, value in event.items()
                        if key not in (
                            "success", "operation"
                        )
                    })

                    self.job["phase"] = "deleting"

                    self.job["message"] = (
                        "Excluindo arquivos e pastas"
                    )

                    return

                self.job.update(event)

                if not cancel_event.is_set():

                    messages = {
                        "copying": "Copiando arquivos",
                        "verifying": "Verificando integridade SHA-256",
                        "removing_source": "Finalizando e removendo origem",
                        "item_completed": "Item concluido"
                    }

                    self.job["message"] = messages.get(
                        event.get("phase"),
                        "Processando arquivos"
                    )

        try:

            options = {
                "on_progress": progress,
                "is_cancelled": cancel_event.is_set
            }

            if operation != "delete":

                multivolume = (
                    source_root not in files.FILE_ROOTS
                    or destination_root != "files"
                )

                if multivolume and volume_records is None:

                    raise PermissionError(
                        "Escopo multivolume ausente"
                    )

                if volume_records is not None:

                    options.update({
                        "allow_external": True,
                        "expected_records": volume_records
                    })

            if operation == "delete":

                delete_options = {}

                if source_root != "files":

                    if (
                        allow_external_delete is not True
                        or source_root != destination_root
                    ):

                        raise PermissionError(
                            "Exclusao externa nao autorizada"
                        )

                    delete_options = {
                        "root_id": source_root,
                        "allow_external": True
                    }

                execute_delete(
                    source_paths,
                    confirmation_token,
                    confirm=True,
                    on_progress=progress,
                    **delete_options
                )

            elif (
                volume_records is not None
                and operation in ("move", "rename")
            ):

                execute_copy(
                    source_root,
                    source_paths,
                    destination_root,
                    destination_path,
                    relocate=True,
                    rename_to=new_name,
                    allow_external_relocation=True,
                    **options
                )

            elif operation == "move":

                execute_move(
                    source_paths,
                    destination_path,
                    **options
                )

            elif operation == "rename":

                execute_rename(
                    source_paths[0],
                    new_name,
                    **options
                )

            else:

                execute_copy(
                    source_root,
                    source_paths,
                    destination_root,
                    destination_path,
                    **options
                )

            status = "completed"

            message = {
                "copy": "Copia concluida",
                "move": "Movimentacao concluida",
                "rename": "Renomeacao concluida",
                "delete": "Exclusao concluida"
            }[operation]

            code = None

        except CopyCancelled:

            status = "cancelled"

            message = (
                "Operacao cancelada. "
                "Itens ja concluidos foram preservados."
            )

            if volume_records is not None:

                message = (
                    "Operacao cancelada. "
                    "Itens concluidos preservados. "
                    "Confira as transferencias interrompidas."
                )

            code = None

        except Exception as error:

            if isinstance(error, DeletionIncomplete):

                progress(error.report)

            status = "failed"

            code, message = copy_error_info(error)

            if code == 503:

                logger.exception(
                    "Falha na operacao de copia"
                )

        with self.lock:

            if self.job["id"] != job_id:

                return

            self.job["status"] = status

            self.job["phase"] = status

            self.job["message"] = message

            self.job["error_code"] = code

            self.finished = time.monotonic()


    def cancel(self, job_id):

        with self.lock:

            if (
                self.job is None
                or self.job["id"] != job_id
            ):

                raise KeyError(job_id)

            if self.job["status"] in ACTIVE_STATES:

                if self.job["operation"] == "delete":

                    raise DeletionNotCancellable(
                        "Exclusao nao permite cancelamento"
                    )

                self.cancel_event.set()

                self.job["status"] = "cancelling"

                self.job["message"] = (
                    "Finalizando item atual antes de cancelar"
                    if self.job["phase"] == "removing_source"
                    else "Aguardando cancelamento e limpeza"
                )

            return self._snapshot()


copy_jobs = CopyJobManager()
