import os
import re
import errno

from pathlib import Path
from contextlib import contextmanager, ExitStack

from homehub_web.filecore.services.storage import (
    PUBLIC_STORAGE_DIR,
    BETA_EXTERNAL_SUFFIX,
    get_storage_volumes
)

from homehub_web.filecore.services.file_roots import ROOT_FOLDERS


DIRECTORY_FLAGS = (
    os.O_RDONLY
    | os.O_DIRECTORY
    | os.O_NOFOLLOW
)


def _mounted_id(path):

    mounts = Path(
        "/proc/self/mountinfo"
    ).read_text(encoding="utf-8")

    matches = []

    for line in mounts.splitlines():

        fields = line.split()

        if len(fields) >= 7:

            if fields[4] == str(path):

                matches.append(int(fields[0]))

    if len(matches) != 1:

        raise OSError(
            errno.ENODEV,
            "Montagem externa indisponivel ou ambigua"
        )

    return matches[0]


def _path_mount_id(descriptor):
    # Android compatibility: fdinfo can be denied, and sdcardfs has aliases.
    # A public path plus a live object check is required, not st_dev alone.
    # This is not a kernel-provided descriptor mount ID; reject uncertain cases.
    proc = f"/proc/self/fd/{descriptor}"
    def snapshot():
        raw = os.readlink(proc)
        if raw.endswith(" (deleted)") or not re.fullmatch(r"/storage/[A-Za-z0-9-]{1,64}(?:/[^\x00]+)?", raw):
            raise OSError(errno.EXDEV, "Descritor fora do caminho externo autorizado")
        path = Path(raw)
        if str(path) != raw or any(p in (".", "..") for p in raw.split("/")):
            raise OSError(errno.EXDEV, "Caminho externo irregular")
        root = Path("/storage") / path.parts[2]
        # Match the PUBLIC mount, not the runtime aliases. Reject stacked or
        # nested mounts, even if they share the same superblock.
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
        rows = []
        for line in lines:
            f = line.split()
            if len(f) < 7 or "-" not in f[6:]:
                continue
            mountpoint = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), f[4])
            if mountpoint == str(root) or mountpoint.startswith(str(root) + "/"):
                rows.append((mountpoint, tuple(f)))
        public = [row for point, row in rows if point == str(root)]
        if len(public) != 1 or len(rows) != 1:
            raise OSError(errno.ENODEV, "Montagem publica ausente, sobreposta ou aninhada")
        row = public[0]
        metadata = os.fstat(descriptor)
        device = f"{os.major(metadata.st_dev)}:{os.minor(metadata.st_dev)}"
        if row[2] != device or row[3] != "/":
            raise OSError(errno.EXDEV, "Dispositivo ou raiz da montagem divergente")
        if path.resolve(strict=True) != path or not os.path.samestat(metadata, path.lstat()):
            raise OSError(errno.EXDEV, "Descritor nao corresponde ao objeto externo atual")
        anchor = root
        if str(root) == "/storage/emulated" and len(path.parts)>=5 and path.parts[3].isdigit() and path.parts[4]=="HomeHub-Beta":
            anchor = root / path.parts[3] / "HomeHub-Beta"
            if anchor.resolve(strict=True) != anchor:
                raise PermissionError("Raiz HomeHub alterada")
        with ExitStack() as stack:
            root_fd = os.open(anchor, DIRECTORY_FLAGS)
            stack.callback(os.close, root_fd)
            if os.fstat(root_fd).st_dev != metadata.st_dev or not os.path.samestat(os.fstat(root_fd), anchor.lstat()):
                raise OSError(errno.EXDEV, "Raiz externa alterada")
            anchor_id = os.fstat(root_fd).st_ino
        return raw, row, metadata.st_dev, metadata.st_ino, anchor_id

    before = snapshot()
    after = snapshot()
    if before != after or _mounted_id(Path("/storage") / Path(before[0]).parts[2]) != int(before[1][0]):
        raise OSError(errno.ENODEV, "Montagem externa mudou durante validacao")
    return int(before[1][0])


def _descriptor_mount_id(descriptor):
    try:
        content = Path(f"/proc/self/fdinfo/{descriptor}").read_text(encoding="utf-8")
    except PermissionError:
        return _path_mount_id(descriptor)
    for line in content.splitlines():
        if line.startswith("mnt_id:"):
            return int(line.split(":", 1)[1].strip())
    # Older kernels can expose fdinfo without mnt_id. Keep all the same
    # live-object, mount identity and anti-alias checks as the denied-fdinfo path.
    return _path_mount_id(descriptor)


def _check_descriptor(descriptor, expected):

    if _descriptor_mount_id(descriptor) != expected:

        raise OSError(
            errno.EXDEV,
            "Descritor pertence a outra montagem"
        )


def _check_mount(path, expected):

    if _mounted_id(path) != expected:

        raise OSError(
            errno.ENODEV,
            "Montagem externa foi alterada"
        )


@contextmanager
def open_external_base(volume_id, *, writable=False):

    if (
        not isinstance(volume_id, str)
        or not re.fullmatch(
            r"[A-Za-z0-9-]{1,64}",
            volume_id
        )
    ):

        raise ValueError(
            "Identificador de volume invalido"
        )

    mount_path = PUBLIC_STORAGE_DIR / volume_id

    expected = _mounted_id(mount_path)

    storage = get_storage_volumes()

    if not storage.get("discovery_available"):

        raise OSError(
            errno.ENODEV,
            "Descoberta de volumes indisponivel"
        )

    volume = next(
        (
            item
            for item in storage["volumes"]
            if item.get("id") == f"external-{volume_id}"
            and item.get("volume_id") == volume_id
            and item.get("type") == "external"
        ),
        None
    )

    if not volume or not volume.get("available"):

        raise OSError(
            errno.ENODEV,
            "Volume externo indisponivel"
        )

    if not volume.get("readable"):

        raise PermissionError(
            "Leitura nao autorizada"
        )

    if writable and not volume.get("writable"):

        raise PermissionError(
            "Escrita nao autorizada"
        )

    from homehub_web.filecore.services.storage import authorized_external_base
    authorized_external_base(volume_id, writable=writable)

    with ExitStack() as stack:

        def open_directory(name, parent=None):

            descriptor = os.open(
                name,
                DIRECTORY_FLAGS,
                dir_fd=parent
            )

            stack.callback(
                os.close,
                descriptor
            )

            return descriptor

        storage_fd = open_directory(
            PUBLIC_STORAGE_DIR
        )

        descriptor = open_directory(
            volume_id,
            storage_fd
        )

        _check_descriptor(
            descriptor,
            expected
        )

        for part in BETA_EXTERNAL_SUFFIX.parts:

            descriptor = open_directory(
                part,
                descriptor
            )

            _check_descriptor(
                descriptor,
                expected
            )

        _check_mount(
            mount_path,
            expected
        )

        yield descriptor, expected


def provision_external_roots(
    volume_id,
    *,
    expected_identity=None
):

    result = {}

    with open_external_base(
        volume_id,
        writable=True
    ) as (base, expected):

        mount_path = PUBLIC_STORAGE_DIR / volume_id

        def guard():

            _check_mount(
                mount_path,
                expected
            )

            if expected_identity is not None:

                from homehub_web.filecore.services.volume_identity import (
                    verify_identity_at
                )

                verify_identity_at(
                    volume_id,
                    base,
                    expected,
                    expected_identity
                )

        for kind, folder in ROOT_FOLDERS.items():

            guard()

            created = False

            try:

                os.mkdir(
                    folder,
                    mode=0o700,
                    dir_fd=base
                )

                created = True

            except FileExistsError:

                pass

            descriptor = os.open(
                folder,
                DIRECTORY_FLAGS,
                dir_fd=base
            )

            try:

                _check_descriptor(
                    descriptor,
                    expected
                )

                guard()

            finally:

                os.close(descriptor)

            result[
                f"{kind}-external-{volume_id}"
            ] = {
                "created": created,
                "available": True
            }

    return result



@contextmanager
def open_external_directory(
    root_id,
    relative_path="",
    *,
    writable=False,
    expected_volume_identity=None
):

    from homehub_web.filecore.services.files import validate_relative_path

    kind, volume_id = parse_external_root(root_id)

    parts = validate_relative_path(
        relative_path
    )

    mount_path = (
        PUBLIC_STORAGE_DIR / volume_id
    )

    with open_external_base(
        volume_id,
        writable=writable
    ) as (base, expected):

        expected_identity = None

        if writable or expected_volume_identity is not None:

            from homehub_web.filecore.services.volume_registry import (
                get_registered_identity
            )

            from homehub_web.filecore.services.volume_identity import (
                verify_identity_at
            )

            expected_identity = get_registered_identity(
                volume_id
            )

            if (
                expected_volume_identity is not None
                and expected_identity != expected_volume_identity
            ):

                from homehub_web.filecore.services.volume_identity import (
                    VolumeIdentityMismatch
                )

                raise VolumeIdentityMismatch(
                    "Transferencia pertence a outro armazenamento"
                )

            verify_identity_at(
                volume_id,
                base,
                expected,
                expected_identity
            )

        with ExitStack() as stack:

            descriptor = base

            for part in [
                ROOT_FOLDERS[kind],
                *parts
            ]:

                descriptor = os.open(
                    part,
                    DIRECTORY_FLAGS,
                    dir_fd=descriptor
                )

                stack.callback(
                    os.close,
                    descriptor
                )

                _check_descriptor(
                    descriptor,
                    expected
                )

            _check_mount(
                mount_path,
                expected
            )

            if writable or expected_volume_identity is not None:

                verify_identity_at(
                    volume_id,
                    base,
                    expected,
                    expected_identity
                )

            yield descriptor

            if writable or expected_volume_identity is not None:

                _check_descriptor(
                    descriptor,
                    expected
                )

                verify_identity_at(
                    volume_id,
                    base,
                    expected,
                    expected_identity
                )



def parse_external_root(root_id):

    if not isinstance(root_id, str):

        raise ValueError(
            "Raiz externa invalida"
        )

    match = re.fullmatch(
        r"(files|torrents)-external-([A-Za-z0-9-]{1,64})",
        root_id
    )

    if not match:

        raise ValueError(
            "Raiz externa nao autorizada"
        )

    kind, volume_id = match.groups()

    return kind, volume_id


def external_root_path(root_id):

    kind, volume_id = parse_external_root(root_id)

    return (
        PUBLIC_STORAGE_DIR
        / volume_id
        / BETA_EXTERNAL_SUFFIX
        / ROOT_FOLDERS[kind]
    )


def verify_external_file(
    root_id,
    directory,
    descriptor
):

    _, volume_id = parse_external_root(root_id)

    expected = _descriptor_mount_id(directory)

    _check_descriptor(
        descriptor,
        expected
    )

    _check_mount(
        PUBLIC_STORAGE_DIR / volume_id,
        expected
    )



def verify_external_directory(root_id, descriptor):

    verify_external_file(
        root_id,
        descriptor,
        descriptor
    )
