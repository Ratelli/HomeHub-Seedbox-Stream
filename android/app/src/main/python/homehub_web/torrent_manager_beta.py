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
MAX_FILES = 512
METADATA_LIMIT = 2**63 - 1
RESERVE = 256*1024**2
SUMMARY = ['id','hash_string','name','status','percent_done','rate_download','rate_upload','total_size','left_until_done','error','error_string','download_dir','metadata_percent_complete']
_registry_dir = None
_context = None
# In-memory mount authorization, never persisted or automatically restored.
_active_external = {}
_startup_resume = []
DIRECTORY_MARKER = '.homehub-torrent-id'


def component(raw):
    if not isinstance(raw, bytes): raise ValueError('Nome invalido')
    s=raw.decode('utf-8','strict')
    if (not s or s in ('.','..') or s != s.strip() or s.endswith('.') or len(raw)>240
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
        if not isinstance(entries,list) or not 1<=len(entries)<=MAX_FILES: raise ValueError('Limite de 512 arquivos')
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


def load_record(h):
    p=registry_path(h)
    if p.is_symlink() or not p.is_file(): raise PermissionError('Torrent sem vinculo autorizado')
    data=json.loads(p.read_text(encoding='utf-8'))
    if data.get('hash')!=h or not isinstance(data.get('files'),dict) or not isinstance(data.get('directory'),str): raise RuntimeError('Vinculo invalido')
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
    if data['directory'] != str(expected_root(root_id) / ('hh-' + h)):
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
        target=root/('hh-'+h)
        if str(target)!=r['directory']:
            raise PermissionError('Destino externo registrado divergente')
        with open_child(rid,root,fd,'hh-'+h,r['volume_identity']) as child:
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
            name='hh-'+h; target=root/name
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
    _preparation_results.clear()
    global _registry_dir,_context
    _context=context
    _active_external.clear()
    _startup_resume.clear()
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
                target=root/('hh-'+h)
                with open_child(rid,root,fd,'hh-'+h,r['volume_identity']) as child:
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
    _startup_resume.extend(t['hash_string'] for t in items)
    return len(items)


def resume_startup_pending():
    # Called by the existing five-second maintenance worker; no extra service.
    if not service._guard.acquire(blocking=False):
        return
    try:
        if service._process is None or service._process.poll() is not None:
            _startup_resume.clear()
            return
        if preparation_running() or not _startup_resume:
            return
        # One managed resume per tick, so external preallocation is serialized.
        h = _startup_resume.pop(0)
        try:
            t = find(h)
            if t['status'] == 0:
                action(h, 'resume')
        except Exception as exc:
            service.record_guard('startup_resume_blocked_'+type(exc).__name__)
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


def capacity(fd,extra=0,root_id='torrents'):
    # Deliberately conservative: count full sizes of registered torrents, not just remaining bytes.
    total=extra
    for t in inventory(['id','hash_string']):
        record=load_record(t['hash_string'])
        if record.get('root_id','torrents')==root_id:
            total+=record['total']
    s=os.fstatvfs(fd)
    if total+RESERVE>s.f_bavail*s.f_frsize: raise ValueError('Espaco insuficiente para reserva conservadora dos torrents')


@contextmanager
def authorized(t, *, check_capacity=True):
    h=t['hash_string']; r=load_record(h)
    if t['download_dir']!=r['directory'] or t['metadata_percent_complete']!=1:raise PermissionError('Destino ou metadados divergentes')
    root_id=r.get('root_id','torrents')
    with root_directory(root_id,r.get('volume_identity')) as (root,fd):
        validate_file_sizes(r['files'], destination_file_limit(root_id))
        name='hh-'+h; target=root/name
        if str(target)!=r['directory']:raise PermissionError('Destino fora da raiz autorizada')
        with open_child(root_id,root,fd,name,r.get('volume_identity')) as child:
            if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(fd),root.lstat()):raise PermissionError('Diretorio alterado')
            detail=find(h,['id','hash_string','files','download_dir','status','metadata_percent_complete'])
            if detail['id']!=t['id'] or detail['download_dir']!=str(target) or detail['metadata_percent_complete']!=1 or detail['status']!=0:raise PermissionError('Torrent nao pausado ou alterado')
            fs=detail['files']
            if not isinstance(fs,list) or len(fs)!=len(r['files']) or {f['name']:f['length'] for f in fs}!=r['files']:raise PermissionError('Arquivos RPC divergentes do metainfo')
            refresh_directory_identity(r,child,enroll=True)
            if not os.path.samestat(os.fstat(child),target.lstat()) or not os.path.samestat(os.fstat(fd),root.lstat()):raise PermissionError('Diretorio alterado')
            if check_capacity:capacity(fd,root_id=root_id)
            yield child




def confirm_new_paused(h, target):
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
                with authorized(t):pass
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


def selected_indices(selection, count):
    if selection is None:return list(range(count))
    if (not isinstance(selection,list) or not 1<=len(selection)<=count
            or any(type(i) is not int or not 0<=i<count for i in selection)
            or len(set(selection))!=len(selection)):
        raise ValueError('Selecione pelo menos um arquivo; indices invalidos')
    return sorted(selection)


def confirm_selection(h, target, m, wanted):
    detail=find(h,['id','hash_string','status','download_dir','metadata_percent_complete','files','file_stats'])
    fs,stats=detail.get('files'),detail.get('file_stats')
    if (detail.get('status')!=0 or detail.get('download_dir')!=str(target)
            or detail.get('metadata_percent_complete')!=1 or not isinstance(fs,list)
            or not isinstance(stats,list) or len(fs)!=len(m['files']) or len(stats)!=len(fs)
            or [(f.get('name'),f.get('length')) for f in fs]!=list(m['files'].items())
            or any(type(s.get('wanted')) is not bool for s in stats)
            or [i for i,s in enumerate(stats) if s['wanted']]!=wanted):
        service.record_guard('add_selection_unconfirmed')
        raise RuntimeError('Selecao nao confirmada; consulte o torrent pausado em Arquivos')


def add(content, root_id='torrents', selection=None, expected_hash=None):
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
            capacity(fd,m['total'],root_id)
            m['root_id']=root_id
            if identity is not None: m['volume_identity']=identity
            name='hh-'+h
            # Exclusive new directory. No adoption or deletion of any existing files.
            with os.scandir(fd) as entries:
                if any(e.name.casefold()==name for e in entries):raise FileExistsError('Destino existente; sem sobrescrita')
            os.mkdir(name,0o700,dir_fd=fd)
            target=root/name
            with open_child(root_id,root,fd,name,identity) as child:
                st=os.fstat(child)
                if not os.path.samestat(st,target.lstat()):raise PermissionError('Diretorio alterado')
                m['directory_identity']=[st.st_dev,st.st_ino]
            if not os.path.samestat(os.fstat(fd),root.lstat()):raise PermissionError('Raiz alterada')
            m['directory']=str(target)
            service._write_json(registry_path(h),m)
            with open_child(root_id,root,fd,name,identity) as child:
                st=os.fstat(child)
                if [st.st_dev,st.st_ino]!=m['directory_identity'] or not os.path.samestat(st,target.lstat()):
                    raise PermissionError('Destino alterado antes do cadastro')
            # Send the mutating request exactly once. A lost reply is not proof of failure.
            reply = None
            try:
                params={'metainfo':base64.b64encode(content).decode('ascii'),'download_dir':str(target),'paused':True}
                if unwanted:params['files_unwanted']=unwanted
                reply = service._rpc('torrent_add',params)
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                pass
            t = confirm_new_paused(h, target)
            service.enforce_torrent_limits(h)
            confirm_selection(h,target,m,wanted)
            service.record_guard('add_selection_confirmed',0)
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
    _startup_resume.clear()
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
                try:found.append(os.stat(name,dir_fd=fd,follow_symlinks=False))
                except FileNotFoundError:pass
            if len(found)!=1 or not stat.S_ISREG(found[0].st_mode) or found[0].st_nlink!=1 or found[0].st_size!=size or found[0].st_dev!=os.fstat(child).st_dev:
                raise PermissionError('Preparacao incompleta ou arquivo divergente')
        finally:os.close(fd)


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


def read_preparation_plan(t, record):
    detail = find(t['hash_string'], ['id','hash_string','status','download_dir',
                  'metadata_percent_complete','files','file_stats','piece_size','piece_count'])
    if (detail['id'] != t['id'] or detail['status'] != 0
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
                try:service._rpc('torrent_start',{'ids':[h]})
                except Exception:
                    stop_external(h)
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


def begin_preparation(t,r):
    global _preparation
    if preparation_running():raise ValueError('Ja existe uma preparacao externa em andamento')
    h=t['hash_string'];rid=r['root_id']
    with authorized(t,check_capacity=False) as child:
        # Snapshot the record after authorized() has enrolled/refreshed identity.
        r=load_record(h)
        token=mount_token(rid,child)
        plan=read_preparation_plan(t,r)
        counts={k:plan[k] for k in ('wanted_count','boundary_count','skipped_count')}
        job={'hash':h,'process':service._process,'cancel':threading.Event(),'bytes':0,
             'total':sum(plan['files'].values()),'plan':plan,'counts':counts}
    _preparation_results.pop(h,None)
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



def action(h,command):
    valid_hash(h)
    if command not in ('pause','resume','verify','remove_keep'):raise ValueError('Acao invalida')
    with service._guard:
        check_live(); t=find(h); r=load_record(h)
        if h in _startup_resume:
            _startup_resume.remove(h)
        root_id=r.get('root_id','torrents')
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
                with authorized(t) as child:
                    if command == 'resume':
                        service.read_resource_limits()
                        service.enforce_torrent_limits(h)
                    if root_id!='torrents':
                        _active_external[h]=mount_token(root_id,child)
                    service._rpc('torrent_start' if command=='resume' else 'torrent_verify',ids)
            except Exception as exc:
                service.record_guard('action_'+command+'_failed_'+type(exc).__name__)
                if h in _active_external:
                    stop_external(h)
                raise
        service.record_guard('action_'+command+'_sent')
        return {'success':True,'message':'Comando enviado; consulte o estado atualizado'}


def listing():
    with service._guard:
        check_live()
        # Do not expose internal paths.
        result=[]
        for t in inventory(SUMMARY+['eta','uploaded_ever','downloaded_ever','upload_ratio','peers_connected','size_when_done','tracker_stats','peers_getting_from_us','seconds_seeding','is_stalled']):
            record=load_record(t['hash_string'])
            row={k:v for k,v in t.items() if k not in ('download_dir','tracker_stats')}
            trackers=t.get('tracker_stats')
            counts=[x['seeder_count'] for x in trackers if isinstance(x,dict) and type(x.get('seeder_count')) is int and x['seeder_count']>=0] if isinstance(trackers,list) else []
            row['seed_count']=max(counts) if counts else None
            row['root_id']=record.get('root_id','torrents')
            row['preparation']=preparation_status(t['hash_string'])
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
