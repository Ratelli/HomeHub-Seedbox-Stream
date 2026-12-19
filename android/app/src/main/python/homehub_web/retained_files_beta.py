"""Selection-only deletion of explicitly retained, isolated torrent data.
The original metainfo allowlist remains immutable until the entire container is removed.
"""
import os
import secrets
import stat
import time

from . import torrent_delete_beta as deletion
from . import torrent_manager_beta as m
from .filecore.services.files import validate_relative_path

_plans = {}
TTL = 120
MAX_SELECTION = 200


def is_torrent_root(root):
    return isinstance(root, str) and (root == 'torrents' or root.startswith('torrents-external-'))


def split_path(path):
    parts = validate_relative_path(path)
    if not parts or not parts[0].startswith('hh-'):
        raise PermissionError('Destino sem vinculo de torrent conhecido')
    h = m.valid_hash(parts[0][3:])
    if len(parts) < 2 or m.DIRECTORY_MARKER in parts:
        raise PermissionError('Pasta tecnica ou marcador protegido')
    return h, '/'.join(parts[1:])


def selection(root, paths):
    if not is_torrent_root(root) or not isinstance(paths, list) or not 1 <= len(paths) <= MAX_SELECTION:
        raise ValueError('Selecao invalida')
    groups = [split_path(path) for path in paths]
    h = groups[0][0]
    if any(other != h for other, _ in groups):
        raise ValueError('Selecione dados de um torrent preservado por vez')
    selected = sorted({p for _, p in groups})
    return h, [p for p in selected if not any(p.startswith(q + '/') for q in selected if q != p)]


def idle():
    from . import magnet_beta
    m.check_live()
    if m.preparation_running() or magnet_beta.running():
        raise PermissionError('Aguarde a preparacao de arquivos ou a busca magnet')


def record_for(root, h):
    idle()
    r = m.load_record(h)
    if r.get('root_id', 'torrents') != root:
        raise PermissionError('Raiz divergente')
    if deletion.inventory_for(h, r) is not None:
        raise PermissionError('Torrent ainda cadastrado; remova mantendo os dados primeiro')
    return r


def annotate(root, data):
    """Best-effort UI eligibility, not authorization. Never claim unlinked on failure."""
    if not is_torrent_root(root):
        return data
    for entry in data['entries']:
        entry['retained_delete'] = False
        entry['import_delete']=False
    if not m.service._guard.acquire(timeout=1.0):
        return data
    try:
        m.check_live()
        active = m.inventory()
        destinations = []
        hashes = set()
        for t in active:
            r = m.load_record(t['hash_string'])
            if t['download_dir'] != r['directory']:
                raise PermissionError('Inventario divergente')
            hashes.add(t['hash_string'])
            destinations.append(r['directory'].casefold().rstrip('/'))
        import re
        bound=set()
        if any(e.get('path','').startswith('Importacao-') for e in data['entries']):
            for f in m._registry_dir.glob('*.json'):
                if re.fullmatch('[a-f0-9]{40}',f.stem):
                    r=m.load_record(f.stem)
                    if r.get('root_id','torrents')==root and r.get('import_folder'):
                        bound.add(r['import_folder'])
            base=m.expected_root(root)
            for e in data['entries']:
                rel=e.get('path','')
                if (e.get('type')!='file' or not re.fullmatch(r'Importacao-[a-f0-9]{20}/[^/]+',rel)
                    or e.get('torrent_ids')!=[] or data.get('torrent_protection_available') is not True
                    or e.get('torrent_protection') not in ('protected','unlinked')):continue
                folder=rel.split('/')[0]
                target=str(base/folder).casefold().rstrip('/')
                if folder in bound or any(p==target or p.startswith(target+'/') or target.startswith(p+'/') for p in destinations):
                    e['import_bound']=True
                else:
                    e['import_delete']=True
        candidates = {}
        for entry in data['entries']:
            try:
                h, path = split_path(entry['path'])
                if h in hashes:
                    continue
                if h not in candidates:
                    r = m.load_record(h)
                    target = r['directory'].casefold().rstrip('/')
                    candidates[h] = r if r.get('root_id','torrents') == root and not any(
                        p == target or p.startswith(target+'/') or target.startswith(p+'/') for p in destinations
                    ) else None
                r = candidates[h]
                if r is None:
                    continue
                known = r['files']
                entry['retained_delete'] = bool(path in known or (path.endswith('.part') and path[:-5] in known) or any(p.startswith(path+'/') for p in known))
            except (OSError, ValueError, RuntimeError, TypeError, KeyError):
                continue
    except Exception:
        data['torrent_protection_available'] = False
        for entry in data['entries']:
            entry['retained_delete'] = False
            entry['import_delete'] = False
    finally:
        m.service._guard.release()
    return data


def chosen_manifest(manifest, paths):
    if any(p not in manifest or p == m.DIRECTORY_MARKER for p in paths):
        raise PermissionError('Selecao alterada ou protegida; atualize o explorador')
    selected = {p: s for p, s in manifest.items() if p != m.DIRECTORY_MARKER and any(p == q or p.startswith(q+'/') for q in paths)}
    if not selected:
        raise PermissionError('Nenhum dado selecionado')
    return selected


def prepare(root, paths):
    h, paths = selection(root, paths)
    with m.service._guard:
        r = record_for(root, h)
        with deletion.opened(h, r, refresh=True) as (_, fd, _, guard):
            manifest = deletion.scan(fd, r, guard)
            selected = chosen_manifest(manifest, paths)
        now = time.monotonic()
        for token, value in list(_plans.items()):
            if value[0] < now:
                _plans.pop(token, None)
        if len(_plans) >= 64:
            raise RuntimeError('Muitas confirmacoes pendentes')
        token = secrets.token_urlsafe(32)
        _plans[token] = (now+TTL, root, h, paths, deletion.signature(r, None, manifest))
        regular = [p for p,s in selected.items() if s[2] == stat.S_IFREG]
        return {'success':True, 'token':token, 'file_count':len(regular), 'directory_count':len(selected)-len(regular),
                'bytes':sum(selected[p][3] for p in regular), 'preview':sorted(selected)[:20], 'entry_count':len(selected), 'expires_seconds':TTL}


def erase_selected(fd, manifest, selected, guard, root):
    """Delete only confirmed entries using pinned directory descriptors.
    Verify every parent identity before each destructive operation.
    """
    from .filecore.services.external_root_access import verify_external_file
    ancestors = {a for p in selected for a in ('/'.join(p.split('/')[:i]) for i in range(1,len(p.split('/'))))}
    needed = set(selected) | ancestors
    children = {}
    for p in needed:
        parent, _, name = p.rpartition('/')
        children.setdefault(parent, []).append(name)

    def walk(d, prefix, chain):
        def check():
            guard()
            for parent, name, child, expected in chain:
                current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if deletion.identity(current) != expected or deletion.identity(os.fstat(child)) != expected:
                    raise PermissionError('Pasta alterada; exclusao interrompida')
                if root != 'torrents':
                    verify_external_file(root, fd, child)
        for name in sorted(children.get(prefix, [])):
            p = prefix+'/'+name if prefix else name
            expected = manifest[p]
            check()
            current = os.stat(name,dir_fd=d,follow_symlinks=False)
            if deletion.fingerprint(current) != expected:
                raise PermissionError('Entrada alterada; exclusao interrompida')
            if expected[2] == stat.S_IFDIR:
                child = os.open(name,m.storage.DIR_FLAGS,dir_fd=d)
                try:
                    ident = deletion.identity(current)
                    if deletion.identity(os.fstat(child)) != ident:
                        raise PermissionError('Pasta alterada')
                    walk(child,p,chain+[(d,name,child,ident)])
                    check()
                    if deletion.identity(os.stat(name,dir_fd=d,follow_symlinks=False)) != ident:
                        raise PermissionError('Pasta alterada')
                    if p in selected:
                        if os.listdir(child):
                            raise PermissionError('Pasta nao vazia; exclusao interrompida')
                        os.rmdir(name,dir_fd=d)
                finally:
                    os.close(child)
            elif expected[2] == stat.S_IFREG and p in selected:
                check()
                if deletion.fingerprint(os.stat(name,dir_fd=d,follow_symlinks=False)) != expected:
                    raise PermissionError('Arquivo alterado')
                os.unlink(name,dir_fd=d)
            else:
                raise PermissionError('Entrada invalida')
    walk(fd,'',[])


def execute(token):
    if not isinstance(token,str) or len(token)>128:
        raise ValueError('Confirmacao invalida')
    with m.service._guard:
        plan = _plans.pop(token,None)
        if plan is None or plan[0] < time.monotonic():
            raise PermissionError('Confirmacao expirada; prepare novamente')
        _,root,h,paths,signature = plan
        r = record_for(root,h)
        with deletion.opened(h,r) as (_,fd,_,guard):
            manifest = deletion.scan(fd,r,guard)
            if deletion.signature(r,None,manifest) != signature:
                raise PermissionError('Dados alterados; prepare novamente')
            selected = chosen_manifest(manifest,paths)
            all_data = set(selected) == set(manifest)-{m.DIRECTORY_MARKER}
            if not all_data:
                erase_selected(fd,manifest,selected,guard,root)
                guard()
                remaining = deletion.scan(fd,r,guard)
                if set(remaining) != set(manifest)-set(selected):
                    raise RuntimeError('Resultado divergente; confira os dados restantes')
        if all_data:
            # Reuse the original identity and exact-manifest deletion flow, explicitly
            # forbidding removal of a live torrent. Its second scan must match this plan.
            if len(deletion._plans) >= 64:
                raise RuntimeError('Muitas confirmacoes pendentes; tente novamente')
            internal = secrets.token_urlsafe(32)
            deletion._plans[internal] = (time.monotonic()+TTL,h,signature)
            try:
                return deletion.execute(h,internal,retained_only=True)
            finally:
                deletion._plans.pop(internal,None)
        return {'success':True,'message':'Dados selecionados excluidos definitivamente; demais dados preservados',
                'files_deleted':sum(s[2]==stat.S_IFREG for s in selected.values()),
                'logical_bytes':sum(s[3] for s in selected.values() if s[2]==stat.S_IFREG)}
