import platform
import time
import sqlite3

from flask import (
    Blueprint,
    jsonify,
    request,
    current_app
)

from .history_store import (
    InvalidHistoryPeriod,
    get_history,
    get_history_status
)


history_bp = Blueprint(
    "history",
    __name__,
    url_prefix="/api/history"
)


@history_bp.get("/status")
def history_status():

    try:

        collector = current_app.extensions["homehub_history"]
        result = get_history_status(collector.db_path)
        result["worker_running"] = collector.is_alive() and not collector.stop_event.is_set()
        result["sampling_paused"] = collector.sampling_paused
        result["collector_running"] = result["worker_running"] and not result["sampling_paused"]
        result["collection_recent"] = result["collection_recent"] and result["collector_running"] and not collector.last_error
        result["transmission_integration"] = "native"
        result["stability"] = collector.stability.report()
        return jsonify(result)

    except sqlite3.Error:

        current_app.logger.exception(
            "Erro ao consultar status do historico"
        )

        return jsonify({
            "available": False,
            "error": "Banco de historico indisponivel"
        }), 503

    except (OSError, ValueError):

        current_app.logger.exception(
            "Erro ao consultar configuracoes"
        )

        return jsonify({
            "available": False,
            "error": "Configuracoes indisponiveis"
        }), 503


@history_bp.get("")
def history_data():

    period = request.args.get(
        "period",
        "1h"
    )

    try:

        return jsonify(
            get_history(period, current_app.extensions["homehub_history"].db_path)
        )

    except InvalidHistoryPeriod as error:

        return jsonify({
            "available": False,
            "error": "Periodo invalido",
            "allowed_periods": error.allowed_periods
        }), 400

    except sqlite3.Error:

        current_app.logger.exception(
            "Erro ao consultar historico"
        )

        return jsonify({
            "available": False,
            "error": "Banco de historico indisponivel"
        }), 503

    except (OSError, ValueError):

        current_app.logger.exception(
            "Erro ao consultar configuracoes"
        )

        return jsonify({
            "available": False,
            "error": "Configuracoes indisponiveis"
        }), 503


@history_bp.route("/settings", methods=["GET", "POST"])
def history_settings():
    from . import history_store as store
    collector = current_app.extensions["homehub_history"]
    try:
        if request.method == "GET":
            return jsonify(success=True, settings=store.load_settings(collector.db_path),
                           intervals=store.INTERVALS, retentions=store.RETENTIONS)
        if request.headers.get("Origin") != request.host_url.rstrip("/") or request.headers.get("X-Home-Server-Action") != "1":
            return jsonify(success=False, message="Origem invalida"), 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {"interval", "retention", "expected", "confirm_reduction"} or type(data["confirm_reduction"]) is not bool:
            return jsonify(success=False, message="Preferencias invalidas"), 400
        with collector.sampling_lock:
            settings = store.save_settings(collector.db_path, data["interval"], data["retention"], data["expected"], data["confirm_reduction"])
            collector.next_sample = 0.0
            collector.next_cleanup = 0.0
        return jsonify(success=True, settings=settings)
    except ValueError as e:
        return jsonify(success=False, message=str(e)), 400
    except RuntimeError as e:
        return jsonify(success=False, message=str(e)), 409
    except (OSError, sqlite3.Error):
        current_app.logger.exception("History preferences unavailable")
        return jsonify(success=False, message="Preferencias indisponiveis"), 503


@history_bp.get("/stability")
def session_report():
    collector = current_app.extensions["homehub_history"]
    report = collector.stability.report()
    report.update(version=current_app.config["APP_VERSION"],
                  architecture=platform.machine(),
                  build=current_app.config["APP_VERSION_CODE"],
                  collector_running=collector.is_alive() and not collector.stop_event.is_set(),
                  sampling_paused=collector.sampling_paused,
                  generated_at=int(time.time()))
    response = jsonify(report)
    response.headers["Content-Disposition"] = 'attachment; filename="estabilidade-%s-%s.json"' % (report["architecture"], report["started_at"])
    return response
