"""Bounded read-only ZIP downloads; reuse the explorer's authorized openers."""
import io
import os
import zipfile
import stat
from . import files

MAX_ITEMS = 10000
MAX_SELECTION = 200
MAX_NAMES = 2 * 1024 * 1024
CHUNK = 256 * 1024


def _external(root):
    return root.startswith(("files-external-", "torrents-external-"))


def _list(root, path, page):
    return (files.get_external_directory_with_protection if _external(root)
            else files.list_directory)(root, path, page)


def _open(root, path):
    return (files.open_external_download if _external(root) else files.open_download)(root, path)


def _name(name):
    # Avoid names that can be misinterpreted as drives or alternate streams on Windows.
    files.validate_relative_path(name)
    if any(c in name for c in ':*?"<>|') or name.endswith((' ', '.')):
        raise ValueError("Nome incompatível com extração ZIP segura")
    if name.split('.')[0].upper() in {'CON','PRN','AUX','NUL', *('COM'+str(i) for i in range(1,10)), *('LPT'+str(i) for i in range(1,10))}:
        raise ValueError("Nome reservado incompatível com ZIP")
    return name


def _entries(root, path):
    first = _list(root, path, 1)
    yield from first['entries']
    for page in range(2, first['total_pages']+1):
        data = _list(root, path, page)
        if data['total_items'] != first['total_items']:
            raise RuntimeError("A pasta mudou durante a preparação")
        yield from data['entries']


def _root_identity(root):
    if _external(root):
        from .external_root_access import open_external_directory
        opener = open_external_directory
    else:
        opener = files.open_directory
    with opener(root, '') as fd:
        meta = os.fstat(fd)
        return (meta.st_dev, meta.st_ino)


def _file_identity(stream):
    st = os.fstat(stream.fileno())
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def prepare(root, paths):
    if not isinstance(root, str) or not isinstance(paths, list) or not 1 <= len(paths) <= MAX_SELECTION:
        raise ValueError("Selecione de 1 a 200 itens")
    if any(not isinstance(p, str) or not files.validate_relative_path(p) for p in paths):
        raise ValueError("Seleção inválida")
    if len(set(paths)) != len(paths):
        raise ValueError("Seleção duplicada")
    identity = _root_identity(root)
    entries = []
    used = set()
    names_bytes = 0
    seen = set()

    def add(path, arc, kind, file_identity=None):
        nonlocal names_bytes
        key = arc.rstrip('/').casefold()
        if key in used or path in seen:
            raise RuntimeError("Itens duplicados ou pasta alterada durante a preparação")
        used.add(key); seen.add(path)
        names_bytes += len(arc.encode('utf-8'))
        if len(entries) >= MAX_ITEMS or names_bytes > MAX_NAMES:
            raise files.DirectoryTooLarge("Seleção excede o limite de 10.000 itens ou 2 MiB de nomes")
        entries.append((path, arc, kind, file_identity))

    def visit(entry, arc):
        if _root_identity(root) != identity:
            raise PermissionError("Armazenamento alterado")
        path = entry['path']
        if entry['type'] == 'directory':
            add(path, arc+'/', 'directory')
            for child in _entries(root, path):
                visit(child, arc+'/'+_name(child['path'].rsplit('/',1)[-1]))
        elif entry['type'] == 'file':
            stream, _, size = _open(root, path)
            with stream:
                ident = _file_identity(stream)
                if size != entry['size_bytes'] or size != ident[2]:
                    raise RuntimeError("Arquivo alterado durante a preparação")
                add(path, arc, 'file', ident)
        else:
            raise ValueError("Tipo não autorizado")

    # Search using the same logical parent listing as the explorer. It flattens
    # verified hh-* containers and excludes pending uploads and private names.
    for path in sorted(paths, key=lambda p:(p.count('/'),p)):
        if any(path.startswith(parent+'/') for parent in paths if parent!=path):
            continue
        parts = files.validate_relative_path(path)
        parent = '/'.join(parts[:-1])
        if len(parts)==2 and (root=='torrents' or root.startswith('torrents-external-')):
            from .torrent_presentation import managed_container
            if _external(root):
                from .external_root_access import open_external_directory
                opener=open_external_directory
            else:
                opener=files.open_directory
            if managed_container(root,parts[0],opener):
                parent=''
        entry = next((e for e in _entries(root,parent) if e['path']==path),None)
        if entry is None:
            raise FileNotFoundError("Item não autorizado ou não disponível")
        original = _name(parts[-1]); arc = original; i=2
        while arc.casefold() in used:
            arc = f"{original} ({i})"; i+=1
        visit(entry,arc)
    if _root_identity(root) != identity:
        raise PermissionError("Armazenamento alterado")
    return identity, entries


class _Sink:
    # ZipFile writes a data descriptor on non-seekable streams.
    def __init__(self):self.pending=[]
    def write(self,data):
        if data:self.pending.append(bytes(data))
        return len(data)
    def flush(self):pass
    def drain(self):
        batch,self.pending=self.pending,[]
        yield from batch


def stream_zip(root, identity, entries):
    sink = _Sink()
    archive = zipfile.ZipFile(sink, 'w', compression=zipfile.ZIP_STORED, allowZip64=True)
    try:
        for path,arc,kind,expected in entries:
            if _root_identity(root) != identity:
                raise PermissionError("Armazenamento alterado")
            if kind=='directory':
                archive.writestr(arc,b'')
                yield from sink.drain()
                continue
            stream,_,size = _open(root,path)
            with stream:
                if _file_identity(stream)!=expected:
                    raise RuntimeError("Arquivo alterado antes do download")
                with archive.open(arc,'w',force_zip64=True) as member:
                    yield from sink.drain()
                    remaining=size
                    while remaining:
                        data=stream.read(min(CHUNK,remaining))
                        if not data:raise RuntimeError("Arquivo truncado durante o download")
                        member.write(data);remaining-=len(data)
                        yield from sink.drain()
                    if _file_identity(stream)!=expected or _root_identity(root)!=identity:
                        raise RuntimeError("Arquivo ou armazenamento alterado durante o download")
                yield from sink.drain()
        archive.close()
        yield from sink.drain()
    finally:
        archive.close()
