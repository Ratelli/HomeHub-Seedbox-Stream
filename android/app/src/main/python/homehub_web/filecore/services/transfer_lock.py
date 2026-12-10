import os
import stat
import fcntl

from threading import Lock

from homehub_web.filecore.services import transfer_registry


class TransferLock:

    def __init__(self):

        self._local = Lock()
        self._descriptor = None

    def acquire(self, blocking=True):

        if not self._local.acquire(
            blocking=blocking
        ):

            return False

        descriptor = None
        acquired = False

        try:

            path = (
                transfer_registry.TRANSFERS_DB_PATH
                .with_suffix(".operations.lock")
            )

            path.parent.mkdir(
                parents=True,
                exist_ok=True,
                mode=0o700
            )

            descriptor = os.open(
                path,
                os.O_CREAT
                | os.O_RDWR
                | os.O_NOFOLLOW,
                0o600
            )

            metadata = os.fstat(descriptor)

            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_nlink != 1
            ):

                raise OSError(
                    "Arquivo de bloqueio invalido"
                )

            flags = fcntl.LOCK_EX

            if not blocking:

                flags |= fcntl.LOCK_NB

            try:

                fcntl.flock(
                    descriptor,
                    flags
                )

            except BlockingIOError:

                return False

            self._descriptor = descriptor

            acquired = True

            return True

        finally:

            if not acquired:

                try:

                    if descriptor is not None:

                        os.close(descriptor)

                finally:

                    self._local.release()

    def release(self):

        descriptor = self._descriptor

        if descriptor is None:

            raise RuntimeError(
                "Bloqueio nao adquirido"
            )

        self._descriptor = None

        try:

            # Fechar o descritor libera o flock.
            os.close(descriptor)

        finally:

            self._local.release()

    def locked(self):

        return self._local.locked()

    def __enter__(self):

        self.acquire()

        return self

    def __exit__(
        self, exc_type, exc_value, traceback
    ):

        self.release()
