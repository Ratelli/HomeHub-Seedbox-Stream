from flask import Blueprint, jsonify, request, current_app
from werkzeug.exceptions import RequestEntityTooLarge
from . import torrent_manager_beta as manager
from . import torrent_delete_beta as deletion
from . import torrent_controls_beta as controls
from . import magnet_beta as magnets
from .auth_routes import is_valid_session, validate_csrf

bp=Blueprint('torrent_beta',__name__,url_prefix='/api/transmission')

def handle(fn):
    try:return jsonify(fn())
    except RequestEntityTooLarge:return jsonify(success=False,message="Metainfo excede 2 MiB"),413
    except LookupError:return jsonify(success=False,message='Torrent nao encontrado'),404
    except FileExistsError as e:return jsonify(success=False,message=str(e)),409
    except PermissionError as e:return jsonify(success=False,message=str(e)+(' (se a exclusao ja iniciou, pode ter sido parcial; atualize o inventario)' if request.endpoint == 'torrent_beta.delete_execute' else '')),403
    except (ValueError,UnicodeError) as e:return jsonify(success=False,message=str(e)),400
    except Exception as e:
        current_app.logger.warning('Torrent API %s failed: %s', request.endpoint, type(e).__name__)
        manager.service.record_guard('api_failure_'+str(request.endpoint)+'_'+type(e).__name__)
        return jsonify(success=False,message=('Exclusao nao confirmada; pode ter sido parcial. Atualize e prepare novamente.' if request.endpoint == 'torrent_beta.delete_execute' else 'Operacao nao confirmada. Consulte o inventario antes de repetir; nenhum dado foi excluido.'), diagnostic_type=type(e).__name__),503

@bp.get('/torrents')
def torrents():return handle(lambda:{'success':True,'torrents':manager.listing(),'version':manager.service.VERSION,'peer_port':manager.service.PEER_PORT,'resource_limits':dict(manager.service.RESOURCE_LIMITS)})

@bp.post('/add/file')
def add_file():
    if request.mimetype!='application/octet-stream':return jsonify(success=False,message='Formato invalido'),415
    request.max_content_length=2*1024**2
    if set(request.args)-{'root','hash','selected','selected_bits'} or any(len(request.args.getlist(k))>1 for k in ('root','hash','selected','selected_bits')):
        return jsonify(success=False,message='Parametros invalidos'),400
    if request.headers.get('Origin')!=f'http://{request.host}':
        return jsonify(success=False,message='Origem invalida'),403
    def perform():
        raw=request.args.get('selected')
        h=request.args.get('hash')
        bits=request.args.get('selected_bits')
        if bits is not None:
            if raw is not None or not h: raise ValueError('Selecao invalida')
            selection=manager.decode_selection_bits(bits)
        elif raw is not None:
            if not h or len(raw)>2048 or any(not x.isascii() or not x.isdecimal() or len(x)>3 for x in raw.split(',')):
                raise ValueError('Selecao invalida')
            selection=[int(x) for x in raw.split(',')]
        else:selection=None
        return manager.add(request.get_data(cache=False),request.args.get('root','torrents'),selection,h)
    return handle(perform)

@bp.post('/add/preview')
def add_preview():
    if request.mimetype!='application/octet-stream':return jsonify(success=False,message='Formato invalido'),415
    request.max_content_length=2*1024**2
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    if set(request.args)-{'root'} or len(request.args.getlist('root'))>1:
        return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:{'success':True,'preview':manager.preview(request.get_data(cache=False),request.args.get('root'))})

@bp.post('/magnet/confirm')
def magnet_confirm():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'token','selected'} or not isinstance(data['selected'],list):return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:magnets.confirm(data['token'],data['selected']))

@bp.post('/add/magnet')
def add_magnet():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'magnet','root'} or not isinstance(data['root'],str):return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:magnets.begin(data['magnet'],data['root']))

@bp.get('/magnet/<token>')
def magnet_status(token):return handle(lambda:magnets.status(token))

@bp.post('/magnet/cancel')
def magnet_cancel():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'token'}:return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:magnets.cancel(data['token']))

@bp.get('/destinations')
def destinations():return handle(manager.destinations)

@bp.post('/action')
def action():
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'hash','action'}:return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:manager.action(data['hash'],data['action']))

@bp.get('/diagnostics/<h>')
def diagnostics(h):return handle(lambda:manager.diagnostics(h))


@bp.get('/runtime-diagnostics')
def runtime_diagnostics():
    return jsonify(manager.service.runtime_diagnostics())


@bp.get('/retained')
def retained():return handle(deletion.retained)

@bp.post('/delete/prepare')
def delete_prepare():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'hash'}:return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:deletion.prepare(data['hash']))

@bp.post('/delete/execute')
def delete_execute():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data) not in ({'hash','token'},{'hash','token','confirm_import'}):return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:deletion.execute(data['hash'],data['token'],confirm_import=data.get('confirm_import') is True))


@bp.get('/details/<h>/<tab>')
def details(h,tab):return handle(lambda:controls.details(h,tab))

@bp.post('/file-option')
def file_option():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'hash','index','operation'}:return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:controls.set_file(data['hash'],data['index'],data['operation']))

@bp.post('/limits')
def limits():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'hash','values'}:return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:controls.set_limits(data['hash'],data['values']))

@bp.get('/statistics')
def statistics():return handle(controls.stats)

@bp.post('/statistics/reset')
def statistics_reset():
    if request.headers.get('Origin')!=f'http://{request.host}':return jsonify(success=False,message='Origem invalida'),403
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'confirm'} or data['confirm'] is not True:return jsonify(success=False,message='Confirmacao obrigatoria'),400
    return handle(lambda:controls.stats(reset=True))


@bp.get('/preferences')
def preferences():
    if not is_valid_session():return jsonify(success=False,message='Autenticacao obrigatoria'),401
    return handle(manager.service.profile_status)

def _preference_post_allowed():
    return (is_valid_session() and validate_csrf() and request.headers.get('Origin')==f'http://{request.host}')

@bp.post('/preferences')
def preferences_save():
    if not _preference_post_allowed():return jsonify(success=False,message='Sessao ou origem invalida'),403
    request.max_content_length=4096
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or set(data)!={'values'}:return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:manager.service.save_profile(data['values']))

@bp.post('/preferences/random-port')
def preferences_random_port():
    if not _preference_post_allowed():return jsonify(success=False,message='Sessao ou origem invalida'),403
    if request.get_json(silent=True)!={}:return jsonify(success=False,message='Parametros invalidos'),400
    return handle(manager.service.suggest_peer_port)


@bp.post('/reuse/preview')
def reuse_preview():
    if not is_valid_session() or not validate_csrf() or request.headers.get('Origin')!=f'http://{request.host}':
        return jsonify(success=False,message='Sessao ou origem invalida'),403
    if request.mimetype!='application/octet-stream':return jsonify(success=False,message='Formato invalido'),415
    request.max_content_length=2*1024**2
    allowed={'root','mode','folder','layout'}
    if set(request.args)-allowed or any(len(request.args.getlist(k))>1 for k in allowed):return jsonify(success=False,message='Parametros invalidos'),400
    return handle(lambda:manager.reuse_preview(request.get_data(cache=False),request.args.get('root','torrents'),
        request.args.get('mode','retained'),request.args.get('folder',''),request.args.get('layout','parent')))


@bp.post('/reuse/retained/register')
def reuse_register_retained():
    if not is_valid_session() or not validate_csrf() or request.headers.get('Origin')!=f'http://{request.host}':
        return jsonify(success=False,message='Sessao ou origem invalida'),403
    if request.mimetype!='application/octet-stream':return jsonify(success=False,message='Formato invalido'),415
    request.max_content_length=2*1024**2
    allowed={'root','hash','confirm'}
    if set(request.args)!=allowed or any(len(request.args.getlist(k))!=1 for k in allowed) or request.args.get('confirm')!='yes':
        return jsonify(success=False,message='Confirmacao invalida'),400
    return handle(lambda:manager.reuse_register_retained(request.get_data(cache=False),request.args['root'],request.args['hash']))


@bp.get('/reuse/status/<h>')
def reuse_status(h):
    if not is_valid_session():return jsonify(success=False,message='Autenticacao obrigatoria'),401
    return handle(lambda:manager.reuse_status(h))
