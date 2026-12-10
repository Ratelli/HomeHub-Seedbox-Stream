import os
import json
import logging
import time
import threading
from flask import jsonify, request
from homehub_web import storage_access as native
from .services import storage, transfer_registry, volume_registry, external_root_access as access
from .services.transfer_volume_schema import migrate_transfer_volume_scope
from .services.quarantine_cleanup import cleanup_expired_quarantine
from .services.quarantine_reconciliation import reconcile_quarantine
from .services.storage_provisioning import prepare_external_volume
from .services.uploads import upload_slot, UploadBusy
from .services.copy_jobs import copy_jobs, ACTIVE_STATES

_lock = threading.Condition()
_active = 0
_accepting = False
_provisioning = False

def _initialize_registry(ctx):
    storage.configure(ctx)
    transfer_registry.initialize_registry()
    transfer_registry.migrate_registry()
    with transfer_registry.database() as db:
        migrate_transfer_volume_scope(db)
    volume_registry.initialize_volume_registry()


def initialize(ctx):
    global _accepting
    with _lock:
        if _active or _provisioning:
            raise RuntimeError("Previous file requests still active")
        job = copy_jobs.status()
        if job and job["status"] in ACTIVE_STATES:
            raise RuntimeError("Previous file job still active")
        _initialize_registry(ctx)
        _accepting = True

def _prepare_report(ctx, *, offline=False):
    # Native UI only; serialize preparation against all file requests and jobs.
    global _active, _provisioning
    with _lock:
        job = copy_jobs.status()
        if (_accepting == offline or _active or _provisioning
                or (job and job["status"] in ACTIVE_STATES)):
            return {"internal_ready": False, "external_failed": 0,
                    "message": "Servidor ou operacoes de arquivos ocupados. Tente novamente."}
        _provisioning = True
        _active += 1
    try:
        if offline:
            _initialize_registry(ctx)
        else:
            storage.configure(ctx)
        results = []
        internal_ready = False
        external_failed = 0
        for record in storage.records():
            label = "Armazenamento interno" if record["type"] == "internal" else "Cartao externo (" + str(record["volume_id"]) + ")"
            try:
                if not record["writable"]:
                    raise PermissionError("Escrita nao autorizada")
                if record["type"] == "internal":
                    if not upload_slot.acquire(blocking=False):
                        raise UploadBusy("Operacao em andamento")
                    try:
                        native.prepare_at(storage.internal_base(writable=True))
                    finally:
                        upload_slot.release()
                    internal_ready = True
                    message = "Pastas preparadas"
                else:
                    uid = record["volume_id"]
                    base = storage.authorized_external_base(uid, writable=True)
                    mount = access._mounted_id(storage.PUBLIC_STORAGE_DIR / uid)
                    if not upload_slot.acquire(blocking=False):
                        raise UploadBusy("Operacao em andamento")
                    try:
                        with native.open_directory(base, []) as fd:
                            access._check_descriptor(fd, mount)
                            access._check_mount(storage.PUBLIC_STORAGE_DIR / uid, mount)
                            try:
                                os.mkdir("HomeHub-Beta", 0o700, dir_fd=fd)
                            except FileExistsError:
                                pass
                            access._check_descriptor(fd, mount)
                            access._check_mount(storage.PUBLIC_STORAGE_DIR / uid, mount)
                    finally:
                        upload_slot.release()
                    prepare_external_volume(uid, blocking=False)
                    message = "Pastas preparadas"
            except Exception as exc:
                logging.getLogger("HomeHubStorage").warning("Preparation blocked: %s: %s", record["id"], exc)
                if record["type"] == "external":
                    external_failed += 1
                message = "Indisponivel. Confira a autorizacao e a montagem do armazenamento."
            results.append(label + ": " + message)
        return {"internal_ready": internal_ready, "external_failed": external_failed,
                "message": "\n".join(results) or "Nenhum volume identificado"}
    finally:
        with _lock:
            _provisioning = False
        finish()

def prepare(ctx):
    return _prepare_report(ctx)["message"]


def prepare_native(ctx, offline):
    # Called only by the local Activity, never exposed as an HTTP route.
    return json.dumps(_prepare_report(ctx, offline=bool(offline)), ensure_ascii=False)


def finish():
    global _active
    with _lock:
        _active -= 1
        _lock.notify_all()

def install(app):
    # Auth before_app_request remains unchanged. Gate is outside Flask so it
    # counts streamed responses too, not only route execution time.
    old = app.wsgi_app
    def gated(env, start_response):
        global _active
        path = env.get("PATH_INFO", "")
        if not (path.startswith("/api/files/") or path in ("/api/settings/quarantine", "/api/media/folders/manage")):
            return old(env, start_response)
        with _lock:
            if not _accepting or _provisioning:
                start_response("503 Service Unavailable", [("Content-Type", "application/json"), ("Cache-Control", "no-store")])
                return [b'{"success":false,"message":"Servidor encerrando"}']
            _active += 1
        try:
            response = old(env, start_response)
        except BaseException:
            finish()
            raise
        # Werkzeug ClosingIterator calls close even if no bytes were consumed.
        from werkzeug.wsgi import ClosingIterator
        return ClosingIterator(response, finish)
    app.wsgi_app = gated
    @app.before_request
    def check_internal_write():
        if request.path.startswith("/api/files/") and request.method == "POST":
            # No mutation on a root without permission; original per-volume
            # checks remain in place as well. Cancellation must stay available.
            if request.is_json:
                request.max_content_length = 1024 * 1024
            if request.path.endswith("/cancel"):
                return None
            try:
                storage.internal_base(writable=True)
            except (OSError, RuntimeError):
                return jsonify(success=False, message="Autorize o armazenamento interno"), 403
    return app

def quiesce():
    global _accepting
    with _lock:
        _accepting = False
    # Do not abandon an active copy/deletion or streaming upload. The HTTP
    # request handler has an idle timeout; explicit stop waits for commit.
    while True:
        with _lock:
            job = copy_jobs.status()
            if not _active and not (job and job["status"] in ACTIVE_STATES) and not upload_slot.locked():
                return
            _lock.wait(0.25)

def maintenance(app):
    global _active
    with _lock:
        if not _accepting or _active:
            return False
        _active += 1
    try:
        reconcile_quarantine(allow_external=True)
        result = cleanup_expired_quarantine(allow_external=True)
        app.logger.info("Quarantine maintenance: %s", result.get("deleted", 0))
        return True
    except UploadBusy:
        return False
    except Exception:
        app.logger.exception("Quarantine maintenance blocked")
        return False
    finally:
        finish()
