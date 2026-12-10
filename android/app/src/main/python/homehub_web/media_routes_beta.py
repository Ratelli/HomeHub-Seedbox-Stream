from flask import Blueprint, jsonify, request, current_app
from . import native_media_service as media

bp = Blueprint('media_beta', __name__, url_prefix='/api/media')

@bp.get('')
def overview():
    return jsonify(media.overview())

@bp.post('/service/<action>')
def service_action(action):
    if request.headers.get('Origin') != request.host_url.rstrip('/'):
        return jsonify(success=False, message='Origem nao autorizada'), 403
    if action not in ('start','stop','restart','rescan','rebuild') or request.args or request.get_json(silent=True) != {'confirm':True}:
        return jsonify(success=False, message='Operacao invalida'), 400
    try:
        result = media.command(action)
        return jsonify(success=True, message='Operacao confirmada', media=result)
    except Exception:
        current_app.logger.exception('DLNA action failed')
        return jsonify(success=False, message='Operacao DLNA nao confirmada. Consulte o diagnostico.'), 503


@bp.route('/folders/manage', methods=['GET','POST'])
def manage_folders():
    from .filecore.services.uploads import UploadBusy
    if request.args:
        return jsonify(success=False,message='Parametros invalidos'),400
    if request.method=='POST' and (request.headers.get('Origin')!=request.host_url.rstrip('/') or request.headers.get('X-Home-Server-Action')!='1'):
        return jsonify(success=False,message='Origem nao autorizada'),403
    try:
        if request.method=='GET': return jsonify(media.folder_management())
        if not request.is_json or (request.content_length or 0)>16384:
            return jsonify(success=False,message='Solicitacao invalida'),400
        return jsonify(media.change_folders(request.get_json(silent=True)))
    except UploadBusy as exc:
        return jsonify(success=False,message=str(exc)),409
    except (ValueError,TypeError) as exc:
        return jsonify(success=False,message=str(exc)),400
    except PermissionError:
        return jsonify(success=False,message='Pasta ou volume nao autorizado'),403
    except FileNotFoundError:
        return jsonify(success=False,message='Pasta indisponivel'),404
    except Exception:
        current_app.logger.exception('Media share management failed')
        return jsonify(success=False,message='Alteracao nao confirmada. Atualize a pagina e consulte o diagnostico.'),503
