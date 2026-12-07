"""Flask application entry point for the Vehicle Service Management System."""

import warnings
from flask import Flask, g, render_template

from backend.auth import dashboard_endpoint_for_role, load_current_user
from backend.routes.admin_routes import admin_bp
from backend.routes.customer_routes import customer_bp
from backend.routes.main_routes import main_bp
from backend.routes.mechanic_routes import mechanic_bp
from backend.security import get_csrf_token, validate_csrf_request
from backend.validators import WORKFLOW_STAGES
from config import Config
from database.db import close_db, get_db
from database.init_db import initialize_database


def create_app(test_config=None):
    """Create and configure the Flask application instance."""
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    if app.config.get("IS_PRODUCTION"):
        app.config["DEBUG"] = False
        app.config["OTP_SANDBOX_MODE"] = "false"
        if app.config.get("SECRET_KEY") == "vsms-dev-secret-key-change-in-production":
            raise RuntimeError(
                "VSMS_SECRET_KEY must be set to a strong random secret when VSMS_ENV=production."
            )
    elif app.config.get("SECRET_KEY") == "vsms-dev-secret-key-change-in-production":
        warnings.warn(
            "Using development fallback SECRET_KEY. Set VSMS_SECRET_KEY in .env before deployment.",
            RuntimeWarning,
            stacklevel=2,
        )

    # Ensure database schema, safe migrations, and seed data exist on startup
    initialize_database(db_path=app.config["DATABASE_PATH"])

    # Register request/response hooks
    app.before_request(validate_csrf_request)
    app.before_request(load_current_user)
    app.teardown_appcontext(close_db)

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    # Register blueprints
    app.register_blueprint(main_bp)
    app.register_blueprint(customer_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(mechanic_bp)

    @app.context_processor
    def inject_globals():
        """Make user info, CSRF helper, notifications, and workflow constants available in templates."""
        user = getattr(g, "current_user", None)
        dashboard_ep = dashboard_endpoint_for_role(user["role"]) if user else "main.index"

        unread_count = 0
        recent_notifications = []
        if user and user["role"] == "customer":
            db = get_db()
            unread_count = db.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0",
                (user["id"],),
            ).fetchone()[0]
            recent_notifications = db.execute(
                """
                SELECT * FROM notifications
                WHERE user_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 5
                """,
                (user["id"],),
            ).fetchall()

        return {
            "current_user": user,
            "current_mechanic": getattr(g, "current_mechanic", None),
            "workflow_stages": WORKFLOW_STAGES,
            "dashboard_endpoint": dashboard_ep,
            "csrf_token": get_csrf_token,
            "unread_notifications_count": unread_count,
            "recent_notifications": recent_notifications,
        }

    @app.errorhandler(400)
    def bad_request(error):
        return render_template("errors/403.html", error_title="Invalid Request", error_message=str(error.description)), 400

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/404.html"), 404

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=app.config["DEBUG"], host="127.0.0.1", port=5000)
