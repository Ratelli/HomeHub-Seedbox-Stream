import sys
import os
import json
import platform
import sqlite3
import threading
import tempfile
import fcntl
import time

from pathlib import Path
from contextlib import closing
from flask import jsonify
from cheroot.wsgi import Server
from cheroot.workers.threadpool import WorkerThread

from homehub_web import create_app
from homehub_web.native_transmission_probe import check_native
from homehub_web import native_transmission_service as native_service
from homehub_web import native_media_service as media_service
from homehub_web.history_collector import HistoryCollector
from homehub_web.filecore.runtime import quiesce

_server = None
_thread = None
_collector = None
_lock = threading.Lock()

PORT = 18080


def _http_workers(server):
    # WorkerThread.server is the owning Cheroot instance (pinned 11.1.2).
    return [t for t in threading.enumerate()
            if isinstance(t, WorkerThread) and t.server is server]


def _new_http_server(app):
    server = Server(("0.0.0.0", PORT), app, numthreads=8, max=8,
                    request_queue_size=32, accepted_queue_size=32,
                    accepted_queue_timeout=1, timeout=30, shutdown_timeout=30)
    server.max_request_header_size = 64 * 1024
    # Keep existing per-route Flask and filesystem limits, not a global
    # WSGI body cap: raw file uploads may be larger than 4 GiB.
    server.max_request_body_size = 0
    return server


def _close_http_server(server):
    if server.ready:
        server.stop()
    else:
        # prepare() may fail before ready is set (e.g. port already in use).
        sock = getattr(server, "socket", None)
        if sock is not None:
            sock.close()
            server.socket = None
        if _http_workers(server):
            # No new server while a previous pool still owns live workers.
            server.requests.stop(server.shutdown_timeout)
    if _http_workers(server):
        raise RuntimeError("HTTP worker shutdown not confirmed")


def test_sqlite():
    with tempfile.TemporaryDirectory(
        dir=os.environ["HOME"]
    ) as directory:

        database = Path(directory) / "probe.db"

        with closing(sqlite3.connect(database)) as conn:
            conn.execute(
                "CREATE TABLE probe (value TEXT)"
            )
            conn.execute(
                "INSERT INTO probe VALUES (?)",
                ("HomeHub",)
            )
            conn.commit()

        with closing(sqlite3.connect(database)) as conn:
            result = conn.execute(
                "SELECT value FROM probe"
            ).fetchone()

            integrity = conn.execute(
                "PRAGMA integrity_check"
            ).fetchone()

        if result != ("HomeHub",):
            raise RuntimeError("SQLite read/write failed")

        if integrity != ("ok",):
            raise RuntimeError("SQLite integrity failed")

    return "ok"


def health():
    return jsonify({
        "application": "HomeHub",
        "environment": "Beta POC",
        "status": "ok",
        "flask": "running",
        "python": platform.python_version(),
        "architecture": platform.machine()
    })


def _wait_recovery_locks(android_context, timeout=5.0):
    # Existing start routines reacquire their own locks before launch.
    # Never unlink a lock or signal a PID from a previous process.
    private = Path(str(android_context.getFilesDir().getAbsolutePath()))
    deadline = time.monotonic() + timeout
    while True:
        held = []
        busy = False
        try:
            for name in ("transmission", "media"):
                path = private / "homehub-beta" / name / "process.lock"
                try:
                    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
                except FileNotFoundError:
                    continue
                held.append(fd)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    busy = True
                    break
        finally:
            for fd in reversed(held):
                os.close(fd)
        if not busy:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Recovery blocked: previous native process still holds a lock")
        time.sleep(min(0.2, remaining))


def _media_ready(result):
    return (result.get("available") is True
            and result.get("service", {}).get("status") == "running"
            and result.get("diagnostics", {}).get("icons_verified") is True)


def start_server(android_context, recovering=False):
    global _server, _thread, _collector

    with _lock:
        if _thread is not None and _thread.is_alive():
            if _server is not None and _server.ready and _collector is not None and _collector.is_alive() and not _collector.stop_event.is_set():
                return
            raise RuntimeError("Server lifecycle inconsistent; stop before restart")
        if _server is not None or _thread is not None or _collector is not None:
            raise RuntimeError("Previous server shutdown not confirmed")

        app = create_app(android_context)
        app.add_url_rule("/health", endpoint="health", view_func=health, methods=["GET"])
        collector = HistoryCollector(app)
        collector.prepare()
        app.extensions["homehub_history"] = collector

        _collector = collector
        try:
            _server = _new_http_server(app)
            _server.prepare()
            _thread = threading.Thread(target=_server.serve, daemon=True, name="HomeHub-WSGI")
            media_result = media_service.start_runtime(android_context)
            if recovering and not _media_ready(media_result):
                raise RuntimeError("Recovery: DLNA readiness not confirmed")
            collector.start()
            _thread.start()
        except BaseException:
            _stop_locked()
            raise


def health_check(android_context, recovering=False):
    if recovering:
        _wait_recovery_locks(android_context)
    sqlite_result = test_sqlite()
    native_result = check_native(android_context)
    if native_result.get("status") == "ok":
        native_result.update(native_service.start(android_context))
    try:
        if recovering and (native_result.get("daemon_started") is not True
                           or native_result.get("status") != "ok"):
            raise RuntimeError("Recovery: Transmission startup not confirmed")
        start_server(android_context, recovering=recovering)
    except BaseException:
        try:
            media_service.stop_runtime()
        finally:
            native_service.stop()
        raise

    media_result = media_service.overview()
    if recovering and not _media_ready(media_result):
        raise RuntimeError("Recovery: DLNA no longer ready")
    return json.dumps({
        "native_transmission": native_result,
        "native_media": media_result,
        "application": "HomeHub",
        "status": "ok",
        "python_version": platform.python_version(),
        "architecture": platform.machine(),
        "platform": sys.platform,
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_read_write": sqlite_result,
        "flask": "started",
        "port": PORT,
        "endpoint": "/health"
    })


def _stop_locked():
    global _server, _thread, _collector
    quiesce()
    collector = _collector
    if collector is not None:
        collector.request_stop()
    try:
        if _server is not None:
            _close_http_server(_server)
            if _thread is not None and _thread.ident is not None:
                _thread.join(timeout=5)
                if _thread.is_alive():
                    raise RuntimeError("HTTP shutdown not confirmed")
            _server = None
            _thread = None
    finally:
        if collector is not None:
            # Do not permit a second collector if the old one is stuck.
            collector.join()
            _collector = None


def stop_server():
    with _lock:
        try:
            _stop_locked()
        finally:
            try:
                media_service.stop_runtime()
            finally:
                native_service.stop(planned=True)


class ServiceBusy(RuntimeError):
    pass


def change_web_service(app, service, action):
    # Same lifecycle lock as Android start/stop. Reject rather than queue stale requests.
    if not _lock.acquire(blocking=False):
        raise ServiceBusy("Servidor em inicializacao ou encerramento")
    try:
        if (_thread is None or not _thread.is_alive() or _collector is None
                or app.extensions.get("homehub_history") is not _collector
                or _collector.stop_event.is_set()):
            raise ServiceBusy("Servidor indisponivel")
        if service == "history" and action in ("start", "stop"):
            if not _collector.set_sampling(action == "start"):
                raise ServiceBusy("Coleta em andamento. Tente novamente.")
            return
        if service != "transmission" or action not in ("start", "stop", "restart"):
            raise ValueError("Operacao invalida")
        from homehub_web import torrent_manager_beta as manager, magnet_beta
        if not native_service._guard.acquire(blocking=False):
            raise ServiceBusy("Transmission ocupado. Tente novamente.")
        try:
            if manager.preparation_running() or magnet_beta.running():
                raise ServiceBusy("Conclua ou cancele a preparacao ou busca de magnet antes de continuar.")
            proc = native_service._process
            alive = proc is not None and proc.poll() is None
            if action == "start" and alive:
                raise ServiceBusy("Transmission ja em execucao")
            if action in ("stop", "restart") and not alive:
                raise ServiceBusy("Transmission nao esta em execucao")
            context = app.extensions["homehub_monitor"]["context"]
            if action in ("start", "restart") and check_native(context).get("status") != "ok":
                raise RuntimeError("Binario nativo nao validado")
            if action in ("stop", "restart") or proc is not None or native_service._lock_fd is not None:
                native_service.stop(planned=True)
            if action in ("start", "restart"):
                result = native_service.start(context)
                if result.get("daemon_started") is not True or not native_service.snapshot(rpc_timeout=3).get("available"):
                    raise RuntimeError("Inicializacao do Transmission nao confirmada")
        finally:
            native_service._guard.release()
    finally:
        _lock.release()


def native_controls_status():
    """In-process Android UI only; never registered as an HTTP endpoint."""
    states = dict(transmission="unknown", dlna="unknown", history="unknown")
    if not _lock.acquire(blocking=False):
        return json.dumps(states)
    try:
        if (_thread is None or not _thread.is_alive() or _collector is None
                or _collector.stop_event.is_set()):
            return json.dumps(states)
        if native_service._guard.acquire(blocking=False):
            try:
                proc = native_service._process
                if proc is None or proc.poll() is not None:
                    states["transmission"] = "stopped"
                elif native_service.snapshot(rpc_timeout=2).get("available"):
                    states["transmission"] = "running"
            except Exception:
                pass
            finally:
                native_service._guard.release()
        if media_service._guard.acquire(blocking=False):
            try:
                data = media_service.overview()
                status = data["service"]["status"]
                if status == "running" and data.get("available"):
                    states["dlna"] = "running"
                elif status == "stopped":
                    states["dlna"] = "stopped"
            except Exception:
                pass
            finally:
                media_service._guard.release()
        if _collector.is_alive():
            states["history"] = "paused" if _collector.sampling_paused else "running"
        return json.dumps(states)
    finally:
        _lock.release()


def native_controls_action(service, action):
    """Reuse the existing guarded operations, without exposing a new network API."""
    try:
        if service == "dlna" and action in ("start", "stop", "restart"):
            if not _lock.acquire(blocking=False):
                raise ServiceBusy("Servidor ocupado")
            try:
                if (_thread is None or not _thread.is_alive() or _collector is None
                        or _collector.stop_event.is_set()):
                    raise ServiceBusy("Servidor indisponivel")
                if not media_service._guard.acquire(blocking=False):
                    raise ServiceBusy("DLNA ocupado. Tente novamente.")
                try:
                    media_service.command(action)
                finally:
                    media_service._guard.release()
            finally:
                _lock.release()
        elif service in ("transmission", "history"):
            collector = _collector
            if collector is None:
                raise ServiceBusy("Servidor indisponivel")
            change_web_service(collector.app, service, action)
        else:
            raise ValueError("Operacao invalida")
        return json.dumps(dict(success=True, message="Operacao confirmada"))
    except ServiceBusy as exc:
        return json.dumps(dict(success=False, message=str(exc)))
    except Exception:
        return json.dumps(dict(success=False, message="Operacao nao confirmada. Consulte o status."))


def native_dashboard_qr(ip):
    from ipaddress import IPv4Address
    import qrcode
    address = IPv4Address(ip)
    if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
        raise ValueError("Endereco LAN indisponivel")
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=4)
    qr.add_data(f"http://{address}:{PORT}/")
    qr.make(fit=True)
    return json.dumps(qr.get_matrix())
