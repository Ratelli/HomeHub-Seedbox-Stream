import hashlib
import os
import subprocess
import struct
from pathlib import Path

def expected_native_hash(hashes):
    # Only the two ABIs explicitly packaged and verified at build time are allowed.
    # Pointer width identifies the current Python process, even on a 64-bit CPU
    # running a 32-bit Android userspace. Never derive the expected hash from disk.
    width = struct.calcsize('P')
    if width not in (4, 8) or width not in hashes:
        raise RuntimeError('Unsupported native runtime ABI')
    return hashes[width]


EXPECTED_SHA256 = expected_native_hash({4: "9b5dd85a0ea164a16822150833ea056dd02e6398ddf105c6d39cd1cc21fde451", 8: "5e84839aeebd16b397966ca65a446290546b312cd49df299f77bee23bae3cfb5"})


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
        if "transmission-daemon 4.1.5 (004527f8d1)" not in output.splitlines():
            raise RuntimeError("Unexpected native version")
        result["status"] = "ok"
    except Exception as exc:
        result["error"] = (type(exc).__name__ + ": " + str(exc))[:512]
    return result
