"""Explicit deletion of known isolated torrent payloads, never daemon recursive delete."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import time
from contextlib import contextmanager
from . import torrent_manager_beta as m

_plans = {}
TTL = 120


def identity(st):
    return (st.st_dev, st.st_ino, stat.S_IFMT(st.st_mode))


def fingerprint(st):
    return (*identity(st), st.st_size, st.st_mtime_ns, st.st_nlink)


def guard_path(root_id, root, fd, name, child):
    if not os.path.samestat(os.fstat(fd), root.lstat()) or not os.path.samestat(os.fstat(child), (root/name).lstat()):
        raise PermissionError('Raiz ou pasta alterada')
    if root_id != 'torrents':
        from .filecore.services.external_root_access import verify_external_file
        verify_external_file(root_id, fd, child)


def inventory_for(h, r):
    # Verify all registered paths, not only this torrent. No shared or overlapping destination.
    target = r['directory'].casefold().rstrip('/')
    found = None
    for t in m.inventory():
        other = m.load_record(t['hash_string'])
        if t['download_dir'] != other['directory']:
            raise PermissionError('Inventario com destino divergente')
        p = other['directory'].casefold().rstrip('/')
        if t['hash_string'] == h:
            if t['status'] != 0 or t['metadata_percent_complete'] != 1:
                raise PermissionError('Pause o torrent e aguarde os metadados')
            detail = m.find(h, ['id','hash_string','files','download_dir','status','metadata_percent_complete'])
            if detail['id'] != t['id'] or detail['download_dir'] != r['directory'] or detail['status'] != 0 or detail['metadata_percent_complete'] != 1:
                raise PermissionError('Torrent alterado')
            files = detail['files']
            if not isinstance(files,list) or len(files)!=len(r['files']) or {f['name']:f['length'] for f in files}!=r['files']:
                raise PermissionError('Metadados divergentes')
            found = t['id']
        elif p == target or p.startswith(target+'/') or target.startswith(p+'/'):
            raise PermissionError('Destino compartilhado com outro torrent')
    return found


@contextmanager
def opened(h, r, *, refresh=False):
    rid=r.get('root_id','torrents'); name=m.bound_folder(r,h); vi=r.get('volume_identity')
    with m.root_directory(rid,vi) as (root, fd):
        if str(root/name)!=r['directory']:
            raise PermissionError('Destino divergente')
        with m.open_child(rid,root,fd,name,vi) as child:
            def guard():
                guard_path(rid,root,fd,name,child)
            guard()
            if refresh and r.get('directory_marker') is not None:
                m.refresh_directory_identity(r,child,enroll=False)
            if r.get('marker_pending'):raise PermissionError('Identidade pendente')
            if r.get('directory_marker') is not None:m.read_directory_marker(child,r['directory_marker'])
            st=os.fstat(child)
            if r.get('directory_identity')!=[st.st_dev,st.st_ino]:
                raise PermissionError('Identidade da pasta divergente')
            yield fd,child,name,guard


def scan(fd, r, guard):
    # validate_tree rejects links, unexpected names, special files, oversize payloads.
    m.validate_tree(fd,r['files'],r.get('directory_marker'))
    result={}
    def walk(d, prefix):
        guard()
        with os.scandir(d) as it:
            for e in it:
                st=e.stat(follow_symlinks=False); p=prefix+e.name
                if stat.S_ISDIR(st.st_mode):
                    sub=os.open(e.name,m.storage.DIR_FLAGS,dir_fd=d)
                    try:
                        if identity(st)!=identity(os.fstat(sub)):
                            raise PermissionError('Pasta alterada')
                        result[p]=fingerprint(st)
                        walk(sub,p+'/')
                    finally: os.close(sub)
                elif stat.S_ISREG(st.st_mode) and st.st_nlink==1:
                    result[p]=fingerprint(st)
                else: raise PermissionError('Arquivo inesperado')
                if len(result)>m.MAX_FILES*66: raise PermissionError('Arvore excede limite')
    walk(fd,'')
    # Recheck manifest against allowlist even if changed between scans.
    allowed={**r['files'],**{p+'.part':s for p,s in r['files'].items()}}
    if r.get('directory_marker') is not None:allowed[m.DIRECTORY_MARKER]=len(m.marker_bytes(r['directory_marker']))
    dirs={ '/'.join(p.split('/')[:i]) for p in r['files'] for i in range(1,len(p.split('/'))) }
    for p,s in result.items():
        if s[2]==stat.S_IFDIR:
            if p not in dirs: raise PermissionError('Pasta inesperada')
        elif p not in allowed or s[3]>allowed[p] or s[5]!=1: raise PermissionError('Arquivo inesperado')
    if 'import_folder' in r:
        files={p:s[3] for p,s in result.items() if s[2]==stat.S_IFREG and p!=m.DIRECTORY_MARKER}
        # Transmission may append .part after a failed piece check. Bind the
        # plan to the actual filename, with exactly one full-length candidate.
        matched=set()
        for original,length in r['files'].items():
            alt=original+'.part'
            candidates=[k for k in (original,alt) if k in files]
            if len(candidates)!=1 or alt in r['files'] or candidates[0] in matched:
                raise PermissionError('Arquivo ausente ou conflito entre original e .part.')
            actual=candidates[0]
            if files[actual]!=length:raise PermissionError('Tamanho divergente na importação.')
            matched.add(actual)
        if matched!=set(files):raise PermissionError('Arquivos extras na importação.')
    guard()
    return result


def signature(r, torrent_id, manifest):
    return hashlib.sha256(json.dumps([r,torrent_id,manifest],sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _allow_import(h,r,tid):
    if 'import_folder' not in r:return False
    m.bound_folder(r,h)
    if tid is None or r.get('seed_only') is not True or h in m._seed_jobs:
        raise PermissionError('Pause o torrent importado antes de excluir seus arquivos.')
    if r.get('root_id','torrents')!='torrents' and not r.get('directory_marker'):
        raise PermissionError('Identidade da pasta externa não confirmada.')
    for f in m._registry_dir.glob('*.json'):
        if f.stem==h or len(f.stem)!=40:continue
        other=m.load_record(m.valid_hash(f.stem))
        if other['directory'].casefold().rstrip('/')==r['directory'].casefold().rstrip('/'):
            raise PermissionError('Outra importação usa essa pasta.')
    return True

def prepare(h):
    m.valid_hash(h)
    with m.service._guard:
        m.ensure_not_preparing(h)
        m.check_live(); r=m.load_record(h); tid=inventory_for(h,r)
        imported=_allow_import(h,r,tid)
        with opened(h,r,refresh=True) as (_, child, _, guard):
            manifest=scan(child,r,guard)
        now=time.monotonic()
        for k,v in list(_plans.items()):
            if v[0]<now: _plans.pop(k,None)
        if len(_plans)>=64: raise RuntimeError('Muitas confirmacoes pendentes')
        token=secrets.token_urlsafe(32)
        _plans[token]=(now+TTL,h,signature(r,tid,manifest))
        files=[p for p,s in manifest.items() if s[2]==stat.S_IFREG and p!=m.DIRECTORY_MARKER]
        return {'success':True,'imported':imported,'token':token,'hash':h,'registered':tid is not None,'root_id':r.get('root_id','torrents'), 'file_count':len(files),'bytes':sum(manifest[p][3] for p in files),'files':sorted(files),'expires_seconds':TTL}


def erase(fd,manifest,guard):
    # Pinned descriptors, no following symlinks, exact files only, no shutil.rmtree.
    def walk(d,prefix):
        with os.scandir(d) as it: names=sorted((e.name for e in it),key=lambda name:(not prefix and name==m.DIRECTORY_MARKER,name))
        for name in names:
            guard(); p=prefix+name
            if p not in manifest: raise PermissionError('Entrada nova; exclusao interrompida')
            expected=manifest[p]; st=os.stat(name,dir_fd=d,follow_symlinks=False)
            if fingerprint(st)!=expected: raise PermissionError('Entrada alterada; exclusao interrompida')
            if expected[2]==stat.S_IFDIR:
                sub=os.open(name,m.storage.DIR_FLAGS,dir_fd=d)
                try:
                    if identity(os.fstat(sub))!=identity(st): raise PermissionError('Pasta alterada')
                    walk(sub,p+'/')
                    guard()
                    if identity(os.stat(name,dir_fd=d,follow_symlinks=False))!=identity(os.fstat(sub)):
                        raise PermissionError('Pasta alterada')
                    os.rmdir(name,dir_fd=d)
                finally: os.close(sub)
            elif expected[2]==stat.S_IFREG:
                guard()
                if fingerprint(os.stat(name,dir_fd=d,follow_symlinks=False))!=expected: raise PermissionError('Arquivo alterado')
                os.unlink(name,dir_fd=d)
            else: raise PermissionError('Entrada invalida')
    walk(fd,'')


def execute(h,token,*,retained_only=False,confirm_import=False):
    m.valid_hash(h)
    if not isinstance(token,str) or len(token)>128: raise ValueError('Confirmacao invalida')
    with m.service._guard:
        m.ensure_not_preparing(h)
        m.check_live(); p=_plans.pop(token,None)
        if p is None or p[0]<time.monotonic() or p[1]!=h: raise PermissionError('Confirmacao expirada; prepare novamente')
        r=m.load_record(h); tid=inventory_for(h,r)
        if _allow_import(h,r,tid) and (retained_only or confirm_import is not True):
            raise PermissionError('Confirme a exclusão permanente do conteúdo importado.')
        if retained_only and tid is not None:
            raise PermissionError('Torrent ainda cadastrado; exclusao bloqueada')
        with opened(h,r) as (fd,child,name,guard):
            manifest=scan(child,r,guard)
            if p[2]!=signature(r,tid,manifest): raise PermissionError('Plano alterado; prepare novamente')
            if tid is not None:
                # Never ask Transmission to delete local data. Reconcile before touching files.
                m._remember(h,r,False)
                m._cancel_restart(h)
                m.service._rpc('torrent_remove',{'ids':[h],'delete_local_data':False})
                if inventory_for(h,r) is not None: raise RuntimeError('Remocao nao confirmada; dados preservados')
                m._active_external.pop(h,None)
            if scan(child,r,guard)!=manifest: raise PermissionError('Dados alterados; prepare novamente')
            erase(child,manifest,guard)
            guard()
            # open_child/root_directory verify their descriptors on exit: remove root only after exiting child context.
            if os.listdir(child): raise RuntimeError('Pasta nao vazia; vinculo preservado')
        # Reopen root and verify empty target identity before removing the isolated directory.
        rid=r.get('root_id','torrents'); vi=r.get('volume_identity')
        with m.root_directory(rid,vi) as (root,fd):
            with m.open_child(rid,root,fd,name,vi) as child:
                guard_path(rid,root,fd,name,child)
                st=os.fstat(child)
                if r.get('directory_identity')!=[st.st_dev,st.st_ino] or os.listdir(child): raise PermissionError('Pasta alterada; vinculo preservado')
            if not os.path.samestat(os.fstat(fd),root.lstat()) or identity(os.stat(name,dir_fd=fd,follow_symlinks=False))!=identity(st): raise PermissionError('Pasta alterada')
            os.rmdir(name,dir_fd=fd)
        m.registry_path(h).unlink()
        return {'success':True,'message':'Dados conhecidos excluidos definitivamente','files_deleted':sum(s[2]==stat.S_IFREG and p!=m.DIRECTORY_MARKER for p,s in manifest.items()),'logical_bytes':sum(s[3] for p,s in manifest.items() if s[2]==stat.S_IFREG and p!=m.DIRECTORY_MARKER)}


def retained():
    with m.service._guard:
        m.check_live(); active={t['hash_string'] for t in m.inventory()}; result=[]
        for p in sorted(m._registry_dir.glob('*.json'))[:256]:
            h=p.stem
            if h in active: continue
            try:
                r=m.load_record(m.valid_hash(h))
                result.append({'hash':h,'root_id':r.get('root_id','torrents'),'name':next(iter(r['files']),h).split('/')[0]})
            except (ValueError,PermissionError,RuntimeError,OSError,KeyError): continue
        return {'success':True,'retained':result}
