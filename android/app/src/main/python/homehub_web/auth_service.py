import os
import re
import json
import hmac
import fcntl
import secrets
import hashlib
import tempfile

from pathlib import Path

from contextlib import contextmanager

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)


AUTH_PATH = (
    Path(os.environ["HOME"])
    / "homehub-beta"
    / "auth.json"
)


def load_auth_config():

    return json.loads(
        AUTH_PATH.read_text(encoding="utf-8")
    )


def validate_password(password):

    if (
        not isinstance(password, str)
        or not 6 <= len(password) <= 128
    ):

        raise ValueError(
            "A senha deve ter entre 6 e 128 caracteres"
        )


@contextmanager
def auth_lock():

    AUTH_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700
    )

    AUTH_PATH.parent.chmod(0o700)

    lock_path = AUTH_PATH.parent / "auth.lock"

    with lock_path.open("a") as lock:

        fcntl.flock(
            lock.fileno(),
            fcntl.LOCK_EX
        )

        yield


def write_auth_config(config):

    temporary_path = None

    try:

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=AUTH_PATH.parent,
            delete=False
        ) as temporary:

            temporary_path = Path(temporary.name)

            json.dump(config, temporary, indent=4)

            temporary.flush()

            os.fsync(temporary.fileno())

        os.replace(
            temporary_path,
            AUTH_PATH
        )

    finally:

        if temporary_path is not None:

            temporary_path.unlink(missing_ok=True)


def create_admin(username, password):

    if (
        not isinstance(username, str)
        or not re.fullmatch(
            r"[a-zA-Z0-9_.-]{3,32}",
            username
        )
    ):

        raise ValueError("Usuario invalido")

    validate_password(password)

    with auth_lock():

        if AUTH_PATH.exists():

            raise FileExistsError(
                "Administrador ja configurado"
            )

        config = {
            "username": username,
            "password_hash": generate_password_hash(
                password,
                method="scrypt"
            ),
            "secret_key": secrets.token_hex(32)
        }

        write_auth_config(config)


def auth_generation(config):

    return hmac.new(
        config["secret_key"].encode("utf-8"),
        config["password_hash"].encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


def get_auth_generation():

    return auth_generation(
        load_auth_config()
    )


def same_username(value, stored):
    # Registration permits ASCII identifiers only. Never fold a password.
    return (isinstance(value, str) and isinstance(stored, str)
            and value.isascii() and stored.isascii()
            and value.lower() == stored.lower())


def verify_admin(username, password, *, with_identity=False):

    if not isinstance(username, str):
        return None

    if not isinstance(password, str):
        return None

    if len(username) > 32 or len(password) > 128:
        return None

    config = load_auth_config()

    valid_password = check_password_hash(
        config["password_hash"],
        password
    )

    if (
        same_username(username, config["username"])
        and valid_password
    ):

        generation = auth_generation(config)
        return (generation, config["username"]) if with_identity else generation

    return None


def verify_credentials(username, password):

    return verify_admin(username, password) is not None


def change_admin_password(
    username,
    current_password,
    new_password
):

    validate_password(new_password)

    if (
        not isinstance(current_password, str)
        or len(current_password) > 128
    ):

        raise ValueError("Senha atual invalida")

    with auth_lock():

        config = load_auth_config()

        valid_password = check_password_hash(
            config["password_hash"],
            current_password
        )

        if (
            not same_username(username, config["username"])
            or not valid_password
        ):

            raise PermissionError(
                "Senha atual incorreta"
            )

        if new_password == current_password:

            raise ValueError(
                "A nova senha deve ser diferente da atual"
            )

        config["password_hash"] = generate_password_hash(
            new_password,
            method="scrypt"
        )

        write_auth_config(config)


