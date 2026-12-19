from pathlib import Path
import os
from homehub_web import storage_access as native
from homehub_web.filecore.config import FILE_ROOTS
PUBLIC_STORAGE_DIR = Path("/storage")
# Android 10 test scope only; newer versions require a separate validation.
BETA_EXTERNAL_SUFFIX = Path("Android/data/com.homehub.seedboxstream/files/HomeHub-Beta")
_context = None

def configure(ctx):
    global _context
    if str(ctx.getPackageName()) != "com.homehub.seedboxstream":
        raise RuntimeError("Unexpected package")
    _context = ctx

def records():
    if _context is None:
        raise RuntimeError("Storage context unavailable")
    return native.discover(_context)

def internal_base(writable=False):
    record = next((r for r in records() if r["id"] == "internal"), None)
    expected = FILE_ROOTS["files"]["path"].parent.parent
    if (not record or record["path"] != expected or not record["readable"]
            or (writable and not record["writable"])):
        raise PermissionError("Armazenamento interno nao autorizado")
    return expected

def internal_file_limit():
    record = next((r for r in records() if r["id"] == "internal"), None)
    expected = FILE_ROOTS["files"]["path"].parent.parent
    if not record or record["path"] != expected or not record["writable"]:
        raise PermissionError("Armazenamento interno nao autorizado")
    return native.file_size_limit(record.get("filesystem"))

def authorized_external_base(volume_id, writable=False, record=None):
    if record is None:
        record = next((r for r in records() if r["id"] == "external-" + volume_id), None)
    expected = PUBLIC_STORAGE_DIR / volume_id / BETA_EXTERNAL_SUFFIX.parent
    if (not record or record["access_scope"] != "app_specific_test" or record["path"] != expected
            or not record["readable"] or (writable and not record["writable"])):
        raise PermissionError("Escopo externo nao autorizado para esta versao")
    return expected

def _directory_permissions(path):
    try:
        if not path.is_dir() or path.resolve(strict=True) != path:
            return False, False
        return os.access(path, os.R_OK | os.X_OK), os.access(path, os.W_OK | os.X_OK)
    except (OSError, RuntimeError):
        return False, False

def get_storage_volumes():
    try:
        result = []
        for record in records():
            internal = None
            if record["type"] == "internal":
                internal = native.metrics(str(_context.getFilesDir().getAbsolutePath()))
            v = native.public_volume(record, internal)
            if record["type"] == "external":
                try:
                    authorized_external_base(record["volume_id"], record=record)
                except PermissionError:
                    v.update(readable=False, writable=False)
            v["max_file_size_bytes"] = native.file_size_limit(v.get("filesystem"))
            result.append(v)
        return {"available": any(v["available"] for v in result), "discovery_available": True, "volumes": result}
    except Exception:
        return {"available": False, "discovery_available": False, "volumes": []}

def get_storage_info():
    return next((v for v in get_storage_volumes()["volumes"] if v["id"] == "internal"), {"available": False})
