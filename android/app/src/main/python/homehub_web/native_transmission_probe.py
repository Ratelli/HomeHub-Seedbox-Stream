import hashlib
import os
import subprocess
from pathlib import Path

EXPECTED_SHA256 = "40cdcf6b3cdf6b7f13ffe8d70dc453452a1d741a5f77058adfed8984251e0354"


def check_native(context):
    """A bounded version probe, not a daemon startup."""
    result = {"status": "error", "daemon_started": False}
    try:
        library_dir = Path(str(context.getApplicationInfo().nativeLibraryDir))
        executable = library_dir / "libtransmission_daemon.so"
        with executable.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        result["sha256"] = digest
        if digest != EXPECTED_SHA256:
            raise RuntimeError("Native binary SHA256 mismatch")
        private_dir = str(context.getFilesDir().getAbsolutePath())
        completed = subprocess.run(
            [str(executable), "--version"],
            cwd=private_dir,
            env={"PATH": "/system/bin", "HOME": private_dir,
                 "ANDROID_ROOT": "/system", "ANDROID_DATA": "/data"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=10,
            check=True,
        )
        output = completed.stdout.decode("utf-8", errors="replace").strip()
        result["output"] = output[:512]
        if not output.startswith("transmission-daemon 4.1.5 (004527f8d1)"):
            raise RuntimeError("Unexpected native version")
        result["status"] = "ok"
    except Exception as exc:
        result["error"] = (type(exc).__name__ + ": " + str(exc))[:512]
    return result
