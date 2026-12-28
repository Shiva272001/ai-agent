import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from flask_wtf.csrf import CSRFError
from sqlalchemy import text

from config import Config
from .extensions import csrf, db, login_manager


def _wants_json():
    return "application/json" in request.headers.get("Accept", "") or request.is_json


def _setup_logging(app):
    log_dir = Path(Config.BASE_DIR) / "logs"
    log_dir.mkdir(exist_ok=True)
    handler = RotatingFileHandler(log_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(logging.StreamHandler())


def _ensure_schema():
    """Safely add new columns to existing SQLite tables without data loss."""
    cols = {r[1] for r in db.session.execute(text("PRAGMA table_info(dataset)")).fetchall()}
    migrations = [
        ("file_size", "INTEGER DEFAULT 0"),
        ("file_type", "VARCHAR(16) DEFAULT 'csv'"),
        ("status", "VARCHAR(20) DEFAULT 'ready'"),
        ("extracted_text", "TEXT"),
    ]
    for col, ddl in migrations:
        if col not in cols:
            db.session.execute(text(f"ALTER TABLE dataset ADD COLUMN {col} {ddl}"))
    db.session.commit()


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)

    (Path(Config.BASE_DIR) / "instance").mkdir(exist_ok=True)
    for sub in ("uploads", "cleaned", "charts", "reports"):
        (Path(app.config["STORAGE"]) / sub).mkdir(parents=True, exist_ok=True)
    _setup_logging(app)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    from .models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    @login_manager.unauthorized_handler
    def unauthorized():
        if _wants_json():
            return jsonify(error="Please log in again."), 401
        from flask import redirect, url_for
        return redirect(url_for("auth.login", next=request.path))

    from .auth.routes import bp as auth_bp
    from .bi.routes import bp as bi_bp
    from .main.routes import bp as main_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(bi_bp)

    def _err(code, msg):
        if _wants_json():
            return jsonify(error=msg), code
        return render_template("error.html", code=code, message=msg), code

    @app.errorhandler(CSRFError)
    def csrf_err(e):
        return _err(400, "Session expired or invalid form token. Refresh the page and try again.")

    @app.errorhandler(413)
    def too_large(e):
        mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return _err(413, f"File too large. Maximum size is {mb} MB.")

    @app.errorhandler(404)
    def not_found(e):
        return _err(404, "Not found.")

    @app.errorhandler(500)
    def server_error(e):
        app.logger.exception("Unhandled server error")
        return _err(500, "Something went wrong on the server. Check logs/app.log.")

    with app.app_context():
        db.create_all()
        _ensure_schema()
        if not app.config.get("TESTING"):
            from .models import AnalysisRun, utcnow
            stale = AnalysisRun.query.filter(AnalysisRun.status.in_(("queued", "running"))).all()
            if stale:
                for r in stale:
                    r.status = "failed"
                    r.error = "Interrupted by server restart."
                    r.finished_at = utcnow()
                db.session.commit()
    return app
