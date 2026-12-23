"""Native ReadyMedia lifecycle. C2: verified internal and external Torrents roots."""
import fcntl
import hashlib
import http.client
import json
from html import escape
import os
import signal
import socket
import subprocess
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from . import storage_access as storage
from . import media_shares_beta as shares
from .media_status_beta import parse_media_status
from .native_transmission_probe import expected_native_hash
from .network_beta18 import lan_interface

PORT = 18200
NAME = 'HomeHub: Seedbox & Stream'
INTERFACE = None
EXPECTED_SHA256 = expected_native_hash({4: "d8401d16ade621bed3f79083390ce638a8d558b0beeae7fd1b1a2c89a6b189b0", 8: "dc538f6b36d7f3f51d3eaa0814bee92220e94ea60fbc0669b361b77c9ed5860c"})
ICON_HASHES = {
    '/icons/sm.png':'b174abbd0ff9af51550e09b42e6502901b734f6872804d6372e93a2213b1788a',
    '/icons/lrg.png':'3b742ec6073f437e6341ce7194220cf5fe96164f5d71e5f724f002ae3df751cc',
    '/icons/sm.jpg':'d1a4f11d7b947b8b16f3c834060925b77b35992e34b925d8666754a96da0fd8c',
    '/icons/lrg.jpg':'b35cc699e06502c502f394c85b615e9efe6653ea77c967c5a688e3d3aab3553a',
}
_guard = threading.RLock()
_context = None
_accepting = False
_process = None
_lock_fd = None
_multicast = None
_started = None
_identity = None
_root = None
_error = None
_exit = None
_stage = 'idle'
_icons = False
_directory = None
_roots = ()
_root_records = []
_desired = False
_watcher = None
_watch_stop = threading.Event()
WATCH_INTERVAL = 3.0
_watch_error = None
_attempted_roots = None


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise PermissionError('Invalid private directory')
    return path


def atomic_text(path, text):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.media-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def identity(directory):
    path = directory / 'installation-uuid'
    if not path.exists():
        atomic_text(path, str(uuid.uuid4())+'\n')
    if path.is_symlink() or not path.is_file():
        raise PermissionError('Invalid UUID file')
    value = path.read_text(encoding='ascii').strip()
    parsed = uuid.UUID(value)
    if parsed.version != 4 or str(parsed) != value:
        raise ValueError('Invalid installation UUID')
    return value


def authorized_root(ctx):
    from .filecore.config import FILE_ROOTS
    rec = next((r for r in storage.discover(ctx) if r['id']=='internal'), None)
    if not rec or not rec['readable'] or rec['path'] is None:
        raise PermissionError('Internal storage not authorized')
    root = rec['path'] / storage.BASE_NAME / 'Torrents'
    if root != FILE_ROOTS['torrents']['path']:
        raise PermissionError('Unexpected internal root')
    with storage.open_directory(rec['path'], [storage.BASE_NAME, 'Torrents']) as fd:
        if not os.path.samestat(os.fstat(fd), root.lstat()):
            raise PermissionError('Root identity changed')
    return root


def inspect_roots(ctx):
    """Use the existing volume identity registry; never provision or guess a volume."""
    from .filecore.services import external_root_access as access, volume_registry
    internal = authorized_root(ctx)
    info = internal.stat()
    roots = [("torrents", internal, (info.st_dev, info.st_ino))]
    records = [dict(id="torrents", name="Torrents", path=str(internal), native=True,
                    type="all", removable=False, available=True, external=False)]
    for rec in sorted(storage.discover(ctx), key=lambda item: item['id']):
        if rec['type'] != 'external':
            continue
        uid = rec['volume_id']
        rid = 'torrents-external-'+uid
        row = dict(id=rid, name='Torrents-Externo', path=None, native=True,
                   type='all', removable=False, available=False, external=True)
        try:
            value = volume_registry.get_registered_identity(uid)
            path = access.external_root_path(rid)
            with access.open_external_directory(rid, expected_volume_identity=value) as fd:
                access.verify_external_directory(rid, fd)
                st = os.fstat(fd)
                if not os.path.samestat(st, path.lstat()):
                    raise PermissionError('External root changed')
                mount = access._descriptor_mount_id(fd)
            roots.append((rid, path, (value, mount, st.st_dev, st.st_ino)))
            row.update(path=str(path), available=True)
        except Exception as exc:
            row['reason'] = type(exc).__name__
        records.append(row)
    present = {row["id"] for row in records}
    for row in _root_records:
        if row.get("native") and row.get("external") and row["id"] not in present:
            records.append(dict(row, path=None, available=False, reason="Volume absent"))
    extra, saved = shares.records(shares.load())
    roots.extend(extra)
    records.extend(saved)
    return tuple(roots), records


def configuration(directory, roots, value):
    paths = [path for _, path, _ in roots]
    if not paths:
        raise PermissionError('No authorized media root')
    for path in [directory, *paths]:
        if not path.is_absolute() or any(ord(c)<32 or c in ',#\\' for c in str(path)):
            raise ValueError('Invalid config path')
    return '\n'.join((f'port={PORT}', f'network_interface={INTERFACE}',
        f'friendly_name={escape(NAME)}', f'uuid={value}', 'model_name=HomeHub',
        'model_number=1.3.3', 'root_container=B', 'merge_media_dirs=no',
        *(f'media_dir={key[-1]+"," if rid.startswith("share-") and key[-1]!="all" else ""}{path}' for rid,path,key in roots), f'db_dir={directory / "db"}',
        f'log_dir={directory / "log"}', 'inotify=yes', 'notify_interval=30',
        'enable_tivo=no', 'wide_links=no', 'max_connections=10', ''))


# The SQL projection changes browsing only. Preserve the existing index and
# playback bookmarks when the RC1 configuration and storage identity match.
RC1_ENGINE = expected_native_hash({4: "6f53ccfdcd4a1e5ad117b097688780d10c768939a1d39178f06a2ddf29316bdc", 8: "6843cc69bc7c0ce486a04bb28c7bc310bc76a31d2f493983b3442e040fe1faeb"})

def index_signature(config, roots, engine=EXPECTED_SHA256):
    # A new motor, changed configuration or volume identity requires a fresh index.
    data = json.dumps([engine, config, [(rid, str(p), key) for rid,p,key in roots]], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def get(path, limit=262144):
    conn = http.client.HTTPConnection('127.0.0.1', PORT, timeout=2)
    try:
        conn.request('GET', path, headers={'Connection':'close'})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError('HTTP '+str(response.status))
        data = response.read(limit+1)
        if len(data)>limit:
            raise ValueError('Oversized media response')
        return data
    finally:
        conn.close()


def verify_description(data, value):
    doc = ET.fromstring(data)
    ns = {'u':'urn:schemas-upnp-org:device-1-0'}
    dev = doc.find('u:device', ns)
    if dev is None or dev.findtext('u:UDN', namespaces=ns) != 'uuid:'+value or dev.findtext('u:friendlyName', namespaces=ns) != NAME:
        raise RuntimeError('Unexpected DLNA identity')
    if dev.findtext('u:deviceType', namespaces=ns) != 'urn:schemas-upnp-org:device:MediaServer:1':
        raise RuntimeError('Unexpected device type')


def release_resources():
    global _lock_fd, _multicast
    try:
        if _multicast is not None and _multicast.isHeld():
            _multicast.release()
    finally:
        _multicast = None
        if _lock_fd is not None:
            os.close(_lock_fd)
            _lock_fd = None


def _stop_locked():
    global _process, _started, _exit, _stage, _icons
    proc = _process
    if proc is not None:
        if proc.poll() is None:
            # Signal only our own child, never a PID loaded from disk.
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                proc.wait(timeout=3)
        _exit = proc.returncode
        _process = None
    _started = None
    _icons = False
    release_resources()
    # A forked scanner or HTTP child may still hold the inherited lock.
    # Do not signal a stale PID or start a second daemon over its database.
    if proc is not None and _directory is not None:
        fd = os.open(_directory / 'process.lock', os.O_RDWR | os.O_NOFOLLOW)
        try:
            deadline = time.monotonic() + 3
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('DLNA child shutdown not confirmed')
                    time.sleep(.1)
        finally:
            os.close(fd)
    _stage = 'stopped'


def _start_locked(force_rebuild=False):
    global INTERFACE
    global _process, _lock_fd, _multicast, _started, _identity, _root, _error, _exit, _stage, _icons, _directory, _roots, _root_records, _attempted_roots
    if not _accepting or _context is None:
        raise RuntimeError('HomeHub encerrando')
    if _process is not None and _process.poll() is None:
        return
    _stop_locked()
    _error = None
    _exit = None
    try:
        _stage = 'configuration'
        _directory = private_dir(Path(str(_context.getFilesDir().getAbsolutePath())) / 'homehub-beta' / 'media')
        private_dir(_directory / 'db')
        private_dir(_directory / 'log')
        _lock_fd = os.open(_directory / 'process.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _identity = identity(_directory)
        roots, _root_records = inspect_roots(_context)
        _attempted_roots = roots
        INTERFACE = lan_interface(_context)
        if INTERFACE is None:
            raise RuntimeError('Interface LAN indisponivel')
        _root = roots[0][1]
        executable = Path(str(_context.getApplicationInfo().nativeLibraryDir)) / 'libminidlna_daemon.so'
        with executable.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != EXPECTED_SHA256:
                raise RuntimeError('Native media hash mismatch')
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('0.0.0.0', PORT))
        config = _directory / 'minidlna.conf'
        content = configuration(_directory, roots, _identity)
        signature = index_signature(content, roots)
        marker = _directory / 'index-signature-v2'
        previous = marker.read_text().strip() if marker.is_file() else None
        rebuild = force_rebuild or previous not in (signature, index_signature(content, roots, RC1_ENGINE))
        # Invalidate before launch so a failed launch cannot commit a stale signature.
        marker.unlink(missing_ok=True)
        atomic_text(config, content)
        _stage = 'multicast'
        wifi = _context.getSystemService('wifi')
        _multicast = wifi.createMulticastLock('HomeHub:DLNA')
        _multicast.setReferenceCounted(False)
        _multicast.acquire()
        if not _multicast.isHeld():
            raise RuntimeError('Multicast lock not acquired')
        _stage = 'launch'
        # Unique PID file: never trust or signal an old PID. Keep advisory lock inherited.
        pidfile = _directory / ('run-'+uuid.uuid4().hex+'.pid')
        env = {'PATH':'/system/bin','HOME':str(_directory),'ANDROID_ROOT':'/system','ANDROID_DATA':'/data','TMPDIR':str(_directory)}
        fd = os.open(_directory / 'daemon.log', os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as log:
            _process = subprocess.Popen([str(executable), '-S', '-R' if rebuild else '-r', '-f', str(config), '-P', str(pidfile)],
                cwd=str(_directory), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                close_fds=True, pass_fds=(_lock_fd,), start_new_session=True)
        _started = time.monotonic()
        _stage = 'readiness'
        deadline = time.monotonic()+12
        while True:
            if _process.poll() is not None:
                raise RuntimeError('MiniDLNA exited during startup')
            try:
                verify_description(get('/rootDesc.xml'), _identity)
                break
            except (OSError, http.client.HTTPException):
                if time.monotonic()>=deadline:
                    raise RuntimeError('DLNA HTTP readiness timeout')
                time.sleep(.25)
        _stage = 'icons'
        for path, expected in ICON_HASHES.items():
            if hashlib.sha256(get(path)).hexdigest() != expected:
                raise RuntimeError('DLNA icon hash mismatch')
        current, _root_records = inspect_roots(_context)
        if current != roots:
            raise RuntimeError('Media roots changed during startup')
        atomic_text(marker, signature+'\n')
        _roots = roots
        _icons = True
        _stage = 'running'
    except Exception as exc:
        failed_stage = _stage
        _error = failed_stage+': '+type(exc).__name__+': '+str(exc)[:250]
        try:
            _stop_locked()
        finally:
            _stage = 'error'
        raise


def _reconcile_locked():
    global _root_records, _watch_error, _error, _stage, INTERFACE
    if not _accepting:
        return
    try:
        roots, records = inspect_roots(_context)
        _root_records = records
    except Exception as exc:
        if not _desired:
            _root_records = [dict(row, available=False, path=None) for row in _root_records]
            return
        _stop_locked()
        _root_records = [dict(row, available=False, path=None) for row in _root_records]
        _error = 'Storage unavailable: '+type(exc).__name__
        _stage = 'error'
        return
    if not _desired:
        return
    running = _process is not None and _process.poll() is None
    interface = lan_interface(_context)
    if interface is None:
        if running: _stop_locked()
        INTERFACE = None
        _error = 'Interface LAN indisponivel'
        _stage = 'error'
        return
    if running and (roots != _roots or interface != INTERFACE):
        _stop_locked()
        _start_locked(force_rebuild=roots != _roots)
    elif not running:
        # Recover when the authorized roots or LAN interface change.
        # Do not repeatedly restart an unchanged crashing daemon.
        if interface != INTERFACE or roots != _attempted_roots or (_error or '').startswith('Storage unavailable:'):
            _start_locked(force_rebuild=roots != _attempted_roots)
    _watch_error = None


def _watch():
    global _watch_error
    while not _watch_stop.wait(WATCH_INTERVAL):
        with _guard:
            if _watch_stop.is_set() or not _accepting:
                return
            try:
                _reconcile_locked()
            except Exception as exc:
                _watch_error = type(exc).__name__+': '+str(exc)[:200]
                # A failed reconciliation must not serve an unverified index.
                try:
                    _stop_locked()
                except Exception:
                    pass


def start_runtime(ctx):
    global _context, _accepting, _desired, _watcher, _watch_error, _attempted_roots
    with _guard:
        if _watcher is not None and _watcher.is_alive():
            raise RuntimeError('Previous DLNA monitor still active')
        _context = ctx
        _watch_error = None
        _attempted_roots = None
        _accepting = True
        _desired = True
        try:
            _start_locked()
        except Exception:
            pass
        _watch_stop.clear()
        _watcher = threading.Thread(target=_watch, daemon=True, name='HomeHub-DLNA-volumes')
        _watcher.start()
        return _overview_locked()


def stop_runtime():
    global _accepting, _context, _desired, _watcher
    _watch_stop.set()
    with _guard:
        _accepting = False
        _desired = False
        try:
            _stop_locked()
        finally:
            _context = None
    worker = _watcher
    if worker is not None:
        worker.join(timeout=5)
        if worker.is_alive():
            raise RuntimeError('DLNA monitor shutdown not confirmed')
    _watcher = None


def command(action):
    global _error, _desired
    with _guard:
        if not _accepting:
            raise RuntimeError('HomeHub encerrando')
        if action == 'stop':
            _desired = False
            _stop_locked()
            _error = None
        elif action == 'start':
            _desired = True
            _start_locked()
        elif action in ('restart', 'rescan', 'rebuild'):
            _desired = True
            _stop_locked()
            _start_locked(force_rebuild=action=='rebuild')
        else:
            raise ValueError('Invalid action')
        result = _overview_locked()
        if action != 'stop' and result['service']['status'] != 'running':
            raise RuntimeError('DLNA start not confirmed')
        return result


def log_tail():
    if _directory is None:
        return None
    try:
        with (_directory / 'daemon.log').open('rb') as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 4096))
            return stream.read(4096).decode('utf-8', errors='replace')
    except OSError:
        return None


def _overview_locked():
    global _error, _stage
    running = _process is not None and _process.poll() is None
    if _process is not None and not running:
        _error = 'MiniDLNA exited: '+str(_process.returncode)
        _stop_locked()
        _stage = 'error'
    data = dict(available=False, status='unavailable' if _error or running else 'stopped', version='1.3.3' if _identity else None,
                library=None, clients=None, known_clients=None, connections_open=None,
                configuration=dict(friendly_name=NAME, network_interface=INTERFACE, inotify_enabled=True, transcoding=False,
                                   folders=[dict(row, active=running and any(rid==row['id'] for rid,_,_ in _roots)) for row in _root_records]),
                service=dict(status='running' if running else 'stopped', pid=_process.pid if running else None, port=PORT,
                             supervisor='HomeHub APK', uptime_seconds=int(time.monotonic()-_started) if running and _started else None,
                             auto_start=True, port_available=None),
                diagnostics=dict(stage=_stage, error=_error, exit_code=_exit, uuid=_identity, icons_verified=_icons,
                                 multicast_held=bool(_multicast is not None and _multicast.isHeld()), native_sha256=EXPECTED_SHA256, watch_error=_watch_error, monitor_interval_seconds=WATCH_INTERVAL, desired_running=_desired))
    if _error:
        data['diagnostics']['log_tail'] = log_tail()
    if running:
        try:
            data.update(parse_media_status(get('/').decode('utf-8', errors='replace')))
            data.update(available=True, status='online', version='1.3.3')
            data['service']['port_available'] = True
        except (OSError, ValueError, http.client.HTTPException):
            data['service']['port_available'] = False
    return data


def overview():
    with _guard:
        return _overview_locked()


def folder_management():
    with _guard:
        if not _accepting: raise RuntimeError('HomeHub encerrando')
        rows=shares.load()
        _, records=inspect_roots(_context)
        roots=[]
        for volume in storage.discover(_context):
            rid='files' if volume['type']=='internal' else 'files-external-'+volume['volume_id']
            try:
                from .filecore.services import files, external_root_access as access, volume_registry
                if rid=='files':
                    with files.open_directory(rid,''): pass
                else:
                    value=volume_registry.get_registered_identity(volume['volume_id'])
                    with access.open_external_directory(rid,expected_volume_identity=value): pass
                roots.append(dict(id=rid,name='Arquivos gerais - interno' if rid=='files' else 'Arquivos gerais - '+volume['volume_id']))
            except (OSError,ValueError,RuntimeError):
                continue
        return dict(success=True,revision=shares.revision(rows),folders=records,general_roots=roots)


def change_folders(data):
    from .filecore.services.uploads import upload_slot, UploadBusy
    # File mutations acquire the same slot before checking media protection.
    # Never wait for a transfer while holding the media lifecycle lock.
    if not upload_slot.acquire(blocking=False):
        raise UploadBusy('Existe uma operacao de arquivos em andamento')
    try:
        with _guard:
            if not _accepting: raise RuntimeError('HomeHub encerrando')
            before=shares.load()
            after=shares.new_rows(before,data)
            if after==before: return folder_management()
            # Stop old publication BEFORE releasing protection on removed paths.
            _stop_locked()
            try:
                shares.save(after)
                if _desired:
                    _start_locked(force_rebuild=True)
                    added={row["id"] for row in after}-{row["id"] for row in before}
                    if not added.issubset({rid for rid,_,_ in _roots}):
                        raise RuntimeError("Nova pasta ficou indisponivel durante a ativacao")
                else: _reconcile_locked()
            except Exception:
                # Never restore old configuration over a live, uncertain child.
                _stop_locked()
                shares.save(before)
                if _desired: _start_locked(force_rebuild=True)
                raise
            return folder_management()
    finally:
        upload_slot.release()
