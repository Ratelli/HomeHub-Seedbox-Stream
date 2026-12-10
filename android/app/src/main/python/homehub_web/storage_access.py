import json
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path

from java import jclass

BASE_NAME = 'HomeHub-Beta'
KINDS = {'torrents': 'Torrents', 'files': 'AHS-Files'}
GIB = 1024 ** 3
FAT_LIMIT = 2 ** 32 - 1
MOUNTED = {'mounted', 'mounted_ro'}
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def permissions(ctx):
    env = jclass('android.os.Environment')
    sdk = jclass('android.os.Build$VERSION').SDK_INT
    if sdk >= 30:
        granted = bool(env.isExternalStorageManager())
        return granted, granted
    legacy = bool(env.isExternalStorageLegacy())
    read = legacy and ctx.checkSelfPermission('android.permission.READ_EXTERNAL_STORAGE') == 0
    write = legacy and ctx.checkSelfPermission('android.permission.WRITE_EXTERNAL_STORAGE') == 0
    return read, write


# A known backing filesystem is required before lifting the 4 GiB cap.
LARGE_FILE_SYSTEMS = frozenset({'f2fs', 'ext4', 'exfat', 'ntfs', 'ntfs3'})


def file_size_limit(fs):
    return None if fs in LARGE_FILE_SYSTEMS else FAT_LIMIT


def _mount_field(value):
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def _mount_rows(text):
    rows = []
    for line in text.splitlines():
        left, sep, right = line.partition(' - ')
        fields, tail = left.split(), right.split()
        if not sep or len(fields) < 6 or len(tail) < 3:
            raise ValueError('Mountinfo invalido')
        rows.append((_mount_field(fields[4]), _mount_field(fields[3]),
                     tail[0].lower(), _mount_field(tail[1])))
    return rows


def _mount_for(path, rows):
    p = str(path)
    matches = [r for r in rows if p == r[0] or p.startswith(r[0].rstrip('/') + '/')]
    if not matches:
        return None
    longest = max(len(r[0]) for r in matches)
    matches = [r for r in matches if len(r[0]) == longest]
    return matches[0] if len(matches) == 1 else None


def filesystem_from_mountinfo(uuid, path, text):
    if path is None:
        return None
    if uuid is not None and not re.fullmatch(r'[A-Za-z0-9-]{1,64}', uuid):
        return None
    rows = _mount_rows(text)
    mount = _mount_for(path, rows)
    if mount is None:
        return None
    point, mount_root, fs, source = mount
    if fs != 'sdcardfs':
        # Never infer a storage filesystem from an unrelated ancestor mount.
        if point != str(path) and not (uuid is None and point == '/storage/emulated'):
            return None
        return fs
    if uuid is None:
        # Only resolve the known primary emulated view, not adoptable or other users' volumes.
        if point != '/storage/emulated' or mount_root != '/' or source != '/data/media':
            return None
        backing = _mount_for('/data/media', rows)
        if backing is None or backing[0] != '/data' or backing[1] != '/':
            return None
    else:
        expected = '/mnt/media_rw/' + uuid
        if point != '/storage/' + uuid or mount_root != '/' or source != expected:
            return None
        backing = _mount_for(expected, rows)
        if backing is None or backing[0] != expected or backing[1] != '/':
            return None
    return backing[2]


def filesystem(uuid, path=None):
    try:
        return filesystem_from_mountinfo(uuid, path, Path('/proc/self/mountinfo').read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError):
        return None


def secondary_test_base(ctx, manager, env, public_path, uuid):
    # Android 10: use only the directory explicitly returned for this app.
    # No fallback to the internal volume or another package's directory.
    expected = public_path / 'Android' / 'data' / str(ctx.getPackageName()) / 'files'
    try:
        for directory in ctx.getExternalFilesDirs(None):
            if directory is None:
                continue
            candidate = Path(str(directory.getAbsolutePath()))
            if candidate != expected:
                continue
            volume = manager.getStorageVolume(directory)
            if (volume is None or volume.isPrimary() or str(volume.getUuid()) != uuid
                    or str(env.getExternalStorageState(directory)) not in MOUNTED):
                continue
            if candidate.resolve(strict=True) == expected and candidate.is_dir():
                return candidate
    except Exception:
        pass
    return None


def discover(ctx):
    env = jclass('android.os.Environment')
    file_class = jclass('java.io.File')
    sdk = jclass('android.os.Build$VERSION').SDK_INT
    read, write = permissions(ctx)
    manager = ctx.getSystemService('storage')
    found = manager.getStorageVolumes()
    records = []
    seen = set()
    for i in range(found.size()):
        vol = found.get(i)
        primary = bool(vol.isPrimary())
        uuid = None if primary else vol.getUuid()
        if not primary and (uuid is None or not re.fullmatch(r'[A-Za-z0-9-]{1,64}', str(uuid))):
            continue  # no stable public identifier, never guess a path
        uuid = None if primary else str(uuid)
        key = 'internal' if primary else 'external-' + uuid
        if key in seen:
            raise RuntimeError('Duplicate storage identifier')
        seen.add(key)
        state = str(vol.getState())
        path = None
        if state in MOUNTED:
            if primary:
                candidate = Path(str(env.getExternalStorageDirectory().getAbsolutePath()))
            elif sdk >= 30:
                directory = vol.getDirectory()
                candidate = Path(str(directory.getAbsolutePath())) if directory is not None else None
            else:
                candidate = Path('/storage') / uuid
            # Do not fall back to app-specific storage or other apps' directories.
            if candidate is not None and candidate.is_absolute():
                if not primary and candidate != Path('/storage') / uuid:
                    candidate = None
                if candidate is not None:
                    try:
                        if str(env.getExternalStorageState(file_class(str(candidate)))) in MOUNTED:
                            path = candidate.resolve(strict=True)
                            if not primary and path != candidate:
                                path = None
                    except (OSError, RuntimeError):
                        pass
        fs = filesystem(uuid, path)
        readable = bool(path and read and os.access(path, os.R_OK | os.X_OK))
        writable = bool(path and write and state == 'mounted' and os.access(path, os.W_OK | os.X_OK))
        access_scope = 'public'
        metrics_path = path
        if not primary and sdk == 29:
            # Test-only scope. Never write to a public secondary path on API 29.
            access_scope = 'app_specific_test'
            path = secondary_test_base(ctx, manager, env, path, uuid) if path is not None else None
            readable = bool(path and os.access(path, os.R_OK | os.X_OK))
            writable = bool(path and state == 'mounted' and os.access(path, os.W_OK | os.X_OK))
        records.append({'access_scope': access_scope, 'metrics_path': metrics_path, 'id': key, 'volume_id': uuid, 'type': 'internal' if primary else 'external',
                        'name': 'Armazenamento interno' if primary else 'Armazenamento externo',
                        'state': state, 'path': path, 'filesystem': fs,
                        'max_file_size_bytes': file_size_limit(fs),
                        'readable': readable, 'writable': writable})
    return records


def metrics(path):
    empty = dict(available=False, total_gib=None, used_gib=None, free_gib=None, used_percent=None, status='unavailable')
    if path is None:
        return empty
    try:
        stats = jclass('android.os.StatFs')(str(path))
        total, free = stats.getTotalBytes(), stats.getAvailableBytes()
        if total <= 0 or not 0 <= free <= total:
            return empty
        percent = round((total - free) / total * 100, 2)
        return dict(available=True, total_gib=round(total/GIB, 2), used_gib=round((total-free)/GIB, 2),
                    free_gib=round(free/GIB, 2), used_percent=percent,
                    status='critical' if percent >= 90 else 'warning' if percent >= 75 else 'normal')
    except Exception:
        return empty


def public_volume(record, internal=None):
    data = {k: v for k, v in record.items() if k not in ('path', 'metrics_path')}
    data.update(internal if record['type'] == 'internal' and internal is not None else metrics(record['metrics_path']))
    return data


def snapshot(ctx, internal):
    try:
        records = discover(ctx)
        volumes = [public_volume(record, internal) for record in records]
        return {'available': any(v.get('available') for v in volumes), 'discovery_available': True, 'volumes': volumes}
    except Exception:
        return {'available': False, 'discovery_available': False, 'volumes': []}


def root_id(record, kind):
    return kind if record['type'] == 'internal' else kind + '-' + record['id']


@contextmanager
def open_directory(base, components):
    fd = os.open(base, DIR_FLAGS)
    try:
        for component in components:
            child = os.open(component, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def root_catalog(records):
    roots = []
    for record in records:
        for kind, folder in KINDS.items():
            available = False
            if record['readable'] and record['path'] is not None:
                try:
                    with open_directory(record['path'], [BASE_NAME, folder]) as fd:
                        with os.scandir(fd) as entries:
                            next(entries, None)
                    available = True
                except OSError:
                    pass
            roots.append({'id': root_id(record, kind), 'name': 'Torrents' if kind == 'torrents' else 'Arquivos gerais',
                          'volume_id': record['id'], 'kind': kind, 'external': record['type'] == 'external',
                          'available': available, 'read_only': True, 'can_download': False,
                          'can_upload': False, 'can_create_directory': False, 'can_copy': False,
                          'can_move': False, 'can_rename': False, 'can_delete': False,
                          'max_file_size_bytes': record['max_file_size_bytes']})
    return roots


def parts(relative):
    if not isinstance(relative, str) or len(relative) > 4096 or '\\' in relative or any(ord(c) < 32 for c in relative):
        raise ValueError('Caminho invalido')
    if relative == '':
        return []
    result = relative.split('/')
    if len(result) > 64 or any(p in ('', '.', '..') or len(p.encode('utf-8')) > 255 for p in result):
        raise ValueError('Caminho invalido')
    return result


def list_at(base, folder, relative, page):
    segments = parts(relative)
    if folder not in KINDS.values() or type(page) is not int or not 1 <= page <= 10000:
        raise ValueError('Raiz ou pagina invalida')
    with open_directory(base, [BASE_NAME, folder, *segments]) as fd:
        entries = []
        with os.scandir(fd) as scan:
            for index, entry in enumerate(scan):
                if index >= 10000:
                    raise ValueError('Diretorio excede 10000 entradas')
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                is_dir = stat.S_ISDIR(info.st_mode)
                if not is_dir and not stat.S_ISREG(info.st_mode):
                    continue
                if any(ord(c) < 32 for c in entry.name) or '\\' in entry.name:
                    continue
                entries.append({'name': entry.name, 'path': '/'.join([*segments, entry.name]),
                                'type': 'directory' if is_dir else 'file', 'size_bytes': None if is_dir else info.st_size,
                                'modified_at': int(info.st_mtime)})
        entries.sort(key=lambda e: (e['type'] != 'directory', e['name'].casefold(), e['name']))
        total = len(entries)
        pages = max(1, (total + 99) // 100)
        if page > pages:
            raise ValueError('Pagina inexistente')
        return {'available': True, 'path': relative, 'parent': '/'.join(segments[:-1]) if segments else None,
                'page': page, 'total_pages': pages, 'total_items': total, 'entries': entries[(page-1)*100:page*100]}


def list_directory(ctx, requested, relative, page):
    for record in discover(ctx):
        for kind, folder in KINDS.items():
            if root_id(record, kind) != requested:
                continue
            if not record['readable'] or record['path'] is None:
                raise PermissionError('Armazenamento nao autorizado')
            before = record['path'].stat()
            result = list_at(record['path'], folder, relative, page)
            after = next((r for r in discover(ctx) if r['id'] == record['id']), None)
            if not after or not after['readable'] or after['path'] != record['path']:
                raise PermissionError('Armazenamento alterado durante a consulta')
            now = after['path'].stat()
            if (before.st_dev, before.st_ino) != (now.st_dev, now.st_ino):
                raise PermissionError('Volume alterado durante a consulta')
            result['root'] = requested
            return result
    raise PermissionError('Raiz nao autorizada')


def prepare_at(base):
    # No web route calls this function. Only explicit local Android action.
    with open_directory(base, []) as fd:
        try:
            os.mkdir(BASE_NAME, 0o755, dir_fd=fd)
        except FileExistsError:
            pass
        parent = os.open(BASE_NAME, DIR_FLAGS, dir_fd=fd)
        try:
            for name in KINDS.values():
                try:
                    os.mkdir(name, 0o755, dir_fd=parent)
                except FileExistsError:
                    pass
                # Refuse links or non-directories, never replace anything.
                child = os.open(name, DIR_FLAGS, dir_fd=parent)
                os.close(child)
        finally:
            os.close(parent)


def prepare(ctx):
    # Explicit local Android action, never a web endpoint.
    from .filecore.runtime import prepare as prepare_registered
    return prepare_registered(ctx)
