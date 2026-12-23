import secrets

from collections import deque
from threading import Lock, BoundedSemaphore
from time import monotonic, time

from flask import (
    Blueprint,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
    current_app
)

from .auth_service import (
    verify_admin,
    get_auth_generation,
    change_admin_password,
    validate_password
)


auth_bp = Blueprint("auth", __name__)

LOGIN_WINDOW = 60
LOGIN_IP_LIMIT = 5
LOGIN_GLOBAL_LIMIT = 15

login_attempts = deque()
login_lock = Lock()
password_check = BoundedSemaphore(1)


def csrf_token():

    if "csrf_token" not in session:

        session["csrf_token"] = secrets.token_hex(32)

    return session["csrf_token"]


def validate_csrf():

    expected = session.get("csrf_token")

    supplied = (
        request.headers.get("X-CSRF-Token")
        or request.form.get("csrf_token")
    )

    if not isinstance(expected, str) or not isinstance(supplied, str) or not expected or not supplied:
        return False

    return secrets.compare_digest(
        expected.encode("utf-8"),
        supplied.encode("utf-8")
    )


def allow_login_attempt(address):

    now = monotonic()

    with login_lock:

        while (
            login_attempts
            and now - login_attempts[0][0] >= LOGIN_WINDOW
        ):

            login_attempts.popleft()

        if len(login_attempts) >= LOGIN_GLOBAL_LIMIT:
            return False

        count = sum(
            1 for _, ip in login_attempts
            if ip == address
        )

        if count >= LOGIN_IP_LIMIT:
            return False

        login_attempts.append((now, address))

        return True


def is_valid_session():

    if session.get("authenticated") is not True:

        return False

    expires_at = session.get("expires_at")

    generation = session.get("auth_generation")

    if (
        type(expires_at) is not int
        or not isinstance(generation, str)
        or time() >= expires_at
    ):

        return False

    return secrets.compare_digest(
        generation,
        get_auth_generation()
    )


@auth_bp.app_context_processor
def inject_csrf():

    return {
        "csrf_token": csrf_token
    }


@auth_bp.before_app_request
def require_authentication():

    if (
        request.endpoint == "health"
        and request.method in ("GET", "HEAD")
    ):
        return

    if (
        request.endpoint == "static"
        and request.method in ("GET", "HEAD")
    ):

        return

    try:

        authenticated = is_valid_session()

    except (OSError, ValueError, KeyError, TypeError, AttributeError):

        current_app.logger.exception(
            "Configuracoes de autenticacao indisponiveis"
        )

        session.clear()

        return jsonify({
            "success": False,
            "message": "Autenticação indisponível."
        }), 503

    if (
        session.get("authenticated")
        and not authenticated
    ):

        session.clear()

    if (
        request.endpoint != "auth.login"
        and not authenticated
    ):

        if request.path.startswith("/api/"):

            return jsonify({
                "success": False,
                "message": "Sessão inválida ou expirada. Entre novamente."
            }), 401

        return redirect(url_for("auth.login"))

    if request.method not in ("GET", "HEAD", "OPTIONS"):

        if not validate_csrf():

            return jsonify({
                "success": False,
                "message": "Não foi possível validar a solicitação. Recarregue a página."
            }), 403


@auth_bp.after_app_request
def prevent_sensitive_cache(response):

    if request.endpoint != "static":

        response.headers["Cache-Control"] = "no-store"

    response.headers["X-Content-Type-Options"] = (
        "nosniff"
    )

    response.headers["X-Frame-Options"] = "DENY"

    response.headers["Referrer-Policy"] = "no-referrer"

    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=()"
    )

    response.headers["Content-Security-Policy"] = (
        "frame-ancestors 'none'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "form-action 'self'"
    )

    if response.mimetype == "text/html":

        response.headers[
            "Content-Security-Policy-Report-Only"
        ] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "frame-ancestors 'none'; "
            "form-action 'self'"
        )

    return response


@auth_bp.route("/login", methods=["GET", "POST"])
def login():

    if request.method in ("GET", "HEAD"):

        if session.get("authenticated") is True:

            return redirect("/dashboard")

        return render_template("login.html")

    if not allow_login_attempt(request.remote_addr):

        return render_template(
            "login.html",
            error="Muitas tentativas. Tente novamente em um minuto."
        ), 429, {"Retry-After": "60"}

    username = request.form.get("username", "")
    password = request.form.get("password", "")

    if not password_check.acquire(blocking=False):

        return render_template(
            "login.html",
            error="Outra autenticacao em andamento."
        ), 429

    try:

        identity = verify_admin(username, password, with_identity=True)

    except (OSError, ValueError, KeyError, TypeError, AttributeError):

        current_app.logger.exception(
            "Erro durante autenticacao"
        )

        return render_template(
            "login.html",
            error="Autenticacao temporariamente indisponivel."
        ), 503

    finally:

        password_check.release()

    if identity is None:

        return render_template(
            "login.html",
            error="Usuario ou senha incorretos."
        ), 401

    now = int(time())

    duration = int(
        current_app.permanent_session_lifetime
        .total_seconds()
    )

    session.clear()

    session.permanent = True

    session["authenticated"] = True
    generation, username = identity
    session["username"] = username
    session["auth_generation"] = generation

    session["issued_at"] = now
    session["expires_at"] = now + duration

    csrf_token()

    response = redirect("/dashboard")

    if request.form.get("remember_username") == "1":

        response.set_cookie(
            "homehub_beta_remember_username",
            username,
            max_age=30 * 24 * 3600,
            httponly=True,
            samesite="Lax",
            secure=current_app.config["SESSION_COOKIE_SECURE"],
            path="/login"
        )

    else:

        response.delete_cookie(
            "homehub_beta_remember_username",
            path="/login"
        )

    return response


@auth_bp.get("/api/auth/session")
def session_status():

    now = int(time())

    issued_at = session["issued_at"]
    expires_at = session["expires_at"]

    return jsonify({
        "authenticated": True,
        "username": session["username"],
        "issued_at": issued_at,
        "expires_at": expires_at,
        "server_time": now,
        "duration_seconds": expires_at - issued_at,
        "remaining_seconds": max(0, expires_at - now)
    })


@auth_bp.post("/api/auth/password")
def update_password():

    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):

        return jsonify({
            "success": False,
            "message": "Requisicao invalida"
        }), 400

    current_password = payload.get("current_password")
    new_password = payload.get("new_password")
    confirmation = payload.get("confirmation")

    try:

        validate_password(new_password)

        if (
            not isinstance(current_password, str)
            or not 1 <= len(current_password) <= 128
        ):

            raise ValueError("Senha atual invalida")

        if new_password != confirmation:

            raise ValueError("As senhas nao coincidem")

        if current_password == new_password:

            raise ValueError(
                "A nova senha deve ser diferente da atual"
            )

    except ValueError as error:

        return jsonify({
            "success": False,
            "message": str(error)
        }), 400

    if not allow_login_attempt(request.remote_addr):

        return jsonify({
            "success": False,
            "message": "Muitas tentativas. Aguarde um minuto."
        }), 429, {"Retry-After": "60"}

    if not password_check.acquire(blocking=False):

        return jsonify({
            "success": False,
            "message": "Outra autenticacao em andamento"
        }), 429

    try:

        change_admin_password(
            session["username"],
            current_password,
            new_password
        )

    except PermissionError:

        return jsonify({
            "success": False,
            "message": "Senha atual incorreta ou acesso negado"
        }), 403

    except ValueError as error:

        return jsonify({
            "success": False,
            "message": str(error)
        }), 400

    except (OSError, KeyError, TypeError, AttributeError):

        current_app.logger.exception(
            "Erro ao alterar senha administrativa"
        )

        return jsonify({
            "success": False,
            "message": "Nao foi possivel alterar a senha"
        }), 503

    finally:

        password_check.release()

    session.clear()

    current_app.logger.info(
        "Senha administrativa alterada. ip=%s",
        request.remote_addr
    )

    return jsonify({
        "success": True,
        "message": "Senha alterada. Realize um novo login.",
        "login_required": True
    })


@auth_bp.post("/logout")
def logout():

    session.clear()

    return redirect(url_for("auth.login"))
