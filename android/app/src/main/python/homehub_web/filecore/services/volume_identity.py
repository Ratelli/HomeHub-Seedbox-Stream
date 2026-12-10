import os
import stat
import errno
import uuid

from homehub_web.filecore.services import external_root_access as access


IDENTITY_FILENAME = ".ahs-volume-id"

IDENTITY_SIZE = 37


class MissingVolumeIdentity(FileNotFoundError):
    pass


class VolumeIdentityMismatch(PermissionError):
    pass


def _validate_identity(raw):

    try:

        value = raw.decode("ascii").removesuffix("\n")

        identity = uuid.UUID(value)

        if (
            len(raw) != IDENTITY_SIZE
            or raw != (str(identity) + "\n").encode("ascii")
            or identity.version != 4
        ):

            raise ValueError("Identidade invalida")

        return str(identity)

    except (UnicodeError, ValueError) as error:

        raise OSError(
            errno.EINVAL,
            "Identidade do volume invalida"
        ) from error


def _guard(volume_id, base, expected):

    access._check_descriptor(base, expected)

    access._check_mount(
        access.PUBLIC_STORAGE_DIR / volume_id,
        expected
    )


def _validate_descriptor(descriptor, expected):

    access._check_descriptor(
        descriptor,
        expected
    )

    metadata = os.fstat(descriptor)

    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
    ):

        raise PermissionError(
            "Arquivo de identidade nao autorizado"
        )


def read_identity_at(volume_id, base, expected):

    _guard(volume_id, base, expected)

    try:

        descriptor = os.open(
            IDENTITY_FILENAME,
            os.O_RDONLY
            | os.O_NOFOLLOW
            | os.O_NONBLOCK,
            dir_fd=base
        )

    except FileNotFoundError as error:

        raise MissingVolumeIdentity(
            errno.ENOENT,
            "Volume sem identidade AHS"
        ) from error

    try:

        _validate_descriptor(
            descriptor,
            expected
        )

        raw = b""

        while len(raw) <= IDENTITY_SIZE:

            chunk = os.read(
                descriptor,
                IDENTITY_SIZE + 1 - len(raw)
            )

            if not chunk:
                break

            raw += chunk

        identity = _validate_identity(raw)

        _guard(volume_id, base, expected)

        return identity

    finally:

        os.close(descriptor)


def read_volume_identity(volume_id):

    with access.open_external_base(
        volume_id
    ) as (base, expected):

        return read_identity_at(
            volume_id,
            base,
            expected
        )


def verify_identity_at(
    volume_id,
    base,
    expected_mount,
    expected_identity
):

    current = read_identity_at(
        volume_id,
        base,
        expected_mount
    )

    if current != expected_identity:

        raise VolumeIdentityMismatch(
            "Identidade do armazenamento divergente"
        )

    return current


def enroll_volume_identity(volume_id):

    # Utilizar exclusivamente no cadastramento
    # controlado de um armazenamento.

    with access.open_external_base(
        volume_id,
        writable=True
    ) as (base, expected):

        try:

            return read_identity_at(
                volume_id,
                base,
                expected
            )

        except MissingVolumeIdentity:

            pass

        identity = str(uuid.uuid4())

        raw = (identity + "\n").encode("ascii")

        _guard(volume_id, base, expected)

        try:

            descriptor = os.open(
                IDENTITY_FILENAME,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | os.O_NOFOLLOW,
                0o600,
                dir_fd=base
            )

        except FileExistsError:

            return read_identity_at(
                volume_id,
                base,
                expected
            )

        try:

            _validate_descriptor(
                descriptor,
                expected
            )

            _guard(volume_id, base, expected)

            remaining = raw

            while remaining:

                written = os.write(
                    descriptor,
                    remaining
                )

                if written <= 0:

                    raise OSError(
                        errno.EIO,
                        "Falha ao gravar identidade"
                    )

                remaining = remaining[written:]

            os.fsync(descriptor)

            _guard(volume_id, base, expected)

        finally:

            os.close(descriptor)

        return verify_identity_at(
            volume_id,
            base,
            expected,
            identity
        )
