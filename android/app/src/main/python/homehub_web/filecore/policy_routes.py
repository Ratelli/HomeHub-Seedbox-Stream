from flask import Blueprint, request, jsonify, current_app
from .services.quarantine_policy import get_quarantine_policy, save_quarantine_policy, QuarantinePolicyChanged
from .services.uploads import UploadBusy
policy_bp = Blueprint("quarantine_policy", __name__)
@policy_bp.get("/api/settings/quarantine")
def policy():
    try:
        return jsonify(get_quarantine_policy())
    except Exception:
        current_app.logger.exception("Quarantine policy unavailable")
        return jsonify(success=False, message="Politica indisponivel"), 503
@policy_bp.post("/api/settings/quarantine")
def update():
    if request.headers.get("Origin") != "http://" + request.host or request.headers.get("X-Home-Server-Action") != "1":
        return jsonify(success=False, message="Origem invalida"), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"retention_days", "expected", "confirm_reduction"} or type(data["confirm_reduction"]) is not bool:
        return jsonify(success=False, message="Dados invalidos"), 400
    try:
        save_quarantine_policy(data["retention_days"], expected=data["expected"], confirm_reduction=data["confirm_reduction"])
        return jsonify(get_quarantine_policy())
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except (QuarantinePolicyChanged, UploadBusy) as exc:
        return jsonify(success=False, message=str(exc)), 409
    except Exception:
        current_app.logger.exception("Quarantine policy update failed")
        return jsonify(success=False, message="Politica indisponivel"), 503
