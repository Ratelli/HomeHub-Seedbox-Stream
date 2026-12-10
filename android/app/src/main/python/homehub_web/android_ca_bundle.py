"""Build a private PEM bundle from Android system roots, not user supplied certificates."""
import base64
import hashlib
import os
from pathlib import Path
import re
import secrets
import ssl


def prepare_bundle(directory, roots=None):
    candidates = roots if roots is not None else (Path('/apex/com.android.conscrypt/cacerts'), Path('/system/etc/security/cacerts'))
    certs = {}
    for root in candidates:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if not re.fullmatch(r'[0-9a-fA-F]{8}\.[0-9]+', entry.name) or not entry.is_file():
                continue
            raw = entry.read_bytes()
            if len(raw) > 65536:
                continue
            try:
                if b'-----BEGIN CERTIFICATE-----' in raw:
                    match = re.search(br'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', raw, re.S)
                    if not match:
                        continue
                    der = ssl.PEM_cert_to_DER_cert(match.group().decode('ascii'))
                else:
                    der = raw
                pem = ssl.DER_cert_to_PEM_cert(der)
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.load_verify_locations(cadata=pem)
                if not ctx.cert_store_stats()['x509']:
                    continue
                certs[hashlib.sha256(der).hexdigest()] = pem
            except (ValueError, UnicodeError, ssl.SSLError):
                continue
        if certs:
            break
    if not certs:
        raise RuntimeError('Android system CA certificates unavailable')
    target = directory / 'system-ca-bundle.pem'
    temporary = directory / ('ca-bundle-' + secrets.token_hex(8) + '.tmp')
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='ascii') as stream:
            stream.write(''.join(certs.values()))
            stream.flush()
            os.fsync(stream.fileno())
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cafile=str(temporary))
        count = ctx.cert_store_stats()['x509']
        if count != len(certs):
            raise RuntimeError('CA bundle count mismatch')
        os.replace(temporary, target)
        return target, count
    finally:
        temporary.unlink(missing_ok=True)
