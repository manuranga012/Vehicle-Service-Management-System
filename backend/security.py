"""CSRF protection and secure OTP generation/verification helpers."""

import hmac
import secrets
from datetime import datetime, timedelta
from flask import abort, current_app, request, session
from werkzeug.security import check_password_hash, generate_password_hash


def get_csrf_token():
    """Return or generate the per-session CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_request():
    """Validate CSRF token on state-changing POST/PUT/DELETE requests."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    if not current_app.config.get("CSRF_ENABLED", True):
        return

    session_token = session.get("_csrf_token")
    submitted_token = (
        request.form.get("csrf_token")
        or request.headers.get("X-CSRFToken")
        or ""
    )
    if not session_token or not submitted_token or not hmac.compare_digest(
        session_token, submitted_token
    ):
        abort(400, description="Invalid or missing CSRF security token. Please refresh and try again.")


def generate_otp_code():
    """Generate a cryptographically secure 6-digit numeric OTP."""
    return f"{secrets.randbelow(900000) + 100000:06d}"


def check_resend_cooldown(db, user_id, purpose, cooldown_seconds=60):
    """Enforce resend cooldown between consecutive OTP requests.

    Returns (allowed: bool, remaining_seconds: int).
    """
    if not cooldown_seconds or cooldown_seconds <= 0:
        return True, 0

    latest = db.execute(
        """
        SELECT created_at FROM otp_verifications
        WHERE user_id = ? AND purpose = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (user_id, purpose),
    ).fetchone()

    if latest is None or not latest["created_at"]:
        return True, 0

    try:
        created_dt = datetime.strptime(latest["created_at"], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True, 0

    elapsed = (datetime.now() - created_dt).total_seconds()
    if elapsed < cooldown_seconds:
        remaining = max(1, int(cooldown_seconds - elapsed))
        return False, remaining
    return True, 0


def create_otp_record(db, user_id, email, purpose, expiry_minutes=10, max_attempts=5):
    """Invalidate prior active OTPs for user/purpose and store a new hashed OTP."""
    otp_code = generate_otp_code()
    otp_hash = generate_password_hash(otp_code)
    now_dt = datetime.now()
    created_at = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    expires_at = (now_dt + timedelta(minutes=expiry_minutes)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    db.execute(
        """
        UPDATE otp_verifications
        SET is_used = 1
        WHERE user_id = ? AND purpose = ? AND is_used = 0
        """,
        (user_id, purpose),
    )
    cursor = db.execute(
        """
        INSERT INTO otp_verifications (user_id, email, purpose, otp_hash, expires_at, attempts, max_attempts, is_used, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?)
        """,
        (user_id, email, purpose, otp_hash, expires_at, max_attempts, created_at),
    )
    return cursor.lastrowid, otp_code, expires_at


def verify_otp_record(db, user_id, purpose, submitted_otp, activate_user=True):
    """Verify submitted OTP against latest unused hashed OTP, enforcing expiry and attempt limits."""
    cleaned_otp = (submitted_otp or "").strip()
    if len(cleaned_otp) != 6 or not cleaned_otp.isdigit():
        return False, "Please enter a valid 6-digit numeric OTP."

    record = db.execute(
        """
        SELECT * FROM otp_verifications
        WHERE user_id = ? AND purpose = ? AND is_used = 0
        ORDER BY id DESC
        LIMIT 1
        """,
        (user_id, purpose),
    ).fetchone()

    if record is None:
        return False, "No active OTP found. Please request a new OTP."

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if now_str > record["expires_at"]:
        db.execute("UPDATE otp_verifications SET is_used = 1 WHERE id = ?", (record["id"],))
        db.commit()
        return False, "This OTP has expired. Please request a new OTP."

    if record["attempts"] >= record["max_attempts"]:
        db.execute("UPDATE otp_verifications SET is_used = 1 WHERE id = ?", (record["id"],))
        db.commit()
        return False, "Maximum OTP verification attempts exceeded. Please request a new OTP."

    if not check_password_hash(record["otp_hash"], cleaned_otp):
        new_attempts = record["attempts"] + 1
        remaining = max(0, record["max_attempts"] - new_attempts)
        is_used = 1 if remaining == 0 else 0
        db.execute(
            "UPDATE otp_verifications SET attempts = ?, is_used = ? WHERE id = ?",
            (new_attempts, is_used, record["id"]),
        )
        db.commit()
        if remaining == 0:
            return False, "Incorrect OTP. Attempt limit reached; please request a new OTP."
        return False, f"Incorrect OTP. {remaining} attempt(s) remaining."

    db.execute("UPDATE otp_verifications SET is_used = 1 WHERE id = ?", (record["id"],))
    if activate_user:
        db.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user_id,))
    db.commit()
    return True, "OTP verified successfully."
