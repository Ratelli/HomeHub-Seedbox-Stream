"""Read-only logical view. Never move data or reinterpret client paths."""
import os
import re
import stat
from collections import Counter

from . import files


def is_import(name):
    return bool(re.fullmatch(r'Importacao-[0-9a-f]{20}',name))

def managed_container(root, name, opener):
    if is_import(name):
        try:
            with opener(root,name) as fd:
                return stat.S_ISDIR(os.fstat(fd).st_mode)
        except (OSError,ValueError,RuntimeError):
            return False
    from homehub_web import torrent_manager_beta as manager
    if not re.fullmatch(r'hh-[a-f0-9]{40}', name):
        return False
    try:
        record = manager.load_record(name[3:])
        if record.get('root_id', 'torrents') != root:
            return False
        if root == 'torrents':
            with opener(root, name) as fd:
                st = os.fstat(fd)
                return record.get('directory_identity') == [st.st_dev, st.st_ino]
        from . import external_root_access as access
        if not record.get('directory_marker') or record.get('marker_pending'):
            return False
        with access.open_external_directory(root, name, expected_volume_identity=record['volume_identity']) as fd:
            manager.read_directory_marker(fd, record['directory_marker'])
            access.verify_external_directory(root, fd)
            return True
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError):
        return False


def flatten_entries(root, entries, opener, *, hidden_names=()):
    result = []
    scanned = len(entries)
    for entry in entries:
        name = entry['name']
        if entry['type'] != 'directory' or not managed_container(root, name, opener):
            result.append(entry)
            continue
        # Verify again inside the listing descriptor, not merely a prior path lookup.
        from homehub_web import torrent_manager_beta as manager
        try:
            imported=is_import(name)
            child_opener=opener
            if not imported:
                record=manager.load_record(name[3:])
                if record.get('root_id','torrents')!=root:raise PermissionError()
                if root!='torrents':
                    from . import external_root_access as access
                    from functools import partial
                    child_opener=partial(access.open_external_directory,expected_volume_identity=record['volume_identity'])
            if root!='torrents':
                from . import external_root_access as access
            children=[]
            with child_opener(root,name) as fd:
                st=os.fstat(fd)
                if not imported:
                    if root=='torrents':
                        if record.get('directory_identity')!=[st.st_dev,st.st_ino]:raise PermissionError()
                    else:manager.read_directory_marker(fd,record['directory_marker'])
                if root!='torrents':access.verify_external_directory(root,fd)
                with os.scandir(fd) as directory:
                    for child in directory:
                        scanned += 1
                        if scanned > files.MAX_DIRECTORY_ENTRIES:
                            raise files.DirectoryTooLarge('Diretorio excede o limite de listagem')
                        try:
                            path = name + '/' + child.name
                            files.validate_relative_path(path)
                            if path.casefold() in hidden_names:
                                continue
                            meta = child.stat(follow_symlinks=False)
                        except (ValueError, FileNotFoundError):
                            continue
                        if stat.S_ISDIR(meta.st_mode):
                            kind = 'directory'
                        elif stat.S_ISREG(meta.st_mode):
                            kind = 'file'
                        else:
                            continue
                        children.append(dict(name=child.name, path=path, type=kind,
                                             size_bytes=meta.st_size if kind=='file' else None,
                                             modified_at=int(meta.st_mtime)))
                if root != 'torrents':
                    access.verify_external_directory(root, fd)
            result.extend(children)
        except files.DirectoryTooLarge:
            raise
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):
            result.append(entry)  # fail visible, never hide unverified content
    counts = Counter(e['name'].casefold() for e in result)
    for e in result:
        if counts[e['name'].casefold()] > 1 and '/' in e['path']:
            e['name'] += ' [' + e['path'].split('/')[0].split('-')[-1][:8] + ']'
    return result
