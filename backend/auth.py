"""Authentication, session helpers, and role-based access decorators."""

from functools import wraps
from flask import abort, flash, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from database.db import get_db


ROLE_DASHBOARDS = {
    "customer": "customer.dashboard",
    "admin": "admin.dashboard",
    "mechanic": "mechanic.dashboard",
}


def hash_password(password):
    """Hash a plaintext password using Werkzeug."""
    return generate_password_hash(password)


def verify_password(password_hash, password):
    """Verify a plaintext password against its stored hash."""
    return check_password_hash(password_hash, password)


def dashboard_endpoint_for_role(role):
    """Return the Flask endpoint name for a user's role dashboard."""
    return ROLE_DASHBOARDS.get(role, "main.index")


def load_current_user():
    """Load the logged-in user into `flask.g` for the current request."""
    g.current_user = None
    g.current_mechanic = None
    user_id = session.get("user_id")
    if not user_id:
        return

    db = get_db()
    user = db.execute(
        """
        SELECT id, full_name, email, phone, address, role, is_active, must_change_password, created_at
        FROM users
        WHERE id = ?
        """,
        (user_id,),
    ).fetchone()

    if user is None or not user["is_active"]:
        session.clear()
        return

    g.current_user = user
    if user["role"] == "mechanic":
        g.current_mechanic = db.execute(
            "SELECT * FROM mechanics WHERE user_id = ?",
            (user["id"],),
        ).fetchone()


def login_required(view):
    """Ensure the user is authenticated."""

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.current_user is None:
            flash("Please log in to access that page.", "warning")
            return redirect(url_for("main.login", next=request.path))

        return view(*args, **kwargs)

    return wrapped_view


def role_required(*allowed_roles):
    """Ensure the logged-in user holds one of `allowed_roles`."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped_view(*args, **kwargs):
            if g.current_user["role"] not in allowed_roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped_view

    return decorator
