"""Private Transmission lifecycle for POC-015-D. Restricted internal torrent operations."""
import base64
from collections import deque
import re
from .android_ca_bundle import prepare_bundle
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time

from .native_transmission_probe import EXPECTED_SHA256

RPC_PORT = 19091
PEER_PORT = 51413
VERSION = '4.1.5 (004527f8d1)'
_guard = threading.RLock()
_process = None
_lock_fd = None
_password = None
_session_id = None
_last_error = None
_location_recovery = None
_destination_events = deque(maxlen=64)

# Versioned, private preferences. All fields are explicitly allowlisted.
DEFAULT_PROFILE = {
    'peer_port': 51413, 'speed_limit_down': 4000, 'speed_limit_down_enabled': True,
    'speed_limit_up': 20000, 'speed_limit_up_enabled': True,
    'peer_limit_global': 30, 'peer_limit_per_torrent': 10,
    'port_forwarding_enabled': False, 'dht_enabled': False, 'pex_enabled': False,
    'utp_enabled': False,
}
RESERVED_PORTS = {1900, 8000, 8022, 9091, 18080, 18200, 19091, 19092, 51414}
_profile_path = None
_active_profile = None
_profile_rpc_authorization = None

def validate_profile(data):
    if not isinstance(data,dict) or set(data)!=set(DEFAULT_PROFILE):
        raise ValueError('Campos de configuracao invalidos')
    for k,v in DEFAULT_PROFILE.items():
        if type(data[k]) is not type(v):raise ValueError('Tipo invalido: '+k)
    limits={'peer_port':(1024,65535),'speed_limit_down':(1,1000000),
            'speed_limit_up':(1,1000000),'peer_limit_global':(1,200),
            'peer_limit_per_torrent':(1,50)}
    for k,(lo,hi) in limits.items():
        if not lo<=data[k]<=hi:raise ValueError('Valor fora da faixa: '+k)
    if data['peer_port'] in RESERVED_PORTS:raise ValueError('Porta reservada pelo HomeHub')
    if data['peer_limit_per_torrent']>data['peer_limit_global']:
        raise ValueError('Peers por torrent nao podem exceder o limite global')
    return dict(data)

def _read_profile():
    if _profile_path is None:raise RuntimeError('Preferencias ainda indisponiveis')
    if _profile_path.is_symlink():raise PermissionError('Arquivo de preferencias invalido')
    if not _profile_path.exists():return dict(DEFAULT_PROFILE)
    if not _profile_path.is_file() or _profile_path.stat().st_size>8192:
        raise PermissionError('Arquivo de preferencias invalido')
    stored=json.loads(_profile_path.read_text(encoding='utf-8'))
    if not isinstance(stored,dict) or set(stored)!={'schema','values'} or type(stored['schema']) is not int or stored['schema'] not in (1,2):
        raise ValueError('Formato de preferencias desconhecido')
    saved=validate_profile(stored['values'])
    # Only replace the exact old factory profile. Explicit saves use schema 2.
    if stored['schema']==1 and saved==dict(DEFAULT_PROFILE,speed_limit_up=15000,speed_limit_up_enabled=False):
        return dict(DEFAULT_PROFILE)
    return saved

def _network_profile(p):
    return {'peer_port':p['peer_port'],'peer_port_random_on_start':False,
            'port_forwarding_enabled':p['port_forwarding_enabled'],
            'dht_enabled':p['dht_enabled'],'pex_enabled':p['pex_enabled'],
            'preferred_transports':['utp','tcp'] if p['utp_enabled'] else ['tcp']}

def _activate_profile(p):
    global PEER_PORT, RESOURCE_LIMITS, TORRENT_LIMITS
    p=validate_profile(p)
    PEER_PORT=p['peer_port']
    RESOURCE_LIMITS={k:p[k] for k in ('speed_limit_down','speed_limit_down_enabled',
        'speed_limit_up','speed_limit_up_enabled','peer_limit_global','peer_limit_per_torrent')}
    RESOURCE_LIMITS.update(alt_speed_enabled=False,alt_speed_time_enabled=False)
    TORRENT_LIMITS={'peer_limit':p['peer_limit_per_torrent'],'honors_session_limits':True}

def _verify_network(p):
    expected=_network_profile(p)
    actual=_rpc('session_get',{'fields':list(expected)})
    if any(type(actual.get(k)) is not type(v) or actual[k]!=v for k,v in expected.items()):
        raise RuntimeError('Session network settings not confirmed')
    return {k:actual[k] for k in expected}

def _live_profile():
    return dict(_active_profile) if _active_profile is not None and _process is not None and _process.poll() is None else None

def _profile_status(saved):
    active=_live_profile()
    return {'success':True,'saved':saved,'active':active,'defaults':dict(DEFAULT_PROFILE),
            'restart_required':active is None or saved!=active}

def profile_status():
    with _guard:return _profile_status(_read_profile())

def _check_peer_port(port):
    # The existing daemon owns its current port. Do not bind over it.
    active=_live_profile()
    if active is not None and port==active['peer_port']:return
    try:
        _port_free(port,socket.SOCK_STREAM)
        _port_free(port,socket.SOCK_DGRAM)
    except OSError as exc:
        raise ValueError('Porta TCP/UDP indisponivel; escolha outra') from exc

def _session_profile_values(p):
    p=validate_profile(p)
    return {**_network_profile(p), **{k:p[k] for k in (
        'speed_limit_down','speed_limit_down_enabled','speed_limit_up',
        'speed_limit_up_enabled','peer_limit_global','peer_limit_per_torrent')},
        'alt_speed_enabled':False,'alt_speed_time_enabled':False}


def _set_session_profile(p, previous):
    # Only this private transaction can authorize session_set. Never forward web JSON.
    global _profile_rpc_authorization
    expected=_session_profile_values(p)
    previous_values=_session_profile_values(previous)
    changes={k:v for k,v in expected.items() if v!=previous_values[k]}
    if not changes:return
    if _profile_rpc_authorization is not None:raise RuntimeError('Profile transaction already active')
    _profile_rpc_authorization=(threading.get_ident(),dict(changes))
    try:
        _rpc('session_set',changes,timeout=5)
    finally:
        _profile_rpc_authorization=None


def _confirm_live_profile(p):
    expected=_session_profile_values(p)
    for attempt in range(3):
        actual=_rpc('session_get',{'fields':list(expected)},timeout=5)
        if all(type(actual.get(k)) is type(v) and actual[k]==v for k,v in expected.items()):return
        if attempt<2:time.sleep(0.15)
    raise RuntimeError('Live profile not confirmed')


def _sync_torrent_profile(p, hashes):
    from . import torrent_manager_beta as manager
    # Reuse the existing per-hash authorization and verification. No data mutations.
    _activate_profile(p)
    rows=manager.inventory(['id','hash_string','peer_limit','honors_session_limits'])
    if {t['hash_string'] for t in rows}!=set(hashes):raise RuntimeError('Inventory changed during profile update')
    for t in rows:
        if type(t.get('peer_limit')) is not int or t['peer_limit']!=TORRENT_LIMITS['peer_limit'] or t.get('honors_session_limits') is not True:
            enforce_torrent_limits(t['hash_string'])


def save_profile(data):
    global _active_profile
    p=validate_profile(data)
    with _guard:
        from . import torrent_manager_beta as manager
        old_saved=_read_profile()
        old=_live_profile()
        if old is None:raise ValueError('Transmission indisponivel; inicie o servidor antes de aplicar')
        _check_peer_port(p['peer_port'])
        _confirm_live_profile(old)
        hashes=[t['hash_string'] for t in manager.inventory(['id','hash_string'])]
        try:
            _set_session_profile(p,old)
            _confirm_live_profile(p)
            _sync_torrent_profile(p,hashes)
            _write_json(_profile_path,{'schema':2,'values':p})
        except Exception as exc:
            record_guard('transmission_profile_apply_failed_'+type(exc).__name__)
            try:
                # The first request might have been partially applied even after a timeout.
                _set_session_profile(old,p)
                _confirm_live_profile(old)
                _sync_torrent_profile(old,hashes)
                if _read_profile()!=old_saved:
                    _write_json(_profile_path,{'schema':2,'values':old_saved})
                _active_profile=dict(old)
                record_guard('transmission_profile_rollback_confirmed')
            except Exception as rollback:
                record_guard('transmission_profile_rollback_failed_'+type(rollback).__name__)
                # Do not leave an unconfirmed live profile or bypass storage protections.
                stop()
                raise RuntimeError('Configuracao incerta; Transmission interrompido por seguranca') from rollback
            raise ValueError('Alteracao nao confirmada; configuracao anterior restaurada') from exc
        _active_profile=dict(p)
        record_guard('transmission_profile_applied_live')
        return _profile_status(p)

def suggest_peer_port():
    with _guard:
        saved=_read_profile()
        for _ in range(64):
            port=49152+secrets.randbelow(16384)
            active=_live_profile()
            if port in RESERVED_PORTS or port==saved['peer_port'] or (active and port==active['peer_port']):continue
            try:_check_peer_port(port)
            except ValueError:continue
            return {'success':True,'port':port}
        raise RuntimeError('Nenhuma porta de teste disponivel')


def _write_json(path, value):
    temp = path.with_name(path.name + '.new-' + secrets.token_hex(8))
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError('Invalid private directory')
    return path


def _rpc_impl(method, params=None, authenticated=True, *, timeout=None):
    global _session_id
    if method == 'session_set':
        if not authenticated or _profile_rpc_authorization is None or _profile_rpc_authorization!=(threading.get_ident(),params):
            raise PermissionError('Session profile update not authorized')
    elif method == 'torrent_set_location':
        if _location_recovery is None or params != _location_recovery or not authenticated:
            raise PermissionError('Location recovery not authorized')
    elif method not in {'session_get', 'session_stats', 'torrent_get', 'torrent_add', 'torrent_stop', 'torrent_start', 'torrent_verify', 'torrent_remove', 'torrent_set'}:
        raise ValueError('RPC method not allowed')
    if method == 'torrent_set':
        validate_torrent_set(params)
    if method == 'torrent_remove' and (not isinstance(params, dict) or params.get('delete_local_data') is not False):
        raise PermissionError('Local data deletion disabled')
    data = json.dumps({'jsonrpc':'2.0','method':method,'params':params or {},'id':1}).encode()
    headers = {'Content-Type':'application/json'}
    if authenticated:
        headers['Authorization'] = 'Basic ' + base64.b64encode(('homehub:' + _password).encode()).decode()
    for _ in range(3):
        if _session_id:
            headers['X-Transmission-Session-Id'] = _session_id
        conn = http.client.HTTPConnection('127.0.0.1', RPC_PORT, timeout=timeout if timeout is not None else (5 if method in {'session_get','session_stats','torrent_get'} else 15))
        try:
            conn.request('POST', '/transmission/rpc', data, headers)
            response = conn.getresponse()
            response_limit = 1048576
            # Only a single explicit torrent can request a larger detail response.
            ids = (params or {}).get('ids')
            if (method == 'torrent_get' and set((params or {}).get('fields', ())) & {'files','file_stats'}
                    and isinstance(ids,list) and len(ids)==1 and isinstance(ids[0],str)
                    and re.fullmatch('[0-9a-f]{40}',ids[0])):
                response_limit = 8*1024**2
            body = response.read(response_limit + 1)
            if response.status == 401:
                raise PermissionError('RPC authentication rejected')
            if response.status == 409:
                _session_id = response.getheader('X-Transmission-Session-Id')
                if not _session_id:
                    raise RuntimeError('RPC session header missing')
                continue
            if response.status != 200:
                raise RuntimeError('RPC HTTP '+str(response.status))
            if len(body) > response_limit:
                raise RuntimeError('RPC response invalid')
            result = json.loads(body)
            error = result.get('error') if isinstance(result, dict) else None
            if isinstance(error, dict) and type(error.get('code')) is int:
                raise RuntimeError('RPC error code '+str(error['code']))
            if not isinstance(result, dict) or result.get('id') != 1 or 'error' in result or not isinstance(result.get('result'), dict):
                raise RuntimeError('RPC payload invalid')
            return result['result']
        finally:
            conn.close()
    raise RuntimeError('RPC session negotiation failed')


def _port_free(port, kind):
    with socket.socket(socket.AF_INET, kind) as sock:
        if kind == socket.SOCK_STREAM:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('127.0.0.1' if port == RPC_PORT else '0.0.0.0', port))


def start(context):
    global _process, _lock_fd, _password, _session_id, _last_error, _ca_count, _last_stop_exit_code, _profile_path, _active_profile
    with _guard:
        from . import torrent_manager_beta as manager
        from . import magnet_beta
        if magnet_beta.running():
            return {'status':'error','daemon_started':False,'error':'Busca de magnet anterior ainda em encerramento'}
        if manager.preparation_running():
            return {'status':'error','daemon_started':False,'error':'Preparacao anterior ainda em encerramento'}
        if _process is not None or _lock_fd is not None:
            raise RuntimeError('Previous daemon lifecycle not cleared')
        _last_error = None
        _session_id = None
        _ca_count = 0
        with _rpc_events_lock:
            _rpc_events.clear()
            _rpc_failures.clear()
            _guard_events.clear()
            _destination_events.clear()
            _last_stop_exit_code = None
        stage = "configuration"
        try:
            private = Path(str(context.getFilesDir().getAbsolutePath()))
            directory = _private_dir(private / 'homehub-beta' / 'transmission')
            config = _private_dir(directory / 'config')
            downloads = _private_dir(directory / 'checkpoint-downloads')
            _lock_fd = os.open(directory / 'process.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _profile_path = directory / "preferences-beta.json"
            _active_profile = None
            profile = _read_profile()
            _activate_profile(profile)
            _port_free(RPC_PORT, socket.SOCK_STREAM)
            _port_free(PEER_PORT, socket.SOCK_STREAM)
            _port_free(PEER_PORT, socket.SOCK_DGRAM)
            executable = Path(str(context.getApplicationInfo().nativeLibraryDir)) / 'libtransmission_daemon.so'
            with executable.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != EXPECTED_SHA256:
                    raise RuntimeError('Native executable integrity failure')
            # Reapply private settings; registered torrents start paused.
            _password = secrets.token_urlsafe(48)
            _write_json(config / 'settings.json', {
                **RESOURCE_LIMITS,
                'rpc_enabled':True, 'rpc_bind_address':'127.0.0.1', 'rpc_port':RPC_PORT,
                'rpc_url':'/transmission/', 'rpc_authentication_required':True,
                'rpc_username':'homehub', 'rpc_password':_password,
                'rpc_whitelist_enabled':True, 'rpc_whitelist':'127.0.0.1',
                'rpc_host_whitelist_enabled':True, 'rpc_host_whitelist':'localhost',
                **_network_profile(profile), 'lpd_enabled':False,
                'watch_dir_enabled':False, 'start_paused':True,
                'start_added_torrents':False, 'scrape_paused_torrents_enabled':False,
                'download_dir':str(downloads), 'incomplete_dir_enabled':False,
                # Avoid synchronous preallocation on slow removable FAT storage.
                'preallocation':0, 'rename_partial_files':True,
                'utp_enabled':profile['utp_enabled'], 'tcp_enabled':True,
                'script_torrent_added_enabled':False, 'script_torrent_done_enabled':False,
                'script_torrent_done_seeding_enabled':False, 'trash_original_torrent_files':False,
                'umask':'077', 'message_level':3,
            })
            bundle, _ca_count = prepare_bundle(directory)
            env = {'CURL_CA_BUNDLE':str(bundle),'SSL_CERT_FILE':str(bundle),'PATH':'/system/bin','HOME':str(directory),'ANDROID_ROOT':'/system',
                   'ANDROID_DATA':'/data','TMPDIR':str(directory),'TR_SAVE_VERSION_FORMAT':'5',
                   'SSL_CERT_DIR':'/system/etc/security/cacerts'}
            stage = 'restart_receipts'
            manager._consume_clean(directory)
            stage = 'daemon_launch'
            # Private log, truncated per start; no passwords passed on command line.
            log_fd = os.open(directory / 'daemon.log', os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(log_fd, 'wb') as log:
                _process = subprocess.Popen([str(executable), '--foreground', '--paused', '--config-dir', str(config),
                    '--rpc-bind-address','127.0.0.1','--port',str(RPC_PORT),'--auth','--allowed','127.0.0.1',
                    '--peerport',str(PEER_PORT),
                    '--portmap' if profile['port_forwarding_enabled'] else '--no-portmap',
                    '--dht' if profile['dht_enabled'] else '--no-dht','--no-lpd','--no-watch-dir'],
                    cwd=str(directory),env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                    close_fds=True,pass_fds=(_lock_fd,))
            stage = "rpc_startup"
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if _process.poll() is not None:
                    raise RuntimeError('Daemon exited during startup')
                try:
                    info = _rpc('session_get', {'fields':['version','peer_port','download_dir','start_added_torrents','rpc_version_semver']})
                except PermissionError:
                    raise
                except (OSError, http.client.HTTPException):
                    time.sleep(0.25)
                    continue
                if (info.get('version') != VERSION or info.get('peer_port') != PEER_PORT or
                    info.get('download_dir') != str(downloads) or info.get('start_added_torrents') is not False):
                    raise RuntimeError('RPC session safety checks failed')
                try:
                    _rpc('session_get', {'fields':['version']}, authenticated=False)
                except PermissionError:
                    pass
                else:
                    raise RuntimeError('RPC allowed unauthenticated request')
                stage = "resource_limits"
                confirmed_limits = read_resource_limits()
                confirmed_network = _verify_network(profile)
                from .torrent_manager_beta import init
                # HTTP create_app initializes file_runtime only AFTER this start.
                # Configure the shared storage context before external binding recovery.
                # This does not enroll volumes, create public folders or replace identities.
                stage = "storage_context"
                from .filecore.services import storage as file_storage
                file_storage.configure(context)
                record_guard('startup_storage_context_ready')
                stage = "managed_inventory"
                torrent_count = init(context, directory)
                if _process.poll() is not None:
                    raise RuntimeError('Daemon stopped after RPC validation')
                _active_profile = dict(profile)
                record_guard('transmission_profile_confirmed')
                return {'status':'ok','daemon_started':True,'version':VERSION,'rpc_authenticated':True,
                        'rpc_bind':'127.0.0.1','rpc_port':RPC_PORT,'peer_port':PEER_PORT,'torrent_count':torrent_count,
                        'mutations_enabled':True,'system_ca_count':_ca_count,
                        'configured_preallocation':0,
                        'resource_limits':confirmed_limits, 'network_settings':confirmed_network, 'torrent_limits':dict(TORRENT_LIMITS)}
            raise RuntimeError('RPC startup timed out')
        except Exception as exc:
            record_guard("startup_failure_"+stage+"_"+type(exc).__name__)
            _last_error = type(exc).__name__ + ': ' + str(exc)[:200]
            if _password:
                _last_error = _last_error.replace(_password, '[redacted]')
            stop()
            return {'status':'error','daemon_started':False,'error':_last_error}


def stop(*, planned=False):
    global _process, _lock_fd, _password, _session_id, _last_stop_exit_code, _active_profile
    with _guard:
        from . import torrent_manager_beta as manager
        from . import magnet_beta
        magnet_beta.cancel_for_stop()
        entries={}
        if planned and _process is not None and _process.poll() is None and _active_profile is not None:
            try:entries=manager._clean_candidates()
            except Exception:record_guard('restart_receipts_unavailable')
        manager.cancel_preparation()
        if _process is not None:
            if _process.poll() is None:
                _process.terminate()
                try:
                    _process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    # This checkpoint has no active transfers. Never signal an unrelated PID.
                    _process.kill()
                    _process.wait(timeout=5)
            _last_stop_exit_code = _process.poll()
            if entries and _last_stop_exit_code==0:
                try:manager._save_clean(entries)
                except Exception:record_guard('restart_receipts_not_saved')
            record_guard("daemon_stopped")
            _process = None
        if _lock_fd is not None:
            os.close(_lock_fd)
            _lock_fd = None
        _password = None
        _session_id = None
        _active_profile = None


def snapshot(*, rpc_timeout=None):
    with _guard:
        if _process is None or _process.poll() is not None:
            return {'available':False,'status':'unavailable','integration':'daemon-checkpoint'}
        try:
            stats = _rpc('session_stats', timeout=rpc_timeout)
            def integer(obj, key):
                value = obj[key]
                if type(value) is not int or value < 0:
                    raise ValueError('Invalid statistics')
                return value
            def speed(key):
                value = integer(stats,key)
                return {'bytes_per_second':value,'kb_per_second':value/1000,'mb_per_second':value/1000000}
            totals = stats['cumulative_stats']
            up, down = integer(totals,'uploaded_bytes'), integer(totals,'downloaded_bytes')
            return {'available':True,'status':'online','integration':'daemon-checkpoint','version':VERSION,
                    'rpc_port':RPC_PORT,'peer_port':PEER_PORT,'mutations_enabled':True,
                    'upload_speed':speed('upload_speed'),'download_speed':speed('download_speed'),
                    'display_accumulated':{'uploaded':{'bytes':up,'gb':up/1e9},'downloaded':{'bytes':down,'gb':down/1e9},'ratio':up/down if down else None},
                    'torrent_count':integer(stats,'torrent_count'),'active_torrents':integer(stats,'active_torrent_count'),
                    'paused_torrents':integer(stats,'paused_torrent_count')}
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, http.client.HTTPException):
            return {'available':False,'status':'unavailable','integration':'daemon-checkpoint'}


def history_snapshot():
    # Do not queue behind a long-running torrent mutation or service shutdown.
    if not _guard.acquire(blocking=False):
        return {'available': False}
    try:
        return snapshot(rpc_timeout=2)
    finally:
        _guard.release()


_guard_events = deque(maxlen=40)
_last_stop_exit_code = None
_rpc_events = deque(maxlen=40)
_rpc_failures = deque(maxlen=20)
_rpc_events_lock = threading.Lock()
_ca_count = 0


def _rpc(method, params=None, authenticated=True, *, timeout=None):
    started = time.monotonic()
    outcome = 'ok'
    try:
        return _rpc_impl(method, params, authenticated, timeout=timeout)
    except Exception as exc:
        outcome = type(exc).__name__
        if isinstance(exc, RuntimeError):
            # Only fixed internal messages or numeric RPC codes, never raw payloads.
            text = str(exc)
            if text in ('RPC session header missing', 'RPC session negotiation failed', 'RPC response invalid', 'RPC payload invalid') or re.fullmatch(r'RPC (?:HTTP|error code) -?[0-9]+', text):
                outcome += ': ' + text
        raise
    finally:
        if authenticated:
            with _rpc_events_lock:
                event = {'method': method, 'result': outcome, 'elapsed_ms': round((time.monotonic()-started)*1000), 'at': int(time.time())}
                _rpc_events.append(event)
                if outcome != 'ok':
                    _rpc_failures.append(event)


def runtime_diagnostics():
    # Do not wait on the mutation lock: report a busy RPC independently.
    proc = _process
    with _rpc_events_lock:
        events = list(_rpc_events)
        failures = list(_rpc_failures)
        guard_events = list(_guard_events)
        destination_events = list(_destination_events)
    acquired = _guard.acquire(blocking=False)
    limits = None
    network = None
    preferences = None
    limit_check = 'busy'
    if acquired:
        try:
            limit_check = 'offline'
            try:preferences=_profile_status(_read_profile())
            except Exception:pass
            if proc is not None and proc is _process and proc.poll() is None:
                try:
                    limits = read_resource_limits()
                    network = _verify_network(_active_profile)
                    limit_check = 'ok'
                except Exception as exc:
                    limit_check = type(exc).__name__
        finally:
            _guard.release()
    return {'resource_limits': limits, 'resource_limit_check': limit_check,
            'network_settings':network,'preferences':preferences,
            'torrent_limits_expected': dict(TORRENT_LIMITS), 'daemon_alive': proc is not None and proc.poll() is None,
            'daemon_exit_code': proc.poll() if proc is not None else _last_stop_exit_code,
            'guard_events': guard_events, 'destination_events': destination_events,
            'operation_busy': not acquired,
            'system_ca_count': _ca_count,
            'configured_preallocation': 0,  # startup setting, not RPC readback
            'tls_verification_disabled': False,
            'rpc_events': events, 'rpc_failures': failures}


def record_destination(h, root_id, expected, observed, result):
    # Authenticated diagnostics only. No URLs, tracker strings or credentials.
    def safe_path(value):
        if not isinstance(value,str) or not value.startswith('/') or len(value)>1024 or any(ord(c)<32 or ord(c)==127 for c in value) or '://' in value or '?' in value:
            return '[invalid or omitted path]'
        return value
    with _rpc_events_lock:
        _destination_events.append({'at':int(time.time()),'hash':h,'root_id':root_id,
            'expected':safe_path(expected),'observed':safe_path(observed),'result':result})


def restore_startup_location(h, expected):
    # Not a public RPC or web route. Called under startup's mutation lock.
    global _location_recovery
    if not isinstance(h,str) or not re.fullmatch('[0-9a-f]{40}',h) or not isinstance(expected,str) or not expected.startswith('/') or not expected.endswith('/hh-'+h):
        from . import torrent_manager_beta as tm
        record=tm.load_record(tm.valid_hash(h))
        if 'import_folder' not in record or expected!=record['directory']:
            raise PermissionError('Invalid recovery target')
    with _guard:
        if _location_recovery is not None:raise RuntimeError('Recovery already in progress')
        _location_recovery={'ids':[h],'location':expected,'move':False}
        try:
            return _rpc('torrent_set_location',dict(_location_recovery),timeout=5)
        finally:
            _location_recovery=None


def record_guard(reason, status=None):
    with _rpc_events_lock:
        _guard_events.append({'at':int(time.time()), 'reason':reason, 'status':status})

# Conservative limits already used in HomeHub Alpha, reapplied before startup.
_activate_profile(DEFAULT_PROFILE)


def read_resource_limits():
    actual = _rpc('session_get', {'fields': list(RESOURCE_LIMITS)})
    if any(type(actual.get(k)) is not type(v) or actual[k] != v for k, v in RESOURCE_LIMITS.items()):
        raise RuntimeError('Session resource limits not confirmed')
    return {k: actual[k] for k in RESOURCE_LIMITS}


def enforce_torrent_limits(h):
    if not isinstance(h, str) or not re.fullmatch('[0-9a-f]{40}', h):
        raise ValueError('Invalid torrent hash')
    _rpc('torrent_set', {'ids': [h], **TORRENT_LIMITS})
    rows = _rpc('torrent_get', {'ids': [h], 'fields': ['hash_string', *TORRENT_LIMITS]}).get('torrents')
    if (not isinstance(rows, list) or len(rows) != 1 or rows[0].get('hash_string') != h or
            any(type(rows[0].get(k)) is not type(v) or rows[0][k] != v for k, v in TORRENT_LIMITS.items())):
        raise RuntimeError('Torrent resource limits not confirmed')
    return {k: rows[0][k] for k in TORRENT_LIMITS}


def validate_torrent_set(params):
    if (not isinstance(params, dict) or not isinstance(params.get('ids'), list)
            or len(params['ids']) != 1 or not isinstance(params['ids'][0], str)
            or not re.fullmatch('[0-9a-f]{40}', params['ids'][0])):
        raise PermissionError('Explicit torrent hash required')
    values = {k:v for k,v in params.items() if k != 'ids'}
    if set(values)==set(TORRENT_LIMITS) and all(type(values[k]) is type(v) and values[k]==v for k,v in TORRENT_LIMITS.items()):
        return
    file_keys={'files_wanted','files_unwanted','priority_low','priority_normal','priority_high'}
    if len(values)==1 and set(values)<=file_keys:
        indices=next(iter(values.values()))
        if isinstance(indices,list) and len(indices)==1 and type(indices[0]) is int and 0<=indices[0]<5000:
            return
    if set(values)=={'download_limit','download_limited','upload_limit','upload_limited'}:
        if (type(values['download_limited']) is bool and type(values['upload_limited']) is bool
                and type(values['download_limit']) is int and 1<=values['download_limit']<=1000000
                and type(values['upload_limit']) is int and 1<=values['upload_limit']<=1000000):
            return
    raise PermissionError('Torrent settings not authorized')
