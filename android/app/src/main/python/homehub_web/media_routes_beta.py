from flask import Blueprint, jsonify, request, current_app
from . import native_media_service as media

bp = Blueprint('media_beta', __name__, url_prefix='/api/media')

@bp.get('')
def overview():
    return jsonify(media.overview())

@bp.post('/service/<action>')
def service_action(action):
    if request.headers.get('Origin') != request.host_url.rstrip('/') or request.headers.get('X-Home-Server-Action') != '1':
        return jsonify(success=False, message='Origem não autorizada.'), 403
    if (action not in ('start','stop','restart','rescan','rebuild') or request.args
            or not request.is_json or not 0 < (request.content_length or 0) <= 16384):
        return jsonify(success=False, message='Solicitação inválida.'), 400
    data = request.get_json(silent=True)
    if not isinstance(data,dict) or set(data) != {'confirm'} or data['confirm'] is not True:
        return jsonify(success=False, message='Operação inválida.'), 400
    try:
        result = media.command(action)
        return jsonify(success=True, message='Operação confirmada.', media=result)
    except Exception:
        current_app.logger.exception('DLNA action failed')
        return jsonify(success=False, message='Operação DLNA não confirmada. Consulte o diagnóstico.'), 503


@bp.route('/folders/manage', methods=['GET','POST'])
def manage_folders():
    from .filecore.services.uploads import UploadBusy
    if request.args:
        return jsonify(success=False,message='Parâmetros inválidos.'),400
    if request.method=='POST' and (request.headers.get('Origin')!=request.host_url.rstrip('/') or request.headers.get('X-Home-Server-Action')!='1'):
        return jsonify(success=False,message='Origem não autorizada.'),403
    try:
        if request.method in ('GET','HEAD'): return jsonify(media.folder_management())
        if not request.is_json or (request.content_length or 0)>16384:
            return jsonify(success=False,message='Solicitação inválida.'),400
        return jsonify(media.change_folders(request.get_json(silent=True)))
    except UploadBusy as exc:
        return jsonify(success=False,message=str(exc)),409
    except (ValueError,TypeError) as exc:
        return jsonify(success=False,message=str(exc)),400
    except PermissionError:
        return jsonify(success=False,message='Pasta ou volume não autorizado.'),403
    except FileNotFoundError:
        return jsonify(success=False,message='Pasta indisponível.'),404
    except Exception:
        current_app.logger.exception('Media share management failed')
        return jsonify(success=False,message='Alteração não confirmada. Atualize a página e consulte o diagnóstico.'),503
