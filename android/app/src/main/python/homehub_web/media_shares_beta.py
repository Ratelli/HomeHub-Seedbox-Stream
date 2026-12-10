"""Persistent, narrowly scoped media shares; never accept an absolute client path."""
import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from .filecore.config import DATA_DIR, FILE_ROOTS, DOWNLOADS_ROOT
from .filecore.services import files, external_root_access as access, volume_registry
from .filecore.services.file_operations import check_pending_tree

STATE = DATA_DIR / 'media-shares-v1.json'
TYPES = ('all', 'V', 'A', 'P')
MAX_SHARES = 32


def base_for(root):
    if root == 'downloads':
        return DOWNLOADS_ROOT
    if root == 'files':
        return FILE_ROOTS['files']['path']
    kind, _ = access.parse_external_root(root)
    if kind != 'files':
        raise ValueError('Somente Arquivos gerais pode ser compartilhado')
    return access.external_root_path(root)


def path_for(root, relative):
    if root == 'downloads':
        if relative != '':
            raise ValueError('Compartilhe apenas a raiz Downloads do Android')
        return base_for(root)
    parts = files.validate_relative_path(relative)
    if not parts:
        raise ValueError('Selecione uma subpasta de Arquivos gerais')
    path = base_for(root).joinpath(*parts)
    if any(ord(c)<32 or c in ',#\\' for c in str(path)) or str(path)!=str(path).strip() or parts[-1]!=parts[-1].strip():
        raise ValueError('Caminho incompativel com a configuracao DLNA')
    if parts[-1].casefold() in ('torrents','torrents-externo'):
        raise ValueError('Nome reservado pelo HomeHub')
    return path


def validate(rows):
    if not isinstance(rows,list) or len(rows)>MAX_SHARES:
        raise ValueError('Registro de compartilhamentos invalido')
    ids=set(); paths=[]; names=set()
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'id','root','relative','type','volume_identity'}:
            raise ValueError('Registro de compartilhamento invalido')
        if not isinstance(row['id'],str) or not re.fullmatch(r'share-[a-f0-9]{32}',row['id']) or row['id'] in ids or row['type'] not in TYPES:
            raise ValueError('Identificador ou tipo invalido')
        if not isinstance(row['root'],str): raise ValueError('Raiz invalida')
        path=path_for(row['root'],row['relative'])
        identity=row['volume_identity']
        if row['root'] in ('files', 'downloads'):
            if identity is not None: raise ValueError('Identidade interna invalida')
        elif not isinstance(identity,str) or str(uuid.UUID(identity))!=identity or uuid.UUID(identity).version!=4:
            raise ValueError('Identidade externa invalida')
        key=tuple(p.casefold() for p in path.parts)
        if path.name.casefold() in names or any(key[:len(p)]==p or p[:len(key)]==key for p in paths):
            raise ValueError('Compartilhamento duplicado, sobreposto ou com mesmo nome')
        ids.add(row['id']); paths.append(key); names.add(path.name.casefold())
    return rows


def load():
    if STATE.is_symlink(): raise PermissionError('Registro de midia invalido')
    try:
        with STATE.open('rb') as f: raw=f.read(262145)
    except FileNotFoundError:
        return []
    if len(raw)>262144: raise ValueError('Registro de midia excede limite')
    doc=json.loads(raw)
    if not isinstance(doc,dict) or set(doc)!={'schema','shares'} or doc['schema']!=1: raise ValueError('Registro de midia invalido')
    return validate(doc['shares'])


def revision(rows):
    return hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def save(rows):
    validate(rows)
    STATE.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.shares-',dir=STATE.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump({'schema':1,'shares':rows},f,ensure_ascii=True,sort_keys=True)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp,STATE)
    finally:
        Path(tmp).unlink(missing_ok=True)


def protected_paths():
    # Include unavailable saved shares, not just active roots.
    return tuple(path_for(r['root'],r['relative']) for r in load())


def inspect(row):
    root,relative=row['root'],row['relative']
    path=path_for(root,relative)
    internal = root in ('files', 'downloads')
    if internal:
        opener=files.open_directory(root,relative)
    else:
        opener=access.open_external_directory(root,relative,expected_volume_identity=row['volume_identity'])
    with opener as fd:
        if not internal: access.verify_external_directory(root,fd)
        info=os.fstat(fd)
        if not os.path.samestat(info,path.lstat()) or path.resolve(strict=True)!=path:
            raise PermissionError('Identidade da pasta alterada')
        mount=None if internal else access._descriptor_mount_id(fd)
    return path,(row['volume_identity'],mount,info.st_dev,info.st_ino,row['type'])


def records(rows):
    roots=[]; result=[]
    for row in rows:
        path=path_for(row['root'],row['relative'])
        data=dict(id=row['id'],name='Downloads do Android' if row['root']=='downloads' else path.name,path=str(path),root=row['root'],relative=row['relative'],type=row['type'],native=False,removable=True,available=False,external=row['root'] not in ('files', 'downloads'))
        try:
            _,key=inspect(row)
            roots.append((row['id'],path,key)); data['available']=True
        except (OSError,ValueError,RuntimeError) as exc:
            data['reason']=type(exc).__name__
        result.append(data)
    return roots,result


def new_rows(rows, data):
    if not isinstance(data,dict) or data.get('confirm') is not True or data.get('expected_revision')!=revision(rows):
        raise ValueError('Configuracao alterada. Atualize e confirme novamente.')
    common={'action','confirm','expected_revision'}
    action=data.get('action')
    if action=='add' and set(data)==common|{'root','relative','type'}:
        root,relative,typ=data['root'],data['relative'],data['type']
        path_for(root,relative)
        identity=None if root in ('files', 'downloads') else volume_registry.get_registered_identity(access.parse_external_root(root)[1])
        row=dict(id='share-'+uuid.uuid4().hex,root=root,relative=relative,type=typ,volume_identity=identity)
        result=validate([*rows,row])
        if root != 'downloads':
            check_pending_tree(relative,files.pending_file_keys(root))
        inspect(row)
        return result
    if action in ('edit','remove') and set(data)==common|({'id','type'} if action=='edit' else {'id'}):
        if not any(row['id']==data['id'] for row in rows): raise ValueError('Compartilhamento nao encontrado ou nativo')
        return validate([dict(row,type=data['type']) if action=='edit' and row['id']==data['id'] else row for row in rows if action!='remove' or row['id']!=data['id']])
    raise ValueError('Operacao invalida')
