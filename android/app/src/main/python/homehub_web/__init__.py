from datetime import timedelta
from pathlib import Path

from flask import Flask, redirect, url_for

from .auth_service import load_auth_config
from .auth_routes import auth_bp
from .web_routes import web_bp
from .torrent_routes_beta import bp as torrent_bp
from .media_routes_beta import bp as media_bp
from .monitor import install_monitor
from .history_routes import history_bp
from .files_routes import files_bp
from .filecore import runtime as file_runtime
from .filecore.policy_routes import policy_bp


def create_app(android_context):
    base = Path(__file__).resolve().parent

    config = load_auth_config()

    app = Flask(
        __name__,
        template_folder=str(base / "templates"),
        static_folder=str(base / "static")
    )

    package_info = android_context.getPackageManager().getPackageInfo(
        android_context.getPackageName(), 0
    )
    from java import jclass
    sdk = int(jclass("android.os.Build$VERSION").SDK_INT)
    version_code = int(package_info.getLongVersionCode()) if sdk >= 28 else int(package_info.versionCode)
    app.config.update(
        APP_VERSION=str(package_info.versionName),
        APP_VERSION_CODE=version_code,
        SECRET_KEY=config["secret_key"],
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=False,
        SESSION_COOKIE_NAME="homehub_beta_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=False,
        MAX_CONTENT_LENGTH=65536
    )

    app.register_blueprint(auth_bp)
    app.register_blueprint(web_bp)
    app.register_blueprint(torrent_bp)
    app.register_blueprint(media_bp)
    install_monitor(app, android_context)
    app.register_blueprint(history_bp)
    file_runtime.initialize(android_context)
    app.register_blueprint(files_bp)
    app.register_blueprint(policy_bp)
    file_runtime.install(app)

    @app.get("/")
    def home():
        return redirect(url_for("web.dashboard"))

    return app
