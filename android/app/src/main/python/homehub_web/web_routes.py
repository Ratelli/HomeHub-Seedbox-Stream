from flask import Blueprint, render_template, jsonify, current_app, request
from .native_transmission_service import snapshot

web_bp = Blueprint("web", __name__)


@web_bp.get("/dashboard")
def dashboard():
    return render_template("dashboard.html")


@web_bp.get("/hardware")
def hardware():
    return render_template("hardware.html")


@web_bp.get("/history")
def history():
    return render_template("history.html")


@web_bp.get("/files")
def files():
    return render_template("files.html")


@web_bp.get("/torrents")
def torrents():
    return render_template("torrents_checkpoint.html", transmission=snapshot())


@web_bp.get("/api/transmission/status")
def transmission_status():
    result = snapshot()
    return jsonify(result), 200 if result.get("available") else 503


@web_bp.get("/services")
def services():
    return render_template("services_beta.html")


@web_bp.get("/settings")
def settings():
    from .network_beta18 import network_info
    from .qrcode_service import generate_qrcode
    network = network_info(current_app.extensions["homehub_monitor"]["context"])
    return render_template("settings_beta.html", network=network,
                           dashboard_qrcode=generate_qrcode(network["dashboard_url"]),
                           session_hours=8)


@web_bp.get("/contact")
def contact():
    return render_template("contact_beta.html")


@web_bp.get("/api/settings/android")
def android_settings():
    try:
        ctx = current_app.extensions["homehub_monitor"]["context"]
        enabled = bool(ctx.getSharedPreferences("homehub_settings", 0).getBoolean("boot_enabled", False))
        return jsonify(success=True, boot_enabled=enabled)
    except Exception:
        current_app.logger.exception("Android settings unavailable")
        return jsonify(success=False, message="Configuração Android indisponível"), 503

@web_bp.get("/media", endpoint="media")
def media_page():
    return render_template("media_beta.html")


@web_bp.get("/api/services/transmission")
def transmission_service_status():
    from . import native_transmission_service as native
    if not native._guard.acquire(blocking=False):
        return jsonify(state="unknown", busy=True)
    try:
        proc = native._process
        if proc is None or proc.poll() is not None:
            return jsonify(state="stopped", peer_port=native.PEER_PORT)
        data = native.snapshot(rpc_timeout=3)
        return jsonify(state="running" if data.get("available") else "unknown",
                       peer_port=native.PEER_PORT, pid=proc.pid)
    finally:
        native._guard.release()


@web_bp.post("/api/services/<service>/<action>")
def web_service_action(service, action):
    if request.headers.get("Origin") != request.host_url.rstrip("/") or request.headers.get("X-Home-Server-Action") != "1":
        return jsonify(success=False, message="Origem nao autorizada"), 403
    data = request.get_json(silent=True)
    if (request.args or not isinstance(data, dict) or set(data) != {"confirm"}
            or data["confirm"] is not True or service not in ("history", "transmission")
            or action not in ("start", "stop", "restart") or (service == "history" and action == "restart")):
        return jsonify(success=False, message="Operacao invalida"), 400
    from homehub_probe import change_web_service, ServiceBusy
    try:
        change_web_service(current_app._get_current_object(), service, action)
        return jsonify(success=True, message="Operacao confirmada")
    except ServiceBusy as exc:
        return jsonify(success=False, message=str(exc)), 409
    except Exception:
        current_app.logger.exception("Web service control failed")
        return jsonify(success=False, message="Operacao nao confirmada. Atualize o status antes de tentar novamente."), 503
