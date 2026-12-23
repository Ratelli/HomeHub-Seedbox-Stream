"""Managed v1 torrents in isolated internal and enrolled external test roots."""
import base64
import hashlib
import http.client
import time
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
from contextlib import contextmanager
from . import native_transmission_service as service
from . import storage_access as storage
from .torrent_metainfo_beta import BencodeReader

MAX_TORRENTS = 64
MAX_FILES = 5000
METADATA_LIMIT = 2**63 - 1
RESERVE = 256*1024**2
SUMMARY = ['id','hash_string','name','status','percent_done','rate_download','rate_upload','total_size','left_until_done','error','error_string','download_dir','metadata_percent_complete']
_registry_dir = None
_context = None
# In-memory mount authorization, never persisted or automatically restored.
_active_external = {}
DIRECTORY_MARKER = '.homehub-torrent-id'


def component(raw):
    if not isinstance(raw, bytes): raise ValueError('Nome invalido')
    s=raw.decode('utf-8','strict')
    if (not s or s in ('.','..') or (s != s.rstrip() or not s.strip()) or s.endswith('.') or len(raw)>240
            or any(ord(c)<32 or ord(c)==127 or c in '/\\:*?"<>|' for c in s)):
        raise ValueError('Nome de arquivo nao suportado')
    return s


def inspect(content, limit=METADATA_LIMIT):
    reader=BencodeReader(content)
    doc=reader.parse(); info=doc.get(b'info')
    if not isinstance(info,dict) or any(k in info for k in (b'meta version',b'file tree',b'attr',b'symlink path')) or b'piece layers' in doc:
        raise ValueError('Somente metainfo v1 regular neste teste')
    name=info.get(b'name'); root=component(name)
    if info.get(b'name.utf-8',name)!=name: raise ValueError('Nomes alternativos divergentes')
    if (b'length' in info)==(b'files' in info): raise ValueError('Estrutura invalida')
    files=[]
    if b'length' in info: files=[(root,info[b'length'])]
    else:
        entries=info[b'files']
        if not isinstance(entries,list) or not 1<=len(entries)<=MAX_FILES: raise ValueError(f'Limite de {MAX_FILES} arquivos')
        for entry in entries:
            if not isinstance(entry,dict) or b'attr' in entry or b'symlink path' in entry: raise ValueError('Arquivo especial')
            p=entry.get(b'path')
            if not isinstance(p,list) or not 1<=len(p)<=63 or entry.get(b'path.utf-8',p)!=p: raise ValueError('Caminho invalido')
            files.append(('/'.join([root]+[component(x) for x in p]),entry.get(b'length')))
    nodes={}; total=0
    for path,size in files:
        if path.split('/')[0].casefold()==DIRECTORY_MARKER.casefold(): raise ValueError('Nome reservado HomeHub')
        if type(size) is not int or not 0<=size<=limit: raise ValueError('Tamanho de arquivo invalido ou acima do limite')
        total+=size
        if total>2**63-1 or len(path.encode())>4096: raise ValueError('Metainfo excede limite')
        for candidate in (path,path+'.part'):
            parts=candidate.split('/')
            for i in range(1,len(parts)+1):
                original='/'.join(parts[:i]); key=original.casefold(); kind='file' if i==len(parts) else 'dir'
                if key in nodes and (nodes[key]!=(original,kind) or kind=='file'): raise ValueError('Conflito de caminhos')
                nodes[key]=(original,kind)
    pl=info.get(b'piece length'); pieces=info.get(b'pieces')
    if not total or type(pl) is not int or not 0<pl<=2**31 or not isinstance(pieces,bytes) or len(pieces)!=20*((total+pl-1)//pl): raise ValueError('Pecas invalidas')
    start,end=reader.info_span
    return {'hash':hashlib.sha1(content[start:end]).hexdigest(),'files':dict(files),'total':total}


def valid_hash(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{40}',value): raise ValueError('Hash invalido')
    return value


def registry_path(h): return _registry_dir/(valid_hash(h)+'.json')


def bound_folder(r,h):
    if 'import_folder' not in r:return 'hh-'+valid_hash(h)
    name=r['import_folder']
    if (r.get('seed_only') is not True or r.get('reuse_pending') is not True
            or not isinstance(name,str) or not re.fullmatch('Importacao-[0-9a-f]{20}',name)):
        raise PermissionError('Vínculo de importação inválido')
    return name

def load_record(h):
    p=registry_path(h)
    if p.is_symlink() or not p.is_file(): raise PermissionError('Torrent sem vinculo autorizado')
    data=json.loads(p.read_text(encoding='utf-8'))
    if data.get('hash')!=h or not isinstance(data.get('files'),dict) or not isinstance(data.get('directory'),str): raise RuntimeError('Vinculo invalido')
    if 'reuse_pending' in data and data['reuse_pending'] is not True:
        raise PermissionError('Estado de reaproveitamento invalido')
    root_id = data.get('root_id', 'torrents')
    if root_id == 'torrents':
        if data.get('volume_identity') is not None:
            raise RuntimeError('Vinculo interno invalido')
    else:
        external_id(root_id)
        if not isinstance(data.get('volume_identity'), str):
            raise RuntimeError('Vinculo externo sem identidade')
    marker = data.get('directory_marker')
    if marker is not None and (root_id == 'torrents' or not isinstance(marker,str) or not re.fullmatch('[0-9a-f]{64}',marker)):
        raise PermissionError('Marcador de pasta invalido')
    if data.get('marker_pending') and marker is None:
        raise PermissionError('Marcador pendente invalido')
    if data['directory'] != str(expected_root(root_id) / bound_folder(data,h)):
        raise PermissionError('Destino fora da raiz Beta')
    return data


def external_id(root_id):
    if not isinstance(root_id, str):
        raise ValueError('Armazenamento invalido')
    match = re.fullmatch(r'torrents-external-([A-Za-z0-9-]{1,64})', root_id)
    if not match:
        raise ValueError('Armazenamento invalido')
    return match[1]


def expected_root(root_id):
    if root_id == 'torrents':
        from .filecore.config import FILE_ROOTS
        return FILE_ROOTS['torrents']['path']
    external_id(root_id)
    from .filecore.services.external_root_access import external_root_path
    return external_root_path(root_id)


@contextmanager
def root_directory(root_id='torrents', volume_identity=None):
    if root_id != 'torrents':
        from .filecore.services import external_root_access as access, volume_registry
        uid = external_id(root_id)
        identity = volume_registry.get_registered_identity(uid)
        if volume_identity is not None and identity != volume_identity:
            raise PermissionError('Identidade do volume divergente')
        root = expected_root(root_id)
        with access.open_external_directory(root_id, writable=True, expected_volume_identity=identity) as fd:
            if not os.path.samestat(os.fstat(fd), root.lstat()):
                raise PermissionError('Raiz externa alterada')
            yield root, fd
            if not os.path.samestat(os.fstat(fd), root.lstat()):
                raise PermissionError('Raiz externa alterada')
        return
    if volume_identity is not None:
        raise PermissionError('Identidade interna invalida')
    records=storage.discover(_context)
    rec=next((r for r in records if r['id']=='internal'),None)
    if not rec or not rec['writable'] or rec['path'] is None: raise PermissionError('Armazenamento interno nao autorizado')
    root=rec['path']/storage.BASE_NAME/'Torrents'
    if root != expected_root('torrents'): raise PermissionError('Raiz interna divergente')
    with storage.open_directory(rec['path'],[storage.BASE_NAME,'Torrents']) as fd:
        if not os.path.samestat(os.fstat(fd),root.lstat()): raise PermissionError('Raiz alterada')
        yield root,fd


@contextmanager
def open_child(root_id, root, root_fd, name, identity):
    if root_id == 'torrents':
        with storage.open_directory(root, [name]) as fd:
            yield fd
        return
    from .filecore.services import external_root_access as access
    with access.open_external_directory(root_id, name, writable=True, expected_volume_identity=identity) as fd:
        access.verify_external_file(root_id, root_fd, fd)
        yield fd
        access.verify_external_file(root_id, root_fd, fd)


def destination_file_limit(root_id):
    if root_id != 'torrents':
        external_id(root_id)
    matches = [r for r in storage.discover(_context) if storage.root_id(r, 'torrents') == root_id]
    if len(matches) != 1 or not matches[0].get('writable') or matches[0].get('path') is None:
        raise PermissionError('Armazenamento de destino indisponivel')
    return storage.file_size_limit(matches[0].get('filesystem'))


def validate_file_sizes(files, limit):
    ceiling = METADATA_LIMIT if limit is None else limit
    if type(ceiling) is not int or not 0 < ceiling <= METADATA_LIMIT:
        raise ValueError('Limite de armazenamento invalido')
    if not isinstance(files, dict) or not files:
        raise ValueError('Arquivos do torrent invalidos')
    for name, size in files.items():
        if type(size) is not int or not 0 <= size <= METADATA_LIMIT:
            raise ValueError('Tamanho de arquivo invalido')
        if size > ceiling:
            raise ValueError(f'Arquivo excede o limite do destino ({ceiling} bytes): {name[:160]}')


def destinations():
    # Expose identifiers, never raw paths or persistent identity markers.
    result = []
    for rec in storage.discover(_context):
        rid = storage.root_id(rec, 'torrents')
        available = False
        try:
            with root_directory(rid):
                available = True
        except Exception:
            pass
        result.append({'id':rid,'name':rec['name'],'available':available,
                       'test_only':rid != 'torrents','max_file_size_bytes':storage.file_size_limit(rec.get('filesystem'))})
    return {'success':True,'destinations':result}


def mount_token(root_id, fd):
    from .filecore.services import external_root_access as access
    access.verify_external_directory(root_id, fd)
    st=os.fstat(fd)
    return (access._descriptor_mount_id(fd), st.st_dev, st.st_ino)


def stop_external(h):
    _reuse_checks.pop(h,None)
    # Called under service._guard. A failed stop must not leave unverified writes running.
    try:
        service._rpc('torrent_stop', {'ids':[h]}, timeout=5)
        deadline=time.monotonic()+5
        while True:
            if find(h)['status']==0:
                _active_external.pop(h,None)
                service.record_guard('external_paused')
                return
            if time.monotonic()>=deadline:
                break
            time.sleep(.25)
    except Exception:
        pass
    service.record_guard('external_pause_unconfirmed')
    service.stop()
    _active_external.clear()
    raise RuntimeError('Pausa externa nao confirmada; daemon interrompido')


def validate_active_external_mount(h, token, r):
    # Independent of RPC: establish actual mounted-volume and directory identity.
    rid=r['root_id']
    with root_directory(rid,r['volume_identity']) as (root,fd):
        target=root/bound_folder(r,h)
        if str(target)!=r['directory']:
            raise PermissionError('Destino externo registrado divergente')
        with open_child(rid,root,fd,bound_folder(r,h),r['volume_identity']) as child:
            if mount_token(rid,child)!=token or not os.path.samestat(os.fstat(child),target.lstat()):
                raise PermissionError('Montagem ou pasta alterada')
            if r.get('directory_marker') is not None:
                read_directory_marker(child,r['directory_marker'])
            if not os.path.samestat(os.fstat(child),target.lstat()):
                raise PermissionError('Pasta externa alterada durante consulta')


def check_external_activity():
    # One bounded read-only retry, ONLY after independent mount validation.
    # Never retry a mutation or extend the grace to a confirmed mount failure.
    if not service._guard.acquire(blocking=False):
        return
    try:
        if not _active_external or service._process is None or service._process.poll() is not None:
            return
        for h, token in list(_active_external.items()):
            stage='inventory'
            try:
                try:
                    t=find(h)
                except (TimeoutError, ConnectionError, http.client.HTTPException) as exc:
                    service.record_guard('external_rpc_first_'+type(exc).__name__)
                    stage='binding_after_rpc_failure'
                    r=load_record(h)
                    stage='mount_after_rpc_failure'
                    validate_active_external_mount(h,token,r)
                    service.record_guard('external_mount_confirmed_rpc_retry')
                    stage='inventory_retry'
                    t=find(h)
                    service.record_guard('external_rpc_recovered')
                    # Even if paused, the mount must still match after the retry.
                    stage='mount_after_rpc_retry'
                    validate_active_external_mount(h,token,r)
                if t['status']==0:
                    if h in _reuse_checks:
                        try:validate_active_external_mount(h,token,load_record(h))
                        except Exception:_reuse_checks.pop(h,None)
                    continue
                stage='binding'
                r=load_record(h); rid=r['root_id']
                if t['download_dir']!=r['directory']:
                    service.record_destination(h,rid,r['directory'],t['download_dir'],'external_runtime_mismatch')
                    raise PermissionError('Destino externo divergente')
                stage='mount'
                validate_active_external_mount(h,token,r)
            except Exception as exc:
                service.record_guard('external_check_'+stage+'_'+type(exc).__name__)
                if stage in ('inventory','inventory_retry'):
                    service.record_guard('external_rpc_unavailable')
                else:
                    service.record_guard('external_storage_unavailable')
                stop_external(h)
    finally:
        service._guard.release()


def inventory(fields=SUMMARY):
    result=service._rpc('torrent_get',{'fields':fields}).get('torrents')
    if not isinstance(result,list) or len(result)>MAX_TORRENTS: raise RuntimeError('Inventario invalido')
    seen=set()
    for t in result:
        h=valid_hash(t['hash_string'])
        if h in seen or type(t['id']) is not int or t['id']<=0: raise RuntimeError('Inventario divergente')
        seen.add(h)
    return result


def find(h,fields=SUMMARY):
    if 'files' in fields or 'file_stats' in fields:
        valid_hash(h)
        matched = [t for t in inventory(['id','hash_string']) if t['hash_string']==h]
        if not matched: raise LookupError('Torrent nao encontrado')
        requested = list(dict.fromkeys([*fields, 'id', 'hash_string']))
        rows = service._rpc('torrent_get', {'ids':[h], 'fields':requested}).get('torrents')
        if (not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict)
                or rows[0].get('hash_string')!=h or type(rows[0].get('id')) is not int
                or rows[0]['id']!=matched[0]['id']):
            raise RuntimeError('Inventario divergente')
        return rows[0]
    for t in inventory(fields):
        if t['hash_string']==h:return t
    raise LookupError('Torrent nao encontrado')


def recover_startup_destination(t, r, directory):
    # Only a known, empty private fallback or a trailing slash on the exact
    # registered path may be reconciled. Never adopt a new path or move data.
    h=t['hash_string']; observed=t.get('download_dir'); expected=r['directory']
    rid=r.get('root_id','torrents'); fallback=directory/'checkpoint-downloads'
    service.record_destination(h,rid,expected,observed,'mismatch')
    try:
        if type(t.get('status')) is not int or t['status']!=0 or t.get('metadata_percent_complete')!=1:
            raise PermissionError('Recovery requires paused torrent with metadata')
        if observed==str(fallback):
            fd=os.open(fallback,storage.DIR_FLAGS)
            try:
                if not os.path.samestat(os.fstat(fd),fallback.lstat()):
                    raise PermissionError('Fallback changed')
                with os.scandir(fd) as entries:
                    if next(entries,None) is not None:
                        raise PermissionError('Private fallback not empty')
            finally:os.close(fd)
        elif observed!=expected+'/':
            raise PermissionError('Unrecognized destination mismatch')
        # Validate the original binding independently of the mismatching RPC path.
        with root_directory(rid,r.get('volume_identity')) as (root,root_fd):
            name=bound_folder(r,h); target=root/name
            if str(target)!=expected:raise PermissionError('Registered target changed')
            with open_child(rid,root,root_fd,name,r.get('volume_identity')) as child:
                st=os.fstat(child)
                if not os.path.samestat(st,target.lstat()) or not os.path.samestat(os.fstat(root_fd),root.lstat()):
                    raise PermissionError('Registered directory identity changed')
                detail=find(h,['id','hash_string','status','download_dir','metadata_percent_complete','files'])
                files=detail.get('files')
                if (detail['id']!=t['id'] or detail['status']!=0 or detail['download_dir']!=observed or detail['metadata_percent_complete']!=1 or not isinstance(files,list) or len(files)!=len(r['files']) or {f['name']:f['length'] for f in files}!=r['files']):
                    raise PermissionError('RPC metainfo or state changed')
                refresh_directory_identity(r,child,enroll=True)
                if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(root_fd),root.lstat()):
                    raise PermissionError('Destination changed before recovery')
                # One exact private RPC, no file move. Verify the returned location.
                service.restore_startup_location(h,expected)
                deadline=time.monotonic()+5
                while True:
                    fresh=find(h)
                    if fresh['id']!=t['id'] or fresh['status']!=0 or fresh['metadata_percent_complete']!=1:
                        raise PermissionError('Unexpected recovery state')
                    if fresh['download_dir']==expected:break
                    if time.monotonic()>=deadline:raise RuntimeError('Location not confirmed')
                    time.sleep(.25)
                if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(root_fd),root.lstat()):
                    raise PermissionError('Destination changed during recovery')
                validate_tree(child,r['files'],r.get('directory_marker'))
        service.record_destination(h,rid,expected,observed,'restored_without_move')
        service.record_guard('startup_destination_restored',0)
        return fresh
    except Exception as exc:
        service.record_destination(h,rid,expected,observed,'blocked_'+type(exc).__name__)
        service.record_guard('startup_destination_recovery_blocked_'+type(exc).__name__)
        raise


def init(context,directory):
    if preparation_running():raise RuntimeError("Preparacao anterior ainda em encerramento")
    _reuse_checks.clear()
    _seed_jobs.clear()
    _preparation_results.clear()
    global _registry_dir,_context
    _context=context
    _active_external.clear()
    _registry_dir=service._private_dir(directory/'managed')
    items=inventory()
    # --paused may still expose transient verification states during startup.
    # Explicitly stop non-paused torrents, then confirm the complete inventory.
    # Never adopt an unregistered torrent or a divergent path.
    for t in items:
        status = t.get('status')
        if type(status) is not int or status not in range(7):
            service.record_guard('startup_invalid_status')
            raise RuntimeError('Estado inicial invalido')
        if status != 0:
            service.record_guard('startup_pause_requested', status)
            service._rpc('torrent_stop', {'ids':[t['hash_string']]}, timeout=5)
    initial_hashes = {t['hash_string'] for t in items}
    deadline = time.monotonic() + 10
    while True:
        items = inventory()
        if {t['hash_string'] for t in items} != initial_hashes:
            service.record_guard('startup_inventory_changed')
            raise RuntimeError('Inventario inicial alterado')
        if all(type(t.get('status')) is int and t['status']==0 for t in items):
            break
        if time.monotonic() >= deadline:
            service.record_guard('startup_pause_unconfirmed')
            raise RuntimeError('Pausa inicial nao confirmada')
        time.sleep(.25)
    for t in items:
        try:
            r=load_record(t['hash_string'])
        except Exception as exc:
            service.record_guard('startup_binding_'+type(exc).__name__)
            raise
        if t['download_dir']!=r['directory']:
            service.record_guard('startup_destination_mismatch')
            recover_startup_destination(t,r,directory)
        elif r.get('root_id','torrents')!='torrents':
            # The correct RPC path alone does not establish persistent identity.
            rid=r['root_id'];h=t['hash_string']
            with root_directory(rid,r['volume_identity']) as (root,fd):
                target=root/bound_folder(r,h)
                with open_child(rid,root,fd,bound_folder(r,h),r['volume_identity']) as child:
                    detail=find(h,['id','hash_string','status','download_dir','metadata_percent_complete','files'])
                    fs=detail.get('files')
                    if detail['id']!=t['id'] or detail['status']!=0 or detail['download_dir']!=str(target) or detail['metadata_percent_complete']!=1 or not isinstance(fs,list) or len(fs)!=len(r['files']) or {f['name']:f['length'] for f in fs}!=r['files']:
                        raise PermissionError('Metadados iniciais externos divergentes')
                    if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(fd),root.lstat()):
                        raise PermissionError('Pasta externa alterada')
                    refresh_directory_identity(r,child,enroll=True)
    items=inventory()
    if {t['hash_string'] for t in items}!=initial_hashes or any(t['status']!=0 or t['download_dir']!=load_record(t['hash_string'])['directory'] for t in items):
        service.record_guard('startup_final_inventory_mismatch')
        raise RuntimeError('Inventario final divergente')
    service.record_guard('startup_inventory_paused',0)
    # All records must be known and paused before changing any limits.
    for t in items:
        service.enforce_torrent_limits(t['hash_string'])
    _queue_seeds(items)
    return len(items)


def resume_startup_pending():
    # Called by the existing five-second maintenance worker; no extra service.
    if not service._guard.acquire(blocking=False):
        return
    try:
        if service._process is None or service._process.poll() is not None:
            _seed_jobs.clear()
            return
        if preparation_running():return
        _seed_tick()
    finally:
        service._guard.release()


def check_live():
    if service._process is None or service._process.poll() is not None or _registry_dir is None: raise RuntimeError('Transmission indisponivel')


def marker_bytes(marker):
    if not isinstance(marker,str) or not re.fullmatch('[0-9a-f]{64}',marker):
        raise PermissionError('Marcador de pasta invalido')
    return (marker+'\n').encode('ascii')


def read_directory_marker(fd, marker):
    expected=marker_bytes(marker)
    child=os.open(DIRECTORY_MARKER,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    try:
        st=os.fstat(child)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size!=len(expected) or st.st_dev!=os.fstat(fd).st_dev:
            raise PermissionError('Marcador de pasta irregular')
        raw=os.read(child,len(expected)+1)
        if raw!=expected or not os.path.samestat(st,os.stat(DIRECTORY_MARKER,dir_fd=fd,follow_symlinks=False)):
            raise PermissionError('Identidade persistente da pasta divergente')
    finally:os.close(child)


def create_directory_marker(fd, marker):
    data=marker_bytes(marker)
    child=os.open(DIRECTORY_MARKER,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
    try:
        with os.fdopen(child,'wb',closefd=False) as out:
            out.write(data);out.flush();os.fsync(out.fileno())
    finally:os.close(child)
    read_directory_marker(fd,marker)
    os.fsync(fd)


def refresh_directory_identity(r, child, *, enroll=False):
    # Caller holds the current, verified root/child descriptors and has checked
    # torrent metadata if registered. No path adoption, file move or deletion.
    st=os.fstat(child); current=[st.st_dev,st.st_ino]
    prior=r.get('directory_identity')
    if not isinstance(prior,list) or len(prior)!=2 or any(type(x) is not int or x<0 for x in prior):
        raise PermissionError('Identidade registrada invalida')
    rid=r.get('root_id','torrents'); h=valid_hash(r['hash'])
    if rid=='torrents':
        if prior!=current:raise PermissionError('Identidade interna divergente')
        validate_tree(child,r['files']);return
    marker=r.get('directory_marker')
    if not enroll and (marker is None or r.get('marker_pending')):
        if prior!=current:raise PermissionError('Vinculo externo legado requer recuperacao autorizada')
        validate_tree(child,r['files']);return
    # A missing marker must never authorize a changed directory identity.
    if marker is None:
        if prior!=current:
            raise PermissionError('Identidade antiga divergente; recuperacao nao autorizada')
        validate_tree(child,r['files'])
        if any(p.split('/')[0].casefold()==DIRECTORY_MARKER.casefold() for p in r['files']):
            raise PermissionError('Nome reservado em metainfo legado')
        # Preserve the pre-migration record outside the active registry.
        backup=service._private_dir(_registry_dir.parent/'identity-recovery-backups')
        service._write_json(backup/(h+'-'+secrets.token_hex(8)+'.json'),dict(r))
        marker=secrets.token_hex(32)
        r['directory_marker']=marker;r['marker_pending']=True
        service._write_json(registry_path(h),r)
    if r.get('marker_pending'):
        if not enroll:raise PermissionError('Migracao de identidade pendente')
        try:read_directory_marker(child,marker)
        except FileNotFoundError:
            if prior!=current:
                raise PermissionError('Pasta mudou antes de concluir identidade')
            validate_tree(child,r['files'])
            create_directory_marker(child,marker)
    validate_tree(child,r['files'],marker)
    # Check current descriptor and mount at the call site before any RPC write.
    if r.get('marker_pending') or prior!=current:
        r['directory_identity']=current;r.pop('marker_pending',None)
        service._write_json(registry_path(h),r)
        service.record_guard('external_directory_identity_rebound' if prior!=current else 'external_directory_marker_enrolled')


def validate_tree(fd, files, marker=None):
    if marker is not None:
        read_directory_marker(fd,marker)
    allowed_files={p:sz for p,sz in files.items()}
    allowed_files.update({p+'.part':sz for p,sz in files.items()})
    if marker is not None:allowed_files[DIRECTORY_MARKER]=len(marker_bytes(marker))
    allowed_dirs=set()
    for p in files:
        parts=p.split('/')
        allowed_dirs.update('/'.join(parts[:i]) for i in range(1,len(parts)))
    count=0
    def walk(d,prefix):
        nonlocal count
        with os.scandir(d) as entries:
            for e in entries:
                count+=1
                if count>MAX_FILES*66: raise PermissionError('Arvore excede limite')
                p=prefix+e.name; s=e.stat(follow_symlinks=False)
                if stat.S_ISDIR(s.st_mode) and p in allowed_dirs:
                    sub=os.open(e.name,storage.DIR_FLAGS,dir_fd=d)
                    try:
                        if not os.path.samestat(s,os.fstat(sub)): raise PermissionError('Diretorio alterado')
                        walk(sub,p+'/')
                    finally:os.close(sub)
                elif stat.S_ISREG(s.st_mode) and s.st_nlink==1 and p in allowed_files and s.st_size<=allowed_files[p]:pass
                else:raise PermissionError('Arquivo inesperado, link ou tamanho invalido no destino')
    walk(fd,'')


def _pending_allocation(t,r):
    # Never give credit for unverified data or rely on percent_done. Include
    # paused downloads and unselected files so later selection remains covered.
    total=r['total']
    if type(total)!=int or total<0 or total!=sum(r['files'].values()):
        raise ValueError('Inventário de tamanhos inválido')
    valid=t.get('have_valid')
    if (t.get('download_dir')!=r['directory'] or t.get('hash_string')!=r['hash']
        or t.get('metadata_percent_complete')!=1 or t.get('total_size')!=total
        or t.get('error')!=0 or t.get('status') not in (0,3,4,5,6)
        or type(valid)!=int or not 0<=valid<=total):
        return total
    return total-valid


def capacity(fd,extra=0,root_id='torrents'):
    if type(extra)!=int or extra<0:raise ValueError('Reserva solicitada inválida')
    pending=0
    for t in inventory(SUMMARY+['have_valid']):
        r=load_record(t['hash_string'])
        if r.get('root_id','torrents')!=root_id or 'import_folder' in r:continue
        pending+=_pending_allocation(t,r)
    s=os.fstatvfs(fd)
    free=s.f_bavail*s.f_frsize
    if extra+pending+RESERVE>free:
        mib=1024**2
        raise ValueError(f'Espaço insuficiente. Livres {free/mib:.2f} MiB, pendentes {pending/mib:.2f} MiB, '
                         f'pedido {extra/mib:.2f} MiB, margem {RESERVE/mib:.0f} MiB.')


@contextmanager
def authorized(t, *, check_capacity=True, adding_seed=False, live_priority=False):
    h=t['hash_string']; r=load_record(h)
    if t['download_dir']!=r['directory'] or t['metadata_percent_complete']!=1:raise PermissionError('Destino ou metadados divergentes')
    root_id=r.get('root_id','torrents')
    with root_directory(root_id,r.get('volume_identity')) as (root,fd):
        validate_file_sizes(r['files'], destination_file_limit(root_id))
        name=bound_folder(r,h); target=root/name
        if str(target)!=r['directory']:raise PermissionError('Destino fora da raiz autorizada')
        with open_child(root_id,root,fd,name,r.get('volume_identity')) as child:
            if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(fd),root.lstat()):raise PermissionError('Diretorio alterado')
            detail=find(h,['id','hash_string','files','download_dir','status','metadata_percent_complete'])
            allowed=(0,1,2) if adding_seed else (0,)
            if live_priority:
                if adding_seed or t['status'] not in (3,4,5,6) or r.get('reuse_pending') or r.get('seed_only'):
                    raise PermissionError('Prioridade indisponível neste estado')
                allowed=(3,4,5,6)
                if root_id!='torrents' and _active_external.get(h)!=mount_token(root_id,child):
                    raise PermissionError('Vínculo externo divergente')
            if detail['id']!=t['id'] or detail['download_dir']!=str(target) or detail['metadata_percent_complete']!=1 or detail['status'] not in allowed:
                raise PermissionError('O estado do torrent mudou. Atualize a lista.')
            fs=detail['files']
            if not isinstance(fs,list) or len(fs)!=len(r['files']) or {f['name']:f['length'] for f in fs}!=r['files']:raise PermissionError('Arquivos RPC divergentes do metainfo')
            refresh_directory_identity(r,child,enroll=not live_priority)
            if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(fd),root.lstat()):raise PermissionError('Diretorio alterado')
            if check_capacity:capacity(fd,root_id=root_id)
            yield child




def confirm_new_paused(h, target, *, check_capacity=True):
    # A paused new torrent can legitimately be queued for verification (1) or
    # verifying (2). Neither is permission to start a download.
    deadline = time.monotonic() + 10.0
    last = None
    stop_sent = False
    unexpected_active = False
    for attempt in range(100):
        try:
            t = find(h)
        except (LookupError, OSError, RuntimeError, ValueError, TypeError, http.client.HTTPException):
            service.record_guard('add_inventory_unavailable')
            if time.monotonic() >= deadline:
                break
            time.sleep(.25)
            continue
        status = t.get('status')
        if type(status) is not int or status not in range(7):
            service.record_guard('add_invalid_status')
            service.stop()
            raise RuntimeError('Cadastro com estado invalido; daemon interrompido')
        if t.get('download_dir') != str(target):
            service.record_guard('add_destination_mismatch', status)
            service.stop()
            raise RuntimeError('Destino RPC divergente; daemon interrompido')
        if status != last:
            service.record_guard('add_observed_status', status)
            last = status
        if status == 0:
            # Keep the original path, inode, metadata, tree and capacity checks.
            try:
                with authorized(t, check_capacity=check_capacity):pass
            except Exception:
                service.record_guard('add_authorization_failed', status)
                raise
            service.record_guard('add_paused_validated', status)
            if unexpected_active:
                raise RuntimeError('Estado ativo inesperado; torrent pausado por seguranca')
            return t
        if status in (3, 4, 5, 6):
            unexpected_active = True
        if not stop_sent and (unexpected_active or time.monotonic() >= deadline):
            # If verification did not settle, or the torrent became active,
            # stop ONLY this hash; confirm before leaving the service online.
            service.record_guard('add_target_stop', status)
            try:
                service._rpc('torrent_stop', {'ids':[h]})
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                service.record_guard('add_target_stop_unconfirmed', status)
            stop_sent = True
            deadline = time.monotonic() + 5.0
        elif stop_sent and time.monotonic() >= deadline:
            break
        time.sleep(.25)
    service.record_guard('add_pause_unconfirmed', last)
    service.stop()
    raise RuntimeError('Nao foi possivel confirmar pausa segura; daemon interrompido')


def preview(content, root_id=None):
    m=inspect(content)
    if root_id is not None:
        with root_directory(root_id):
            validate_file_sizes(m['files'], destination_file_limit(root_id))
    return {'hash':m['hash'], 'total':m['total'], 'files':[
        {'index':i,'name':name,'length':size} for i,(name,size) in enumerate(m['files'].items())]}


def decode_selection_bits(bits):
    if (not isinstance(bits,str) or not 2<=len(bits)<=2*((MAX_FILES+7)//8)
            or len(bits)%2 or re.fullmatch('[0-9a-f]+',bits) is None):
        raise ValueError('Selecao invalida')
    packed=bytes.fromhex(bits)
    selection=[i*8+j for i,b in enumerate(packed) for j in range(8) if b & (1<<j)]
    if not selection: raise ValueError('Selecao vazia')
    return selection


def selected_indices(selection, count):
    if selection is None:return list(range(count))
    if (not isinstance(selection,list) or not 1<=len(selection)<=count
            or any(type(i) is not int or not 0<=i<count for i in selection)
            or len(set(selection))!=len(selection)):
        raise ValueError('Selecione pelo menos um arquivo; indices invalidos')
    return sorted(selection)


def confirm_selection(h, target, m, wanted, *, adding_seed=False):
    detail=find(h,['id','hash_string','status','download_dir','metadata_percent_complete','files','file_stats'])
    fs,stats=detail.get('files'),detail.get('file_stats')
    if (detail.get('status') not in ((0,1,2) if adding_seed else (0,)) or detail.get('download_dir')!=str(target)
            or detail.get('metadata_percent_complete')!=1 or not isinstance(fs,list)
            or not isinstance(stats,list) or len(fs)!=len(m['files']) or len(stats)!=len(fs)
            or [(f.get('name'),f.get('length')) for f in fs]!=list(m['files'].items())
            or any(type(s.get('wanted')) is not bool for s in stats)
            or [i for i,s in enumerate(stats) if s['wanted']]!=wanted):
        service.record_guard('add_selection_unconfirmed')
        raise RuntimeError('Selecao nao confirmada; consulte o torrent pausado em Arquivos')


def _adopt_add_check(h,target,m,wanted,validate_source):
    # A new paused torrent can already have a native verification generation.
    try:t=find(h,SUMMARY+REUSE_STATUS_FIELDS+['downloaded_ever'])
    except LookupError:return False
    proof=t.get('homehub_verify_proof')
    if (t['status'] not in (0,1,2) or type(proof)!=int or not 8<=proof<=0xffffffff
        or proof&7 not in (1,2,3,4)):return False
    with authorized(t,adding_seed=True) as child:
        r=load_record(h)
        if (not r.get('seed_only') or r['directory']!=str(target) or r['files']!=m['files']
            or t.get('downloaded_ever')!=0):raise PermissionError('Origem divergente')
        service.enforce_torrent_limits(h)
        confirm_selection(h,target,m,wanted,adding_seed=True)
        snapshot=_reuse_snapshot(t,r,child,adding_seed=True)
        validate_source(child)
        row=find(h,SUMMARY+REUSE_STATUS_FIELDS+['downloaded_ever'])
        now=row.get('homehub_verify_proof')
        if (row['id']!=t['id'] or row['status'] not in (0,1,2) or row['download_dir']!=r['directory']
            or type(now)!=int or now>>3!=proof>>3 or now&7 not in (1,2,3,4)
            or row.get('downloaded_ever')!=0):raise PermissionError('Verificação alterada')
        rid=r.get('root_id','torrents')
        if rid!='torrents':_active_external[h]=mount_token(rid,child)
        _reuse_checks[h]=(service._process,t['id'],r,snapshot,(proof>>3)*8+4,
                          time.monotonic()+_check_window(r),secrets.token_hex(16))
        return True

def add(content, root_id='torrents', selection=None, expected_hash=None, *, seed_binding=None):
    m=inspect(content); h=m['hash']
    if expected_hash is not None and expected_hash!=h:raise ValueError('Metadados alterados; consulte os arquivos novamente')
    wanted=selected_indices(selection,len(m['files']))
    unwanted=[i for i in range(len(m['files'])) if i not in wanted]
    identity=None
    if root_id!='torrents':
        from .filecore.services.volume_registry import get_registered_identity
        identity=get_registered_identity(external_id(root_id))
    with service._guard:
        check_live(); items=inventory()
        if any(t['hash_string']==h for t in items):raise FileExistsError('Torrent ja cadastrado')
        if len(items)>=MAX_TORRENTS:raise ValueError('Limite de torrents deste checkpoint')
        if registry_path(h).exists():raise FileExistsError('Vinculo anterior preservado; reutilizacao ainda bloqueada')
        with root_directory(root_id,identity) as (root,fd):
            validate_file_sizes(m['files'], destination_file_limit(root_id))
            capacity(fd,0 if seed_binding else m['total'],root_id)
            m['root_id']=root_id
            if identity is not None: m['volume_identity']=identity
            if seed_binding is None:
                name='hh-'+h
                with os.scandir(fd) as entries:
                    if any(e.name.casefold()==name for e in entries):raise FileExistsError('Destino existente')
                os.mkdir(name,0o700,dir_fd=fd)
            else:
                if selection is not None or preparation_running() or any(x['status'] in (1,2) for x in items):
                    raise PermissionError('Aguarde a verificação em andamento')
                folder,validate_source=seed_binding
                m.update(reuse_pending=True,seed_only=True,import_folder=folder)
                name=bound_folder(m,h)
                for f in _registry_dir.glob('*.json'):
                    if re.fullmatch('[0-9a-f]{40}',f.stem):
                        old=load_record(f.stem)
                        if old.get('root_id','torrents')==root_id and old.get('import_folder')==name:
                            raise FileExistsError('Importação já vinculada')
            target=root/name
            with open_child(root_id,root,fd,name,identity) as child:
                st=os.fstat(child)
                if not os.path.samestat(st,target.lstat()):raise PermissionError('Diretorio alterado')
                m['directory_identity']=[st.st_dev,st.st_ino]
                if seed_binding is not None:
                    validate_source(child)
                    validate_tree(child,m['files'])
                    _prepared_sizes(child,m['files'])
            if not os.path.samestat(os.fstat(fd),root.lstat()):raise PermissionError('Raiz alterada')
            m['directory']=str(target)
            _remember(h,m,False)
            service._write_json(registry_path(h),m)
            with open_child(root_id,root,fd,name,identity) as child:
                st=os.fstat(child)
                if [st.st_dev,st.st_ino]!=m['directory_identity'] or not os.path.samestat(st,target.lstat()):
                    raise PermissionError('Destino alterado antes do cadastro')
                if seed_binding is not None:validate_source(child)
            if seed_binding is not None:
                if load_record(h)!=m:raise PermissionError('Registro divergente')
                reg=os.open(_registry_dir,storage.DIR_FLAGS)
                try:os.fsync(reg)
                finally:os.close(reg)
            # Send the mutating request exactly once. A lost reply is not proof of failure.
            reply = None
            try:
                params={'metainfo':base64.b64encode(content).decode('ascii'),'download_dir':str(target),'paused':True}
                if unwanted:params['files_unwanted']=unwanted
                reply = service._rpc('torrent_add',params)
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                pass
            if seed_binding is not None and _adopt_add_check(h,target,m,wanted,validate_source):
                return {'success':True,'hash':h,'started':False,'verifying':True}
            t = confirm_new_paused(h, target)
            service.enforce_torrent_limits(h)
            confirm_selection(h,target,m,wanted)
            service.record_guard('add_selection_confirmed',0)
            if seed_binding is not None:
                if not _adopt_add_check(h,target,m,wanted,validate_source):action(h,'verify',initial=True)
                else:service.record_guard('verify_transmission_import')
                return {'success':True,'hash':h,'started':False,'verifying':True}
            added = reply.get('torrent_added') if isinstance(reply, dict) else None
            confirmed = isinstance(added, dict) and added.get('hash_string') == h and added.get('id') == t['id']
            return {'success':True,'hash':h,'reconciled':not confirmed,'message':'Torrent adicionado e pausado' if confirmed else 'Cadastro confirmado pelo inventario; resposta RPC inicial nao confirmada'}


# Only one external preparation at a time. The daemon guard is never held
# across bulk disk I/O. Job state is process-local; actual file sizes survive.
_preparation = None
_preparation_results = {}


def preparation_running():
    return _preparation is not None


def cancel_preparation():
    _seed_jobs.clear()
    job = _preparation
    if job is not None:
        job['cancel'].set()


def ensure_not_preparing(h):
    if _preparation is not None and _preparation['hash'] == h:
        raise ValueError('Aguarde ou cancele a preparacao do armazenamento')


def preparation_status(h):
    job = _preparation
    if job is not None and job['hash'] == h:
        return {'state':'cancelling' if job['cancel'].is_set() else 'preparing',
                'bytes':job['bytes'], 'total':job['total'], **job['counts']}
    return _preparation_results.get(h)


def _prepare_files(child, files, check, progress, limit=storage.FAT_LIMIT):
    validate_file_sizes(files, limit)
    # All paths come from the validated metainfo; never follow links or replace
    # a file. Extend only from its existing EOF, by writing actual zero bytes.
    block = bytes(1024**2)
    done = 0
    root_stat = os.fstat(child)
    for path, size in files.items():
        check()
        if type(size) is not int or not 0<=size<=METADATA_LIMIT:
            raise PermissionError('Tamanho de preparacao invalido')
        parts = path.split('/')
        if any(component(p.encode('utf-8')) != p for p in parts):
            raise PermissionError('Caminho de preparacao invalido')
        parent = os.dup(child)
        try:
            for part in parts[:-1]:
                try:
                    os.mkdir(part, 0o700, dir_fd=parent)
                except FileExistsError:
                    pass
                sub = os.open(part, storage.DIR_FLAGS, dir_fd=parent)
                try:
                    st = os.fstat(sub)
                    if st.st_dev != root_stat.st_dev or not os.path.samestat(st, os.stat(part, dir_fd=parent, follow_symlinks=False)):
                        raise PermissionError('Subdiretorio alterado')
                except BaseException:
                    os.close(sub)
                    raise
                os.close(parent)
                parent = sub
            name = parts[-1]
            present = []
            for candidate in (name, name+'.part'):
                try:
                    st = os.stat(candidate, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                present.append((candidate, st))
            if len(present)>1:
                raise PermissionError('Arquivo final e parcial coexistem')
            if present:
                actual, before = present[0]
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_dev != root_stat.st_dev or before.st_size > size:
                    raise PermissionError('Arquivo existente irregular')
                # Existing full files are not opened for writing.
                flags = os.O_RDONLY if before.st_size == size else os.O_WRONLY
                out = os.open(actual, flags|os.O_NOFOLLOW|os.O_NONBLOCK, dir_fd=parent)
            else:
                # Preserve the incomplete-file convention in production.
                actual = name+'.part' if size else name
                before = None
                out = os.open(actual, os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_NONBLOCK, 0o600, dir_fd=parent)
            try:
                st=os.fstat(out)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_dev!=root_stat.st_dev or st.st_size>size or (before is not None and not os.path.samestat(before,st)) or not os.path.samestat(st,os.stat(actual,dir_fd=parent,follow_symlinks=False)):
                    raise PermissionError('Identidade do arquivo alterada')
                pos=st.st_size
                done+=pos;progress(done)
                if pos<size:
                    os.lseek(out,pos,os.SEEK_SET)
                    while pos<size:
                        check()
                        if os.fstat(out).st_size!=pos:
                            raise PermissionError('Tamanho alterado durante preparacao')
                        free=os.fstatvfs(parent)
                        if free.f_bavail*free.f_frsize < RESERVE+min(len(block),size-pos):
                            raise OSError('Reserva de espaco insuficiente')
                        chunk=block[:min(len(block),size-pos)]
                        n=os.write(out,chunk)
                        if not 0<n<=len(chunk):raise OSError('Gravacao incompleta')
                        pos+=n;done+=n;progress(done)
                        if pos%(16*1024**2)==0:os.fsync(out)
                    os.fsync(out)
                else:
                    # Also sync a full-size file left by an interrupted job.
                    os.fsync(out)
                if os.fstat(out).st_size!=size or not os.path.samestat(os.fstat(out),os.stat(actual,dir_fd=parent,follow_symlinks=False)):
                    raise PermissionError('Arquivo preparado alterado')
            finally:os.close(out)
            os.fsync(parent)
            check()
        finally:os.close(parent)
    return done


def _prepared_sizes(child,files):
    final_names=True
    # Fast, read-only check after the worker: both names are supported, never
    # accept a pair, a link, a missing file or an incorrect logical size.
    for path,size in files.items():
        parts=path.split('/')
        fd=os.dup(child)
        try:
            for part in parts[:-1]:
                sub=os.open(part,storage.DIR_FLAGS,dir_fd=fd)
                os.close(fd);fd=sub
            found=[]
            for name in (parts[-1],parts[-1]+'.part'):
                try:
                    found.append(os.stat(name,dir_fd=fd,follow_symlinks=False))
                    if name!=parts[-1]:final_names=False
                except FileNotFoundError:pass
            if len(found)!=1 or not stat.S_ISREG(found[0].st_mode) or found[0].st_nlink!=1 or found[0].st_size!=size or found[0].st_dev!=os.fstat(child).st_dev:
                raise PermissionError('Preparacao incompleta ou arquivo divergente')
        finally:os.close(fd)
    return final_names


def selected_preparation_plan(record, detail, limit=storage.FAT_LIMIT):
    """Prepare wanted files and entire files intersecting their pieces.

    A v1 piece can span file boundaries. Do not allow a skipped file sharing
    such a piece to trigger a large FAT expansion in the daemon. No file
    selection is changed by this calculation. RPC returns metainfo order.
    """
    validate_file_sizes(record['files'], limit)
    files, stats = detail.get('files'), detail.get('file_stats')
    piece_size, piece_count = detail.get('piece_size'), detail.get('piece_count')
    if (not isinstance(files, list) or not isinstance(stats, list)
            or not 1 <= len(files) <= MAX_FILES or len(files) != len(stats)
            or len(files) != len(record['files']) or type(piece_size) is not int
            or not 0 < piece_size <= 2**31 or type(piece_count) is not int):
        raise PermissionError('Selecao ou geometria de pecas invalida')
    seen = {}; spans = []; selected = []; offset = 0
    for file, props in zip(files, stats):
        if not isinstance(file, dict) or not isinstance(props, dict):
            raise PermissionError('Metadados de selecao invalidos')
        path, size, wanted = file.get('name'), file.get('length'), props.get('wanted')
        if (not isinstance(path, str) or path in seen or type(size) is not int
                or not 0 <= size <= METADATA_LIMIT or record['files'].get(path) != size
                or type(wanted) is not bool):
            raise PermissionError('Selecao RPC divergente do metainfo')
        seen[path] = size
        span = (offset // piece_size, (offset + size - 1) // piece_size) if size else None
        spans.append((path, size, wanted, span))
        if wanted and span is not None: selected.append(span)
        offset += size
    if (seen != record['files'] or offset != record['total']
            or piece_count != (offset + piece_size - 1) // piece_size
            or not any(x[2] for x in spans)):
        raise PermissionError('Selecao ou tamanho total divergente')
    required = {}; wanted_count = boundary_count = 0
    for path, size, wanted, span in spans:
        if wanted:
            required[path] = size; wanted_count += 1
        elif span is not None and any(span[0] <= b and a <= span[1] for a,b in selected):
            required[path] = size; boundary_count += 1
    return {'files': required, 'wanted_count': wanted_count,
            'boundary_count': boundary_count, 'skipped_count': len(spans) - len(required),
            'signature': (piece_size, piece_count, tuple((p,s,w) for p,s,w,_ in spans))}


def read_preparation_plan(t, record, *, adding_seed=False):
    detail = find(t['hash_string'], ['id','hash_string','status','download_dir',
                  'metadata_percent_complete','files','file_stats','piece_size','piece_count'])
    if (detail['id'] != t['id'] or detail['status'] not in ((0,1,2) if adding_seed else (0,))
            or detail['download_dir'] != record['directory']
            or detail['metadata_percent_complete'] != 1):
        raise PermissionError('Torrent alterado ou nao pausado')
    return selected_preparation_plan(record, detail, destination_file_limit(record.get('root_id', 'torrents')))


def _run_preparation(job, record, token):
    global _preparation
    h=job['hash'];rid=record['root_id']
    outcome='failed'
    try:
        def check_cancel():
            if job['cancel'].is_set() or service._process is not job['process'] or job['process'].poll() is not None:
                raise InterruptedError('Preparacao cancelada')
        with root_directory(rid,record['volume_identity']) as (root,fd):
            target=root/('hh-'+h)
            with open_child(rid,root,fd,'hh-'+h,record['volume_identity']) as child:
                def check_mount():
                    check_cancel()
                    if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(fd),root.lstat()) or mount_token(rid,child)!=token:
                        raise PermissionError('Montagem externa alterada durante preparacao')
                    read_directory_marker(child,record['directory_marker'])
                check_mount()
                validate_tree(child,record['files'],record['directory_marker'])
                total=_prepare_files(child,job['plan']['files'],check_mount,lambda n:job.update(bytes=n),
                                     limit=destination_file_limit(rid))
                if total!=job['total']:raise RuntimeError('Total preparado divergente')
                check_mount()
                _prepared_sizes(child,job['plan']['files'])
                os.fsync(child)
        with service._guard:
            check_cancel();check_live()
            t=find(h)
            with authorized(t,check_capacity=False) as child:
                if mount_token(rid,child)!=token:
                    raise PermissionError('Montagem mudou antes de retomar')
                current=read_preparation_plan(t,record)
                if current!=job['plan']:
                    raise PermissionError('Selecao alterada durante preparacao')
                validate_tree(child,record['files'],record['directory_marker'])
                _prepared_sizes(child,job['plan']['files'])
                free=os.fstatvfs(child)
                if free.f_bavail*free.f_frsize<RESERVE:raise OSError('Reserva insuficiente')
                service.read_resource_limits();service.enforce_torrent_limits(h)
                check_cancel()
                _active_external[h]=token
                _remember(h,record,True)
                try:service._rpc('torrent_start',{'ids':[h]})
                except Exception:
                    try:stop_external(h)
                    finally:_remember(h,record,False)
                    raise
            outcome='ready'
            service.record_guard('external_preparation_completed')
            # Publish completion before releasing the mutation guard: a pause
            # issued after torrent_start must reach the daemon, not the job.
            _preparation_results[h]={'state':outcome,'bytes':job['bytes'],'total':job['total'],**job['counts']}
            _preparation=None
    except Exception as exc:
        with service._guard:
            if h in _active_external and service._process is job['process']:
                try:stop_external(h)
                except Exception:pass
        outcome='cancelled' if isinstance(exc,InterruptedError) or job['cancel'].is_set() else 'failed'
        service.record_guard('external_preparation_'+outcome+'_'+type(exc).__name__)
    finally:
        with service._guard:
            if _preparation is job:
                _preparation_results[h]={'state':outcome,'bytes':job['bytes'],'total':job['total'],**job['counts']}
                _preparation=None


def _external_complete_row(t,r,plan,proc):
    # Caller owns service._guard. No approval by rounded percent_done.
    h=t['hash_string']
    row=find(h,SUMMARY+REUSE_STATUS_FIELDS)
    if (r.get('root_id','torrents')=='torrents' or r.get('seed_only') or r.get('reuse_pending')
        or 'import_folder' in r or not r.get('directory_marker') or r.get('marker_pending')
        or not r.get('volume_identity') or r['hash']!=h or proc is None
        or proc is not service._process or proc.poll() is not None
        or row.get('hash_string')!=h or row.get('id')!=t['id'] or row.get('status')!=0
        or row.get('download_dir')!=r['directory'] or row.get('metadata_percent_complete')!=1):
        raise PermissionError('Torrent ou vínculo externo alterado')
    if (plan['wanted_count']!=len(r['files']) or plan['files']!=r['files']
        or not _native_idle_or_done(row) or not _complete_for_restart(row,r)):
        return None
    return row['homehub_verify_proof']


def _resume_external_complete(t,r,plan,proc,proof,token):
    # authorized() has finished (including descriptor exit checks).
    h=t['hash_string']
    service.read_resource_limits()
    service.enforce_torrent_limits(h)
    if (load_record(h)!=r or read_preparation_plan(t,r)!=plan
        or _external_complete_row(t,r,plan,proc)!=proof or preparation_running()):
        raise PermissionError('Estado alterado antes da retomada externa')
    validate_active_external_mount(h,token,r)
    _remember(h,r,True)
    _active_external[h]=token
    issued=False
    try:
        validate_active_external_mount(h,token,r)
        issued=True
        service._rpc('torrent_start',{'ids':[h]})
    except BaseException:
        try:
            if issued:stop_external(h)
            else:_active_external.pop(h,None)
        finally:_remember(h,r,False)
        raise
    service.record_guard('external_complete_resume_no_prepare',0)
    return {'success':True,'message':'Arquivos completos no HD externo. Retomada solicitada sem preparação.'}


def begin_preparation(t,r):
    global _preparation
    if preparation_running():raise ValueError('Ja existe uma preparacao externa em andamento')
    h=t['hash_string'];rid=r['root_id']
    if r.get('reuse_pending'):raise PermissionError('Reaproveitamento aguarda verificacao e autorizacao')
    with authorized(t,check_capacity=False) as child:
        # Snapshot the record after authorized() has enrolled/refreshed identity.
        r=load_record(h)
        token=mount_token(rid,child)
        plan=read_preparation_plan(t,r)
        proc=service._process
        proof=_external_complete_row(t,r,plan,proc)
        if proof is not None:
            if not _prepared_sizes(child,plan['files']):
                proof=None
            else:
                free=os.fstatvfs(child)
                if free.f_bavail*free.f_frsize<RESERVE:raise OSError('Reserva insuficiente')
        counts={k:plan[k] for k in ('wanted_count','boundary_count','skipped_count')}
        job={'hash':h,'process':service._process,'cancel':threading.Event(),'bytes':0,
             'total':sum(plan['files'].values()),'plan':plan,'counts':counts}
    _preparation_results.pop(h,None)
    if proof is not None:
        return _resume_external_complete(t,r,plan,proc,proof,token)
    _preparation=job
    try:
        threading.Thread(target=_run_preparation,args=(job,r,token),name='homehub-external-prepare',daemon=True).start()
    except BaseException:
        _preparation=None
        raise
    if plan['skipped_count']:
        service.record_guard('external_preparation_selective',0)
    service.record_guard('external_preparation_started',0)
    return {'success':True,'message':'Preparando armazenamento externo; o download inicia automaticamente apos a preparacao'}



# Volatile, single-use challenge. Never clear the durable reuse_pending flag.
_reuse_checks = {}

def _reuse_snapshot(t,r,child,*,adding_seed=False):
    from .filecore.services.external_root_access import _descriptor_mount_id, verify_external_file
    rid=r.get('root_id','torrents')
    mount=_descriptor_mount_id(child)
    def guard(fd):
        if _descriptor_mount_id(fd)!=mount:
            raise PermissionError('Montagem alterada')
        if rid!='torrents' and fd!=child:
            verify_external_file(rid,child,fd)
    plan=read_preparation_plan(t,r,adding_seed=adding_seed)
    if plan['wanted_count']!=len(r['files']):
        raise PermissionError('Selecao parcial nao permitida no reaproveitamento')
    validate_tree(child,r['files'],r.get('directory_marker'))
    stamps={}
    sizes=_reuse_scan(child,r['files'],guard,stamps)
    if not sizes or any(k+'.part' in r['files'] or (k in sizes and k+'.part' in sizes) for k in r['files']):
        raise PermissionError('Arquivos ausentes ou ambiguos')
    st=os.fstat(child)
    if not os.path.samestat(st,os.lstat(r['directory'])):
        raise PermissionError('Pasta substituida')
    return (mount,st.st_dev,st.st_ino,st.st_ctime_ns,plan['signature'],stamps)

def _check_window(record):
    return 1800+min(102400,max(0,record['total'])//(2*1024**2))

def _request_reuse_check(t,child):
    h=t['hash_string']
    _reuse_checks.pop(h,None)
    r=load_record(h)
    process=service._process
    snapshot=_reuse_snapshot(t,r,child)
    row=find(h,SUMMARY+REUSE_STATUS_FIELDS)
    proof=row.get('homehub_verify_proof')
    if (not r.get('reuse_pending') or row['id']!=t['id'] or row['status']!=0
        or row['download_dir']!=r['directory'] or type(proof) is not int
        or not 0<=proof<0xfffffff8 or (proof and (proof<8 or proof&7 not in (4,5,6)))):
        raise PermissionError('Aguarde a pausa e verifique novamente')
    if r.get('seed_only'):
        (_registry_dir/('seed-'+valid_hash(h)+'.verified')).unlink(missing_ok=True)
    service._rpc('torrent_verify',{'ids':[h]})
    _reuse_checks[h]=(process,t['id'],r,snapshot,((proof>>3)+1)*8+4,time.monotonic()+_check_window(r),secrets.token_hex(16))

def _full_seed(t,r):
    return (type(r.get('total')) is int and r['total']>0 and r.get('reuse_pending') is True
            and all(type(t.get(k)) is int and t[k]==v for k,v in (
            ('have_valid',r['total']),('have_unchecked',0),('left_until_done',0),
            ('size_when_done',r['total']),('downloaded_ever',0),('error',0))))

def _reuse_ticket(t,r,check):
    if not check:return None
    if r.get('seed_only') and not _full_seed(t,r):return None
    proc,tid,record,_,expected,deadline,nonce=check
    if (proc is not service._process or proc is None or proc.poll() is not None or time.monotonic()>=deadline
        or r!=record or t.get('id')!=tid or t.get('homehub_verify_proof')!=expected
        or isinstance(t.get('metadata_percent_complete'),bool)
        or _reuse_observation(t,r)['native_verification']!='completed' or t['have_valid']<=0):
        return None
    return nonce

def _resume_checked(t,r,nonce):
    h=t['hash_string']
    check=_reuse_checks.get(h)
    if not check or not secrets.compare_digest(nonce,check[-1]):
        raise PermissionError('Verifique novamente antes de retomar')
    del _reuse_checks[h]
    _seed_jobs.pop(h,None)
    rid=r.get('root_id','torrents')
    if not r.get('reuse_pending') or preparation_running() or t['status']!=0 or t['id']!=check[1] or r!=check[2]:
        raise PermissionError('Estado alterado')
    issued=False
    try:
        with authorized(t,check_capacity=(rid=='torrents')) as child:
            if rid!='torrents':
                token=mount_token(rid,child)
                _prepared_sizes(child,r['files'])
                free=os.fstatvfs(child)
                if free.f_bavail*free.f_frsize<RESERVE:raise OSError('Reserva insuficiente')
            service.read_resource_limits()
            service.enforce_torrent_limits(h)
            if _reuse_snapshot(t,r,child)!=check[3] or load_record(h)!=r:
                raise PermissionError('Arquivos ou vinculo alterados')
            if rid!='torrents':validate_active_external_mount(h,token,r)
            if _reuse_ticket(find(h,SUMMARY+REUSE_STATUS_FIELDS+['downloaded_ever']),r,check)!=nonce:
                raise PermissionError('Verificacao vencida ou divergente')
            if rid!='torrents':_active_external[h]=token
            if not r.get('seed_only'):_remember(h,r,True)
            issued=True
            service._rpc('torrent_start',{'ids':[h]})
            if r.get('seed_only'):
                for _ in range(20):
                    row=find(h,SUMMARY+REUSE_STATUS_FIELDS+['downloaded_ever'])
                    if not _full_seed(row,r) or row['id']!=t['id'] or row['download_dir']!=r['directory'] or row['status'] not in (0,5,6):
                        raise PermissionError('Estado de seed divergente')
                    if row['status'] in (5,6):break
                    time.sleep(.1)
                else:raise PermissionError('Seed não confirmado')
                if (service._process is check[0] and row.get('homehub_verify_proof')==check[4]
                        and row.get('hash_string')==h and load_record(h)==r):
                    _remember(h,r,True)
                    _track_verified(row,r,check[3])
                    _reuse_checks[h]=(*check[:5],float('inf'),secrets.token_hex(16))
    except BaseException:
        _reuse_checks.pop(h,None)
        if issued:
            try:stop_external(h)
            finally:_remember(h,r,False)
        raise
    return {'success':True,'message':'Retomada individual solicitada. Confira o estado atualizado.'}


def action(h,command,*,initial=False):
    valid_hash(h)
    if isinstance(command,str) and re.fullmatch('resume_verified_[0-9a-f]{32}',command):
        with service._guard:
            check_live()
            return _resume_checked(find(h),load_record(h),command[-32:])
    if command not in ('pause','resume','verify','remove_keep'):raise ValueError('Acao invalida')
    with service._guard:
        check_live(); t=find(h); r=load_record(h)
        if command=='verify' and any(x['status'] in (1,2) for x in inventory()):
            raise PermissionError('Outra verificação em andamento')
        if command=='verify':service.record_guard('verify_homehub_import' if initial else 'verify_user_manual')
        if command in ('pause','verify','remove_keep'):
            _seed_jobs.pop(h,None)
            _restart_errors.pop(h,None)
            _verified_active.pop(h,None)
            try:_remember(h,r,False)
            except OSError:
                if command=='pause':service._rpc('torrent_stop',{'ids':[h]})
                raise
        if not (r.get('seed_only') and command in ('pause','resume') and t['status'] in (0,5,6)):
            _reuse_checks.pop(h,None)
        if command=='resume':
            if h in _seed_jobs:raise PermissionError('Aguarde a conferência ou pause para sair da fila')
            _restart_errors.pop(h,None)
        root_id=r.get('root_id','torrents')
        if r.get('reuse_pending') and command=='resume':
            raise PermissionError('Reaproveitamento aguarda verificacao e autorizacao')
        ids={'ids':[h]}
        service.record_guard('action_'+command+'_requested',t['status'])
        if _preparation is not None and _preparation['hash']==h:
            if command=='pause':
                _preparation['cancel'].set()
                return {'success':True,'message':'Cancelamento solicitado; aguarde a gravacao atual terminar'}
            ensure_not_preparing(h)
        if command=='resume' and root_id!='torrents':
            if t['status']!=0:raise ValueError('Pause o torrent primeiro')
            return begin_preparation(t,r)
        if command=='pause':service._rpc('torrent_stop',ids)
        elif command=='remove_keep':
            if t['status']!=0:raise ValueError('Pause o torrent antes de remover')
            service._rpc('torrent_remove',{**ids,'delete_local_data':False})
            if any(x['hash_string']==h for x in inventory()):raise RuntimeError('Remocao nao confirmada')
            _active_external.pop(h,None)
        else:
            if t['status']!=0:raise ValueError('Pause o torrent primeiro')
            try:
                if r.get('reuse_pending') and command=='verify' and (preparation_running() or any(x['status'] in (1,2) for x in inventory())):
                    raise PermissionError('Outra verificacao em andamento')
                with authorized(t, check_capacity=not (r.get('reuse_pending') and command=='verify')) as child:
                    if command == 'resume':
                        service.read_resource_limits()
                        service.enforce_torrent_limits(h)
                    if root_id!='torrents':
                        _active_external[h]=mount_token(root_id,child)
                    if command=='verify' and r.get('reuse_pending'):
                        _request_reuse_check(t,child)
                    else:
                        if command=='resume':_remember(h,load_record(h),True)
                        service._rpc('torrent_start' if command=='resume' else 'torrent_verify',ids)
            except Exception as exc:
                service.record_guard('action_'+command+'_failed_'+type(exc).__name__)
                if command=='resume':_remember(h,r,False)
                if h in _active_external:
                    stop_external(h)
                raise
        service.record_guard('action_'+command+'_sent')
        return {'success':True,'message':'Comando enviado; consulte o estado atualizado'}


REUSE_STATUS_FIELDS = ['recheck_progress','have_valid','have_unchecked','size_when_done','homehub_verify_proof']


def _reuse_progress(t, r):
    """Report daemon counters, never a durable completion certificate."""
    result={'state':'unavailable','verification_progress':None,'reported_valid_bytes':None,
            'reported_remaining_bytes':None,'total_bytes':None,'can_start':False,'completion_confirmed':False}
    total=r.get('total')
    status=t.get('status')
    if (r.get('reuse_pending') is not True or t.get('hash_string')!=r.get('hash')
            or t.get('download_dir')!=r.get('directory') or t.get('metadata_percent_complete')!=1
            or type(total) is not int or total<=0 or total!=sum(r['files'].values())
            or type(t.get('total_size')) is not int or t['total_size']!=total
            or type(status) is not int or status not in range(7)):
        return result
    result['total_bytes']=total
    if status in (3,4,5,6):
        result['state']='unexpected_active';return result
    if type(t.get('error')) is not int:return result
    if t['error']!=0:
        result['state']='error';return result
    valid,unchecked,left,wanted=(t.get(k) for k in ('have_valid','have_unchecked','left_until_done','size_when_done'))
    progress=t.get('recheck_progress')
    if (any(type(n) is not int or not 0<=n<=total for n in (valid,unchecked,left,wanted))
            or wanted!=total or valid+unchecked>total or type(progress) not in (int,float)
            or not 0<=progress<=1):return result
    result.update(reported_valid_bytes=valid,reported_remaining_bytes=left)
    if status==1:result['state']='queued'
    elif status==2:
        result.update(state='verifying',verification_progress=progress)
    else:
        # The native daemon resets recheck_progress at both completion and abort.
        # Even valid==total is only a reported snapshot; never unlock based on it.
        result['state']='paused_reported_complete' if valid==total and left==0 and unchecked==0 else 'paused_unconfirmed'
    return result


def _reuse_observation(t, r):
    """Volatile native observation only. Never a durable receipt or permission.

    The daemon's generation is local to this torrent and this process. A
    completed state does not prove files or mounts have remained unchanged.
    No network start, persistence, or release of the pending gate here.
    """
    result = _reuse_progress(t, r)
    result['native_verification'] = 'unavailable'
    proof = t.get('homehub_verify_proof')
    if result['state'] in ('unavailable', 'unexpected_active', 'error'):
        return result
    if type(proof) is not int or not 0 <= proof <= 0xffffffff:
        return result
    if proof == 0:
        result['native_verification'] = 'idle'
        return result
    generation, state = proof >> 3, proof & 7
    if generation == 0 or state == 0:
        return result
    names = {1:'queued', 2:'active', 3:'finalizing', 4:'completed',
             5:'aborted', 6:'io_error', 7:'invalid'}
    if state == 4:
        if (result['state'] not in ('paused_reported_complete', 'paused_unconfirmed')
                or t['have_unchecked'] != 0
                or t['have_valid'] + t['left_until_done'] != result['total_bytes']):
            return result
    result['native_verification'] = names[state]
    return result


def reuse_status(h):
    valid_hash(h)
    with service._guard:
        check_live();r=load_record(h)
        if not r.get('reuse_pending'):raise PermissionError('Torrent sem verificacao de reaproveitamento pendente')
        t=find(h,SUMMARY+REUSE_STATUS_FIELDS)
        return {'success':True,'hash':h,'reuse':_reuse_observation(t,r)}


def listing():
    with service._guard:
        check_live()
        # Do not expose internal paths.
        result=[]
        for t in inventory(SUMMARY+REUSE_STATUS_FIELDS+['eta','uploaded_ever','downloaded_ever','upload_ratio','peers_connected','size_when_done','tracker_stats','peers_getting_from_us','seconds_seeding','is_stalled']):
            record=load_record(t['hash_string'])
            row={k:v for k,v in t.items() if k not in ('download_dir','tracker_stats','homehub_verify_proof')}
            trackers=t.get('tracker_stats')
            counts=[x['seeder_count'] for x in trackers if isinstance(x,dict) and type(x.get('seeder_count')) is int and x['seeder_count']>=0] if isinstance(trackers,list) else []
            row['seed_count']=max(counts) if counts else None
            row['root_id']=record.get('root_id','torrents')
            row['preparation']=preparation_status(t['hash_string'])
            key=t['hash_string']
            tracked=_verified_active.get(key)
            if (tracked and tracked[0] is service._process and tracked[1]==t['id']
                and tracked[2]==0 and t.get('homehub_verify_proof')==0
                and t['status'] in (5,6) and _complete_for_restart(t,record)):
                row['clean_resume']=True
            job=_seed_jobs.get(key)
            if job:
                row['restart_seed']='checking' if job['check'] is not None else 'waiting'
                if job.get('receipt'):row['checking_receipt']=True
                row['restart_position']=list(_seed_jobs).index(key)+1
                row['restart_wanted']=job['wanted']
                if job.get('reason') and job['check'] is not None:
                    row['restart_reason']=job['reason']
            if key in _restart_errors:row['restart_blocked']=True
            row['imported']='import_folder' in record
            if record.get('reuse_pending'):
                row['reuse_pending']=True
                row['seed_only']=bool(record.get('seed_only'))
                if row['seed_only'] and t['status'] in (5,6):
                    row['seed_confirmed']=_full_seed(t,record) and t['download_dir']==record['directory']
                proof=_reuse_checks.get(t['hash_string'])
                if proof and proof[5]==float('inf') and (
                        t['status'] not in (0,5,6) or not _full_seed(t,record)
                        or proof[0] is not service._process or proof[1]!=t['id']
                        or t.get('homehub_verify_proof')!=proof[4] or record!=proof[2]
                        or t['download_dir']!=record['directory']):
                    _reuse_checks.pop(t['hash_string'],None)
                row['reuse']=_reuse_observation(t,record)
                row['reuse_challenge']=_reuse_ticket(t,record,_reuse_checks.get(t['hash_string']))
            result.append(row)
        return result


def diagnostics(h):
    valid_hash(h)
    with service._guard:
        check_live()
        load_record(h)
        fields = ['id','hash_string','status','error','error_string','peers_connected',
                  'peers_sending_to_us','peers_getting_from_us','webseeds_sending_to_us',
                  'is_stalled','tracker_stats','rate_download','percent_done','peer_limit','honors_session_limits']
        items = service._rpc('torrent_get', {'ids':[h], 'fields':fields}).get('torrents')
        if not isinstance(items,list) or len(items)!=1 or items[0].get('hash_string')!=h:
            raise LookupError('Torrent nao encontrado')
        t = dict(items[0])
        trackers = t.pop('tracker_stats', [])
        if not isinstance(trackers, list): raise RuntimeError('Invalid tracker statistics')
        def safe_message(value):
            # Announce URLs and tokens must not be copied into diagnostics.
            return re.sub(r'https?://\S+|udp://\S+', '[URL omitida]', str(value or ''), flags=re.I)[:300]
        t['error_string'] = safe_message(t.get('error_string'))
        t['trackers'] = [dict(host=str(s.get('host',''))[:200],
            has_announced=s.get('has_announced'), announce_state=s.get('announce_state'),
            last_announce_succeeded=s.get('last_announce_succeeded'),
            last_announce_timed_out=s.get('last_announce_timed_out'),
            last_announce_result=safe_message(s.get('last_announce_result')),
            last_announce_peer_count=s.get('last_announce_peer_count'),
            seeder_count=s.get('seeder_count'), leecher_count=s.get('leecher_count'),
            next_announce_time=s.get('next_announce_time'))
            for s in trackers[:32] if isinstance(s,dict)]
        return {'success':True,'diagnostics':t}


# DEV04A: read-only source survey. File length is NOT piece verification.
def _reuse_parts(folder):
    if not isinstance(folder,str) or len(folder.encode('utf-8'))>4096:raise ValueError('Pasta invalida')
    if not folder:return []
    parts=folder.split('/')
    if len(parts)>63:raise ValueError('Pasta invalida')
    for part in parts:
        component(part.encode('utf-8'))
        if part.startswith('.') or part.casefold().startswith('hh-'):raise PermissionError('Pasta tecnica nao autorizada')
    return parts


def _reuse_summary(files, observations):
    result={'file_count':len(files),'total_bytes':sum(files.values()),'present_files':0,
            'same_size_files':0,'short_files':0,'missing_files':0,'part_files':0,
            'logical_bytes_present':0,'verified_bytes':None,'piece_verification_required':True,
            'can_start':False,'read_only':True}
    for path,expected in files.items():
        plain=observations.get(path); partial=observations.get(path+'.part')
        if plain is not None and partial is not None:raise PermissionError('Arquivo e .part coexistem; revisar origem')
        size=plain if plain is not None else partial
        if size is None:result['missing_files']+=1;continue
        if type(size) is not int or not 0<=size<=expected:raise PermissionError('Arquivo existente com tamanho invalido')
        result['present_files']+=1;result['logical_bytes_present']+=size
        if partial is not None:result['part_files']+=1
        if size==expected:result['same_size_files']+=1
        else:result['short_files']+=1
    return result


class ImportEntryError(PermissionError):
    """Safe diagnostic without any user-supplied names or absolute paths."""


def _check_import_entry(meta, index, partial):
    mode=meta.st_mode
    if stat.S_ISREG(mode) and meta.st_nlink==1:
        return
    item='arquivo '+str(index)+(' (.part)' if partial else ' (original)')
    kind=('pasta' if stat.S_ISDIR(mode) else 'link simbólico' if stat.S_ISLNK(mode)
          else 'arquivo regular' if stat.S_ISREG(mode) else 'entrada especial')
    hint=('Coloque o arquivo diretamente na pasta de importação.' if stat.S_ISDIR(mode)
          else 'Possível nome curto ou vínculo. Para arquivo único no HD, pare o servidor e use Copiar arquivo do HD no app.' if stat.S_ISREG(mode)
          else 'Use somente arquivos regulares.')
    raise ImportEntryError(f'Leitura bloqueada · {item} · {kind} · links={meta.st_nlink} · {meta.st_size} bytes. {hint}')


def _reuse_scan(fd, files, guard_descriptor, stamps=None):
    # Open exact expected names only, without reading contents or writing.
    from contextlib import ExitStack
    observations={}
    def examine(parent,name,key,index,partial):
        try:before=os.stat(name,dir_fd=parent,follow_symlinks=False)
        except FileNotFoundError:return
        _check_import_entry(before,index,partial)
        child=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=parent)
        try:
            after=os.fstat(child);guard_descriptor(child)
            if (not os.path.samestat(before,after) or not stat.S_ISREG(after.st_mode) or after.st_nlink!=1
                    or before.st_size!=after.st_size or before.st_mtime_ns!=after.st_mtime_ns):
                raise PermissionError('Arquivo alterado durante consulta')
            if stamps is not None:
                stamps[key]=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns)
            observations[key]=after.st_size
        finally:os.close(child)
    guard_descriptor(fd)
    for index,key in enumerate(files,1):
        parts=key.split('/')
        with ExitStack() as stack:
            parent=fd
            for part in parts[:-1]:
                try:sub=os.open(part,storage.DIR_FLAGS,dir_fd=parent)
                except FileNotFoundError:break
                stack.callback(os.close,sub);guard_descriptor(sub);parent=sub
            else:
                examine(parent,parts[-1],key,index,False)
                examine(parent,parts[-1]+'.part',key+'.part',index,True)
    guard_descriptor(fd)
    return observations


def reuse_preview(content, root_id='torrents', mode='retained', folder='', layout='parent'):
    from contextlib import ExitStack
    from . import torrent_delete_beta as deletion
    from .filecore.services.external_root_access import _descriptor_mount_id, verify_external_file
    m=inspect(content);h=m['hash']
    if mode not in ('retained','manual') or layout not in ('parent','payload'):raise ValueError('Modo ou estrutura invalida')
    parts=_reuse_parts(folder)
    if mode=='retained' and (parts or layout!='parent'):raise ValueError('Vinculo preservado nao aceita pasta manual')
    with service._guard:
        check_live();ensure_not_preparing(h)
        if any(item['hash_string']==h for item in inventory()):raise FileExistsError('Torrent ja cadastrado')
        validate_file_sizes(m['files'],destination_file_limit(root_id))
        if mode=='retained':
            r=load_record(h)
            if r.get('root_id','torrents')!=root_id or r['files']!=m['files'] or r.get('total')!=m['total']:
                raise PermissionError('Vinculo preservado diverge do metainfo ou destino')
            if deletion.inventory_for(h,r) is not None:raise FileExistsError('Torrent ja cadastrado')
            with deletion.opened(h,r,refresh=False) as (root_fd,child,_,guard):
                validate_tree(child,r['files'],r.get('directory_marker'))
                mount=_descriptor_mount_id(root_fd)
                def check(d):
                    if _descriptor_mount_id(d)!=mount:raise PermissionError('Montagem divergente')
                    if root_id!='torrents':verify_external_file(root_id,root_fd,d)
                observations=_reuse_scan(child,m['files'],check);guard();summary=_reuse_summary(m['files'],observations)
        else:
            if registry_path(h).exists() or registry_path(h).is_symlink():raise FileExistsError('Vinculo preservado; selecione o modo preservado')
            files=m['files']
            if layout=='payload':
                if any('/' not in path for path in files) or not parts:raise ValueError('Selecione pasta de torrent multifile')
                files={path.split('/',1)[1]:size for path,size in files.items()}
            if not parts and any(path.split('/')[0].casefold().startswith('hh-') or path.split('/')[0].startswith('.') for path in files):
                raise PermissionError('Pasta tecnica nao autorizada')
            with root_directory(root_id) as (root,root_fd), ExitStack() as stack:
                mount=_descriptor_mount_id(root_fd)
                def check(d):
                    if _descriptor_mount_id(d)!=mount:raise PermissionError('Montagem divergente')
                    if root_id!='torrents':verify_external_file(root_id,root_fd,d)
                    if not os.path.samestat(os.fstat(root_fd),root.lstat()):raise PermissionError('Raiz alterada')
                child=root_fd
                for part in parts:
                    sub=os.open(part,storage.DIR_FLAGS,dir_fd=child);stack.callback(os.close,sub);check(sub);child=sub
                source_path=root.joinpath(*parts)
                if not os.path.samestat(os.fstat(child),source_path.lstat()):raise PermissionError('Origem alterada')
                observations=_reuse_scan(child,files,check)
                if not os.path.samestat(os.fstat(child),source_path.lstat()):raise PermissionError('Origem alterada')
                summary=_reuse_summary(files,observations)
        return {'success':True,'hash':h,'root_id':root_id,'mode':mode,'layout':layout,'preview':summary}


def reuse_register_retained(content, root_id, expected_hash):
    """Readopt only a retained, managed, exact-hash record. Remain paused.

    No file moves, copies or capacity allocation. The durable gate must exist
    BEFORE the RPC, and survives errors, service restarts and app restarts.
    DEV04B never releases that gate; later code will authorize verified reuse.
    """
    from . import torrent_delete_beta as deletion
    from .filecore.services.external_root_access import _descriptor_mount_id, verify_external_file
    m=inspect(content);h=m['hash']
    if valid_hash(expected_hash)!=h:raise ValueError('Metainfo diverge da confirmacao')
    with service._guard:
        check_live();ensure_not_preparing(h)
        if preparation_running():raise PermissionError('Preparacao em andamento')
        items=inventory()
        if any(t['hash_string']==h for t in items):raise FileExistsError('Torrent ja cadastrado; consulte o estado')
        if len(items)>=MAX_TORRENTS:raise ValueError('Limite de torrents')
        if any(t['status'] in (1,2) for t in items):raise PermissionError('Outra verificacao em andamento')
        r=load_record(h)
        if r.get('root_id','torrents')!=root_id or r['files']!=m['files'] or r.get('total')!=m['total']:
            raise PermissionError('Vinculo preservado diverge do metainfo ou destino')
        validate_file_sizes(m['files'],destination_file_limit(root_id))
        if deletion.inventory_for(h,r) is not None:raise FileExistsError('Torrent ja cadastrado')
        with deletion.opened(h,r,refresh=False) as (root_fd,child,_,guard):
            validate_tree(child,r['files'],r.get('directory_marker'))
            mount=_descriptor_mount_id(root_fd)
            def check(d):
                if _descriptor_mount_id(d)!=mount:raise PermissionError('Montagem divergente')
                if root_id!='torrents':verify_external_file(root_id,root_fd,d)
                guard()
            summary=_reuse_summary(m['files'],_reuse_scan(child,m['files'],check))
            if summary['present_files']==0:raise PermissionError('Nenhum arquivo existente no vinculo')
            # Keep all existing record fields and a separate, private recovery copy.
            if not r.get('reuse_pending'):
                backup=service._private_dir(_registry_dir.parent/'reuse-record-backups')
                service._write_json(backup/(h+'-'+secrets.token_hex(8)+'.json'),dict(r))
                updated={**r,'reuse_pending':True}
                service._write_json(registry_path(h),updated)
                if load_record(h)!=updated:raise RuntimeError('Bloqueio persistente nao confirmado')
                r=updated
            # fsync the private registry directory before crossing into the RPC.
            # A failed sync leaves the gate in place and aborts the request.
            registry_fd=os.open(_registry_dir,storage.DIR_FLAGS)
            try:os.fsync(registry_fd)
            finally:os.close(registry_fd)
            guard();check(child)
            if root_id!='torrents':_active_external[h]=mount_token(root_id,child)
            _reuse_checks.pop(h,None)
            # Send exactly once. Lost reply is reconciled by the paused inventory.
            try:
                try:
                    service._rpc('torrent_add',{'metainfo':base64.b64encode(content).decode('ascii'),
                        'download_dir':r['directory'],'paused':True})
                except (OSError,RuntimeError,ValueError,http.client.HTTPException):
                    pass
                guard()
                t=confirm_new_paused(h,Path(r['directory']),check_capacity=False)
                service.enforce_torrent_limits(h)
                confirm_selection(h,Path(r['directory']),m,list(range(len(m['files']))))
                guard();check(child)
                # Request a fresh piece check explicitly. Do not infer completion
                # from paused status or file lengths; no start command is allowed.
                service.record_guard('verify_homehub_reuse')
                with authorized(t,check_capacity=False) as verify_child:
                    if root_id!='torrents':_active_external[h]=mount_token(root_id,verify_child)
                    service._rpc('torrent_verify',{'ids':[h]})
                guard()
            except Exception:
                # Preserve record/data even on ambiguous RPC outcome. Stop only
                # this hash if present, or stop the daemon if safety is uncertain.
                try:
                    if service._process is not None and service._process.poll() is None:
                        if any(x['hash_string']==h for x in inventory()):stop_external(h)
                        else:_active_external.pop(h,None)
                except Exception:
                    service.stop()
                raise
        return {'success':True,'hash':h,'reuse_pending':True,'can_start':False,
                'message':'Vinculo recadastrado; verificacao solicitada. Apos a pausa, clique em Verificar para habilitar a retomada individual.'}

# Resume intent alone is never proof of seed integrity.
_seed_jobs={}
def _intent_path(h):
    return _registry_dir/('seed-'+valid_hash(h)+'.intent')

def _intent(r):
    if not r.get('seed_only'):
        return [2,r['hash'],r['directory'],r.get('root_id','torrents'),r.get('volume_identity'),
                r.get('directory_marker'),bool(r.get('reuse_pending'))]
    return [1,r['hash'],r['directory'],r['import_folder'],r.get('root_id','torrents'),r.get('volume_identity'),r.get('directory_marker')]

def _armed(h,r):
    try:
        f=_intent_path(h)
        return (not f.is_symlink() and f.is_file() and f.stat().st_size<16384
                and json.loads(f.read_text(encoding='utf8'))==_intent(r))
    except (OSError,KeyError,ValueError,TypeError):return False

def _remember(h,r,on):
    path=_intent_path(h)
    if not on and r.get('seed_only'):
        try:(_registry_dir/('seed-'+valid_hash(h)+'.verified')).unlink()
        except FileNotFoundError:pass
    if on:service._write_json(path,_intent(r))
    else:
        try:path.unlink()
        except FileNotFoundError:return
    fd=os.open(_registry_dir,os.O_DIRECTORY|os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

_restart_errors={}
def _cancel_restart(h):
    _seed_jobs.pop(h,None)
    _restart_errors.pop(h,None)
    _reuse_checks.pop(h,None)

# Private, one-use receipts. Never manufacture a native verification challenge.
_verified_active={}
_clean_incoming={}

def _complete_for_restart(t,r):
    return (t.get('metadata_percent_complete')==1 and t.get('download_dir')==r['directory']
        and r['total']>0 and all(type(t.get(k)) is int and t[k]==v for k,v in
            [('have_valid',r['total']),('total_size',r['total']),('size_when_done',r['total']),
             ('have_unchecked',0),('error',0),('left_until_done',0)])
        and (_full_seed(t,r) if r.get('seed_only') else not r.get('reuse_pending')))

def _stamp(r,snapshot):
    return hashlib.sha256(json.dumps([r,snapshot],sort_keys=True,separators=(',',':')).encode()).hexdigest()

def _seed_stamp(r,snapshot):
    # Mount IDs are ephemeral. Keep the durable binding and every file stamp.
    # Live descriptor and external marker checks still run on each authorization.
    return 'v2:'+_stamp(r,snapshot[4:])

def _track_verified(t,r,snapshot):
    h=t['hash_string']
    try:
        if snapshot is not None and _complete_for_restart(t,r):
            digest=_seed_stamp(r,snapshot) if r.get("seed_only") else _stamp(r,snapshot)
            _verified_active[h]=(service._process,t['id'],t['homehub_verify_proof'],digest)
            if r.get('seed_only') and _armed(h,r):
                service._write_json(_registry_dir/('seed-'+valid_hash(h)+'.verified'),digest)
                _sync_receipts(_registry_dir)
    except Exception:
        _verified_active.pop(h,None)

def _clean_candidates():
    result={}
    for t in inventory(SUMMARY+REUSE_STATUS_FIELDS+['downloaded_ever']):
        h=t['hash_string']
        entry=_verified_active.get(h)
        if not entry or t['status'] not in (5,6) or h in _seed_jobs:continue
        proc,tid,proof,digest=entry
        r=load_record(h)
        if (proc is service._process and proc.poll() is None and tid==t['id']
            and proof==t.get('homehub_verify_proof') and _armed(h,r) and _complete_for_restart(t,r)):
            result[h]=digest
    return result

def _sync_receipts(directory):
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def _save_clean(entries):
    service._write_json(_registry_dir.parent/'verified-v1.state',entries)
    _sync_receipts(_registry_dir.parent)

def _consume_clean(directory):
    _clean_incoming.clear()
    _verified_active.clear()
    path=directory/'verified-v1.state'
    entries={}
    try:
        if not path.is_symlink() and path.is_file() and path.stat().st_size<=1048576:
            entries=json.loads(path.read_text(encoding='utf8'))
    except (OSError,ValueError):pass
    try:path.unlink()
    except FileNotFoundError:return
    _sync_receipts(directory)
    if isinstance(entries,dict):_clean_incoming.update(entries)

def _native_idle_or_done(t):
    p=t.get('homehub_verify_proof')
    return type(p)==int and (p==0 or (8<=p<=0xffffffff and p&7==4))

def _try_clean_start(t,r,child,job):
    h=t['hash_string']
    digest=job.pop('receipt',None)
    if not digest:
        job['reason']='no_receipt'
        return False
    proof=t.get('homehub_verify_proof')
    if not _complete_for_restart(t,r) or not _native_idle_or_done(t):
        job['reason']='unchecked' if t.get('have_unchecked') else 'native_state'
        return False
    try:
        snap=_reuse_snapshot(t,r,child)
        if r.get('seed_only'):
            _prepared_sizes(child,r['files'])
            if digest!=_seed_baseline(h):
                job['reason']='no_receipt'
                return False
        if _stamp(r,snap)!=digest and not (r.get('seed_only') and _seed_stamp(r,snap)==digest):
            job['reason']='metadata_changed'
            return False
    except Exception:
        job['reason']='snapshot_failed'
        return False
    job['reason']='state_changed'
    if preparation_running():return False
    rid=r.get('root_id','torrents')
    if rid!='torrents':
        _prepared_sizes(child,r['files'])
        free=os.fstatvfs(child)
        if free.f_bavail*free.f_frsize<RESERVE:raise OSError('Reserva insuficiente')
        validate_active_external_mount(h,_active_external[h],r)
    else:capacity(child,root_id=rid)
    service.read_resource_limits()
    service.enforce_torrent_limits(h)
    fields=SUMMARY+REUSE_STATUS_FIELDS+['downloaded_ever']
    row=find(h,fields)
    if (row['status']!=0 or row['id']!=t['id'] or row.get('homehub_verify_proof')!=proof
        or not _complete_for_restart(row,r) or not _armed(h,r) or load_record(h)!=r
        or _reuse_snapshot(row,r,child)!=snap):return False
    if rid!='torrents':validate_active_external_mount(h,_active_external[h],r)
    try:
        service._rpc('torrent_start',{'ids':[h]})
        for _ in range(20):
            row=find(h,fields)
            if (row['id']!=t['id'] or row['status'] not in (0,5,6) or not _complete_for_restart(row,r)
                or row.get('homehub_verify_proof')!=proof or service._process is not job['proc']):
                raise PermissionError('Estado alterado durante retomada')
            if row['status'] in (5,6):
                _track_verified(row,r,snap)
                return True
            time.sleep(.1)
        raise PermissionError('Retomada não confirmada')
    except BaseException:
        try:stop_external(h)
        finally:_remember(h,r,False)
        raise

def _seed_baseline(h):
    try:
        f=_registry_dir/('seed-'+valid_hash(h)+'.verified')
        if f.is_symlink() or not f.is_file() or f.stat().st_size>100:return None
        digest=json.loads(f.read_text(encoding='utf8'))
        if isinstance(digest,str) and re.fullmatch('(?:v2:)?[a-f0-9]{64}',digest):return digest
    except (OSError,ValueError):pass
    return None

def _native_download_ready(t,r):
    if r.get('reuse_pending') or r.get('seed_only') or not _native_idle_or_done(t):return False
    total=r['total']
    valid,left,size=(t.get(k) for k in ('have_valid','left_until_done','size_when_done'))
    unchecked=t.get('have_unchecked')
    if (any(type(v)!=int or not 0<=v<=total for v in (valid,left,size,unchecked))
        or t.get('total_size')!=total or not 0<size<=total or left>size
        or valid+unchecked>total or size-left>valid+unchecked
        or (size==total and valid+unchecked+left!=total)):return False
    return True

def _queue_seeds(items):
    _seed_jobs.clear()
    _restart_errors.clear()
    plans=[]
    for t in items:
        h=t['hash_string']
        r=load_record(h)
        wanted=_armed(h,r)
        if wanted and t['status']==0:
            if r.get('seed_only'):
                _clean_incoming.pop(h,None)
                baseline=_seed_baseline(h)
                if baseline:_clean_incoming[h]=baseline
            plans.append((h not in _clean_incoming,r['total'],h,t['id']))
    for _,_,h,tid in sorted(plans):
        _seed_jobs[h]=dict(proc=service._process,tid=tid,wanted=True,check=None,receipt=_clean_incoming.pop(h,None))
    _clean_incoming.clear()

def _seed_tick():
    # One native verify at a time. The maintenance loop owns service._guard.
    if not _seed_jobs:return
    h=next(iter(_seed_jobs))
    job=_seed_jobs[h]
    try:
        proc=job['proc']
        r=load_record(h)
        t=find(h,SUMMARY+REUSE_STATUS_FIELDS+['downloaded_ever'])
        if (proc is None or service._process is not proc or proc.poll() is not None or
            t['id']!=job['tid'] or t['download_dir']!=r['directory'] or
            t.get('metadata_percent_complete')!=1 or t.get('error')!=0 or
            (r.get('seed_only') and t.get('downloaded_ever')!=0) or
            job['wanted']!=_armed(h,r)):
            raise PermissionError('Estado de origem divergente')
        requested=job['check']
        rid=r.get('root_id','torrents')
        if requested is None:
            if t['status'] in (1,2):
                if not job.get('native_wait'):
                    service.record_guard('verify_transmission_startup',t['status'])
                    job['native_wait']=time.monotonic()+_check_window(r)
                if time.monotonic()>job['native_wait']:raise PermissionError('Verificação expirada')
                return
            if t['status']!=0:raise PermissionError('Torrent ocupado')
            if any(x['status'] in (1,2) for x in inventory()):return
            with authorized(t,check_capacity=False) as child:
                if rid!='torrents':_active_external[h]=mount_token(rid,child)
                if _try_clean_start(t,r,child,job):
                    _seed_jobs.pop(h,None)
                    service.record_guard('restart_clean_resumed')
                    return
                if _native_download_ready(t,r):
                    if t['left_until_done']==0 and t['size_when_done']==r['total']:_prepared_sizes(child,r['files'])
                    _seed_jobs.pop(h,None)
                    action(h,'resume')
                    service.record_guard('restart_native_resume')
                    return
                service.record_guard('verify_homehub_restart_'+job.get('reason','unknown'))
                if r.get('reuse_pending'):
                    _request_reuse_check(t,child)
                    job['check']=_reuse_checks[h]
                else:
                    if _complete_for_restart(t,r):
                        try:job['before']=_reuse_snapshot(t,r,child)
                        except Exception:pass
                    proof=t.get('homehub_verify_proof')
                    if type(proof)!=int or not 0<=proof<0xfffffff8 or (proof and (proof<8 or proof&7 not in (4,5,6))):
                        raise PermissionError('Estado de verificação incompatível')
                    service._rpc('torrent_verify',{'ids':[h]})
                    job['check']=(proc,t['id'],load_record(h),None,((proof>>3)+1)*8+4,time.monotonic()+_check_window(r),None)
                job['settle']=time.monotonic()+20
            service.record_guard('restart_verifying')
            return
        if time.monotonic()>=requested[5] or r!=requested[2]:raise PermissionError('Verificação expirada')
        if t['status'] in (1,2):return
        if t['status']!=0:raise PermissionError('Torrent não pausado')
        if type(t.get('homehub_verify_proof')) is not int or t.get('homehub_verify_proof')!=requested[4]:
            if time.monotonic()<job['settle']:return
            raise PermissionError('Verificação não confirmada')
        if rid!='torrents':validate_active_external_mount(h,_active_external[h],r)
        if r.get('reuse_pending'):
            if _reuse_checks.get(h) is not requested:raise PermissionError('Verificação alterada')
            nonce=_reuse_ticket(t,r,requested)
            if not nonce:raise PermissionError('Conteúdo não confirmado')
        _seed_jobs.pop(h,None)
        if job['wanted']:
            if r.get('reuse_pending'):_resume_checked(t,r,nonce)
            else:
                if 'before' in job and _complete_for_restart(t,r):
                    with authorized(t,check_capacity=False) as child:
                        if job['before']!=_reuse_snapshot(t,r,child):raise PermissionError('Conteúdo alterado')
                    _track_verified(t,r,job['before'])
                action(h,'resume')
            service.record_guard('restart_resumed')
        else:service.record_guard('restart_verified_paused')
    except Exception as exc:
        _cancel_restart(h)
        _restart_errors[h]=True
        service.record_guard('restart_blocked_'+type(exc).__name__)
