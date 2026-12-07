"""Public, authentication, OTP verification, password management, and shared bill routes."""

from datetime import timedelta
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from backend.auth import (
    dashboard_endpoint_for_role,
    hash_password,
    login_required,
    verify_password,
)
from backend.email_service import deliver_otp
from backend.security import check_resend_cooldown, create_otp_record, verify_otp_record
from backend.validators import (
    clean_text,
    validate_email,
    validate_password,
    validate_phone,
)
from database.db import get_db


main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def index():
    """Render the public Vehicle Service Management System home page."""
    db = get_db()
    stats = {
        "mechanics_count": db.execute(
            "SELECT COUNT(*) FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.is_active = 1 AND u.is_verified = 1"
        ).fetchone()[0],
        "completed_count": db.execute(
            "SELECT COUNT(*) FROM bookings WHERE status IN ('Completed', 'Bill Generated')"
        ).fetchone()[0],
        "customers_count": db.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'customer' AND is_active = 1 AND is_verified = 1"
        ).fetchone()[0],
    }
    catalogue_services = db.execute(
        "SELECT name, description FROM service_catalogue WHERE is_active = 1 ORDER BY id LIMIT 8"
    ).fetchall()
    return render_template("index.html", stats=stats, catalogue_services=catalogue_services)


@main_bp.route("/login", methods=["GET", "POST"])
def login():
    """Common login page for Customer, Admin, and Mechanic roles."""
    if g.current_user is not None:
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    if request.method == "POST":
        email = validate_email(request.form.get("email"))
        password = request.form.get("password") or ""

        if not email or not password:
            flash("Please enter a valid email address and password.", "danger")
            return render_template("auth/login.html", email=request.form.get("email", ""))

        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE LOWER(email) = LOWER(?)",
            (email,),
        ).fetchone()

        if user is None or not verify_password(user["password_hash"], password):
            flash("Invalid email or password. Please try again.", "danger")
            return render_template("auth/login.html", email=email)

        if not user["is_active"]:
            flash("Your account is currently deactivated. Please contact the administrator.", "danger")
            return render_template("auth/login.html", email=email)

        if not user["is_verified"]:
            session["pending_otp_email"] = user["email"]
            session["pending_otp_purpose"] = (
                "mechanic_registration" if user["role"] == "mechanic" else "customer_registration"
            )
            flash(
                "Your email address is not verified yet. Please verify your 6-digit OTP before logging in.",
                "warning",
            )
            return redirect(url_for("main.verify_otp", email=user["email"]))

        session.clear()
        session["user_id"] = user["id"]
        session["role"] = user["role"]
        session.permanent = True
        current_app.permanent_session_lifetime = timedelta(
            minutes=current_app.config.get("PERMANENT_SESSION_LIFETIME_MINUTES", 120)
        )

        next_url = request.args.get("next")
        if next_url and next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)

        flash(f"Welcome back, {user['full_name']}!", "success")
        return redirect(url_for(dashboard_endpoint_for_role(user["role"])))

    return render_template("auth/login.html")


@main_bp.route("/admin_dashboard")
def admin_dashboard_alias():
    """Route alias redirecting to the Admin Dashboard."""
    return redirect(url_for("admin.dashboard"))


@main_bp.route("/mechanic_dashboard")
def mechanic_dashboard_alias():
    """Route alias redirecting to the Mechanic Dashboard."""
    return redirect(url_for("mechanic.dashboard"))


@main_bp.route("/customer_dashboard")
def customer_dashboard_alias():
    """Route alias redirecting to the Customer Dashboard."""
    return redirect(url_for("customer.dashboard"))


@main_bp.route("/register", methods=["GET", "POST"])
def register():
    """Customer self-registration page with mandatory 6-digit email OTP verification."""
    if g.current_user is not None:
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    form_data = {}
    if request.method == "POST":
        full_name = clean_text(request.form.get("full_name"))
        email = validate_email(request.form.get("email"))
        phone = validate_phone(request.form.get("phone"))
        address = clean_text(request.form.get("address"))
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        form_data = {
            "full_name": full_name,
            "email": request.form.get("email", "").strip(),
            "phone": request.form.get("phone", "").strip(),
            "address": address,
        }

        errors = []
        if len(full_name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if not email:
            errors.append("Please enter a valid email address.")
        if not phone:
            errors.append("Phone number must be exactly 10 digits (0-9 only).")
        pwd_err = validate_password(password)
        if pwd_err:
            errors.append(pwd_err)
        if password != confirm_password:
            errors.append("Password and confirm password do not match.")

        db = get_db()
        existing = (
            db.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email,)).fetchone()
            if email
            else None
        )
        if existing and existing["is_verified"]:
            errors.append("An account with this email address already exists.")
        elif existing and existing["role"] != "customer":
            errors.append("An account with this email address already exists.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("auth/register.html", form_data=form_data)

        if existing and not existing["is_verified"] and existing["role"] == "customer":
            # Refresh unverified customer record and re-send OTP
            db.execute(
                """
                UPDATE users
                SET full_name = ?, phone = ?, address = ?, password_hash = ?
                WHERE id = ?
                """,
                (full_name, phone, address, hash_password(password), existing["id"]),
            )
            user_id = existing["id"]
        else:
            cursor = db.execute(
                """
                INSERT INTO users (full_name, email, phone, address, password_hash, role, is_active, is_verified, must_change_password)
                VALUES (?, ?, ?, ?, ?, 'customer', 1, 0, 0)
                """,
                (full_name, email, phone, address, hash_password(password)),
            )
            user_id = cursor.lastrowid

        expiry_mins = current_app.config.get("OTP_EXPIRY_MINUTES", 10)
        max_attempts = current_app.config.get("OTP_MAX_ATTEMPTS", 5)
        _, otp_code, _ = create_otp_record(
            db,
            user_id,
            email,
            "customer_registration",
            expiry_minutes=expiry_mins,
            max_attempts=max_attempts,
        )

        ok, delivery_mode, mail_msg = deliver_otp(
            email,
            full_name,
            otp_code,
            "customer_registration",
            expiry_minutes=expiry_mins,
        )
        if not ok:
            db.rollback()
            flash(
                f"Unable to send verification OTP email ({mail_msg}). Registration was not completed.",
                "danger",
            )
            return render_template("auth/register.html", form_data=form_data)

        db.commit()
        session["pending_otp_email"] = email
        session["pending_otp_purpose"] = "customer_registration"
        if delivery_mode == "sandbox":
            session["sandbox_otp_preview"] = otp_code
            session["sandbox_otp_email"] = email
            flash(
                "Sandbox OTP Mode active: use the 6-digit verification code displayed below to activate your account.",
                "info",
            )
        else:
            session.pop("sandbox_otp_preview", None)
            session.pop("sandbox_otp_email", None)
            flash(
                f"A 6-digit verification OTP has been sent to {email}. Enter it below to activate your account.",
                "success",
            )
        return redirect(url_for("main.verify_otp", email=email))

    return render_template("auth/register.html", form_data=form_data)


@main_bp.route("/verify-otp", methods=["GET", "POST"])
def verify_otp():
    """Verify the 6-digit OTP sent during Customer or Mechanic first registration."""
    if g.current_user is not None:
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    email = validate_email(request.args.get("email") or session.get("pending_otp_email") or "")
    sandbox_otp = (
        session.get("sandbox_otp_preview")
        if email and session.get("sandbox_otp_email") == email
        else None
    )

    if request.method == "POST":
        email = validate_email(request.form.get("email"))
        otp_code = request.form.get("otp") or ""
        sandbox_otp = (
            session.get("sandbox_otp_preview")
            if email and session.get("sandbox_otp_email") == email
            else None
        )

        if not email:
            flash("Please enter your registered email address.", "danger")
            return render_template(
                "auth/verify_otp.html",
                email=request.form.get("email", ""),
                sandbox_otp=sandbox_otp,
            )

        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE LOWER(email) = LOWER(?)",
            (email,),
        ).fetchone()

        if user is None:
            flash("No pending registration found for that email address.", "danger")
            return render_template("auth/verify_otp.html", email=email, sandbox_otp=sandbox_otp)

        if user["is_verified"]:
            flash("This account is already verified. Please log in.", "info")
            return redirect(url_for("main.login"))

        purpose = (
            "mechanic_registration"
            if user["role"] == "mechanic"
            else "customer_registration"
        )
        ok, msg = verify_otp_record(db, user["id"], purpose, otp_code)
        if not ok:
            session["pending_otp_email"] = email
            flash(msg, "danger")
            return render_template("auth/verify_otp.html", email=email, sandbox_otp=sandbox_otp)

        session.pop("pending_otp_email", None)
        session.pop("pending_otp_purpose", None)
        session.pop("sandbox_otp_preview", None)
        session.pop("sandbox_otp_email", None)
        flash("OTP verified! Your account is now active. Please log in.", "success")
        return redirect(url_for("main.login"))

    return render_template("auth/verify_otp.html", email=email or "", sandbox_otp=sandbox_otp)


@main_bp.route("/resend-otp", methods=["POST"])
def resend_otp():
    """Generate and email a fresh 6-digit OTP for an unverified Customer or Mechanic."""
    email = validate_email(request.form.get("email") or session.get("pending_otp_email") or "")
    if not email:
        flash("Please enter a valid registered email address to resend the OTP.", "danger")
        return redirect(url_for("main.verify_otp"))

    db = get_db()
    user = db.execute(
        "SELECT * FROM users WHERE LOWER(email) = LOWER(?)",
        (email,),
    ).fetchone()

    if user is None:
        flash("No account found for that email address.", "danger")
        return redirect(url_for("main.verify_otp", email=email))

    if user["is_verified"]:
        flash("This account is already verified. You can log in directly.", "info")
        return redirect(url_for("main.login"))

    purpose = (
        "mechanic_registration"
        if user["role"] == "mechanic"
        else "customer_registration"
    )
    cooldown_secs = current_app.config.get("OTP_RESEND_COOLDOWN_SECONDS", 60)
    allowed, wait_secs = check_resend_cooldown(db, user["id"], purpose, cooldown_secs)
    if not allowed:
        flash(
            f"Please wait {wait_secs} second(s) before requesting another OTP.",
            "warning",
        )
        return redirect(url_for("main.verify_otp", email=email))

    expiry_mins = current_app.config.get("OTP_EXPIRY_MINUTES", 10)
    max_attempts = current_app.config.get("OTP_MAX_ATTEMPTS", 5)

    _, otp_code, _ = create_otp_record(
        db,
        user["id"],
        user["email"],
        purpose,
        expiry_minutes=expiry_mins,
        max_attempts=max_attempts,
    )
    ok, delivery_mode, mail_msg = deliver_otp(
        user["email"],
        user["full_name"],
        otp_code,
        purpose,
        expiry_minutes=expiry_mins,
    )
    if not ok:
        db.rollback()
        flash(f"Failed to send OTP email ({mail_msg}). Please check SMTP configuration.", "danger")
        return redirect(url_for("main.verify_otp", email=email))

    db.commit()
    session["pending_otp_email"] = user["email"]
    if delivery_mode == "sandbox":
        session["sandbox_otp_preview"] = otp_code
        session["sandbox_otp_email"] = user["email"]
        flash("Sandbox OTP Mode: a fresh 6-digit OTP is displayed below.", "info")
    else:
        session.pop("sandbox_otp_preview", None)
        session.pop("sandbox_otp_email", None)
        flash(f"A new 6-digit OTP has been sent to {user['email']}.", "success")
    return redirect(url_for("main.verify_otp", email=user["email"]))


@main_bp.route("/logout")
def logout():
    """Clear the user session and redirect to the login page."""
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("main.login"))


@main_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """Step 1 of OTP-based password recovery: request a 6-digit recovery OTP."""
    if g.current_user is not None:
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    if request.method == "POST":
        email = validate_email(request.form.get("email"))
        if not email:
            flash("Please enter a valid registered email address.", "danger")
            return render_template("auth/forgot_password.html", email=request.form.get("email", ""))

        db = get_db()
        user = db.execute(
            "SELECT id, full_name, email, is_active, is_verified FROM users WHERE LOWER(email) = LOWER(?)",
            (email,),
        ).fetchone()

        if user is None or not user["is_active"] or not user["is_verified"]:
            flash(
                "No active verified account found for that email address.",
                "danger",
            )
            return render_template("auth/forgot_password.html", email=email)

        cooldown_secs = current_app.config.get("OTP_RESEND_COOLDOWN_SECONDS", 60)
        allowed, wait_secs = check_resend_cooldown(db, user["id"], "password_reset", cooldown_secs)
        if not allowed:
            flash(
                f"Please wait {wait_secs} second(s) before requesting another recovery OTP.",
                "warning",
            )
            session["reset_otp_email"] = user["email"]
            return redirect(url_for("main.reset_password", email=user["email"]))

        expiry_mins = current_app.config.get("OTP_EXPIRY_MINUTES", 10)
        max_attempts = current_app.config.get("OTP_MAX_ATTEMPTS", 5)
        _, otp_code, _ = create_otp_record(
            db,
            user["id"],
            user["email"],
            "password_reset",
            expiry_minutes=expiry_mins,
            max_attempts=max_attempts,
        )
        ok, delivery_mode, mail_msg = deliver_otp(
            user["email"],
            user["full_name"],
            otp_code,
            "password_reset",
            expiry_minutes=expiry_mins,
        )
        if not ok:
            db.rollback()
            flash(
                f"Unable to send password recovery OTP ({mail_msg}).",
                "danger",
            )
            return render_template("auth/forgot_password.html", email=email)

        db.commit()
        session["reset_otp_email"] = user["email"]
        if delivery_mode == "sandbox":
            session["sandbox_reset_otp"] = otp_code
            session["sandbox_reset_email"] = user["email"]
            flash(
                "Sandbox OTP Mode active: enter the recovery OTP displayed below to reset your password.",
                "info",
            )
        else:
            session.pop("sandbox_reset_otp", None)
            session.pop("sandbox_reset_email", None)
            flash(
                f"A 6-digit password recovery OTP has been sent to {user['email']}.",
                "success",
            )
        return redirect(url_for("main.reset_password", email=user["email"]))

    return render_template("auth/forgot_password.html")


@main_bp.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    """Step 2 of OTP-based password recovery: verify OTP and update password."""
    if g.current_user is not None:
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    email = validate_email(request.args.get("email") or session.get("reset_otp_email") or "")
    sandbox_otp = (
        session.get("sandbox_reset_otp")
        if email and session.get("sandbox_reset_email") == email
        else None
    )

    if request.method == "POST":
        email = validate_email(request.form.get("email"))
        otp_code = request.form.get("otp") or ""
        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""
        sandbox_otp = (
            session.get("sandbox_reset_otp")
            if email and session.get("sandbox_reset_email") == email
            else None
        )

        if not email:
            flash("Please provide a valid email address.", "danger")
            return render_template(
                "auth/reset_password.html",
                email=request.form.get("email", ""),
                sandbox_otp=sandbox_otp,
            )

        pwd_err = validate_password(new_password)
        if pwd_err:
            flash(pwd_err, "danger")
            return render_template("auth/reset_password.html", email=email, sandbox_otp=sandbox_otp)
        if new_password != confirm_password:
            flash("New password and confirmation do not match.", "danger")
            return render_template("auth/reset_password.html", email=email, sandbox_otp=sandbox_otp)

        db = get_db()
        user = db.execute(
            "SELECT id, email, is_active, is_verified FROM users WHERE LOWER(email) = LOWER(?)",
            (email,),
        ).fetchone()

        if user is None or not user["is_active"] or not user["is_verified"]:
            flash("No active verified account matched that email address.", "danger")
            return render_template("auth/reset_password.html", email=email, sandbox_otp=sandbox_otp)

        ok, msg = verify_otp_record(
            db, user["id"], "password_reset", otp_code, activate_user=False
        )
        if not ok:
            flash(msg, "danger")
            return render_template("auth/reset_password.html", email=email, sandbox_otp=sandbox_otp)

        db.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(new_password), user["id"]),
        )
        db.commit()
        session.pop("reset_otp_email", None)
        session.pop("sandbox_reset_otp", None)
        session.pop("sandbox_reset_email", None)
        flash("Password reset successfully! Please log in with your new password.", "success")
        return redirect(url_for("main.login"))

    return render_template("auth/reset_password.html", email=email or "", sandbox_otp=sandbox_otp)


@main_bp.route("/resend-reset-otp", methods=["POST"])
def resend_reset_otp():
    """Resend password recovery OTP with cooldown enforcement."""
    email = validate_email(request.form.get("email") or session.get("reset_otp_email") or "")
    if not email:
        flash("Please enter a valid email address.", "danger")
        return redirect(url_for("main.forgot_password"))

    db = get_db()
    user = db.execute(
        "SELECT id, full_name, email, is_active, is_verified FROM users WHERE LOWER(email) = LOWER(?)",
        (email,),
    ).fetchone()
    if user is None or not user["is_active"] or not user["is_verified"]:
        flash("No active verified account matched that email address.", "danger")
        return redirect(url_for("main.forgot_password"))

    cooldown_secs = current_app.config.get("OTP_RESEND_COOLDOWN_SECONDS", 60)
    allowed, wait_secs = check_resend_cooldown(db, user["id"], "password_reset", cooldown_secs)
    if not allowed:
        flash(
            f"Please wait {wait_secs} second(s) before requesting another recovery OTP.",
            "warning",
        )
        return redirect(url_for("main.reset_password", email=user["email"]))

    expiry_mins = current_app.config.get("OTP_EXPIRY_MINUTES", 10)
    max_attempts = current_app.config.get("OTP_MAX_ATTEMPTS", 5)
    _, otp_code, _ = create_otp_record(
        db, user["id"], user["email"], "password_reset", expiry_mins, max_attempts
    )
    ok, delivery_mode, mail_msg = deliver_otp(
        user["email"], user["full_name"], otp_code, "password_reset", expiry_mins
    )
    if not ok:
        db.rollback()
        flash(f"Failed to send recovery OTP ({mail_msg}).", "danger")
        return redirect(url_for("main.reset_password", email=user["email"]))

    db.commit()
    session["reset_otp_email"] = user["email"]
    if delivery_mode == "sandbox":
        session["sandbox_reset_otp"] = otp_code
        session["sandbox_reset_email"] = user["email"]
        flash("Sandbox OTP Mode: a fresh recovery OTP is displayed below.", "info")
    else:
        session.pop("sandbox_reset_otp", None)
        session.pop("sandbox_reset_email", None)
        flash(f"A new recovery OTP has been sent to {user['email']}.", "success")
    return redirect(url_for("main.reset_password", email=user["email"]))


@main_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    """Allow an authenticated user to change their password."""
    if request.method == "POST":
        current_password = request.form.get("current_password") or ""
        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        db = get_db()
        user = db.execute(
            "SELECT id, password_hash, role FROM users WHERE id = ?",
            (g.current_user["id"],),
        ).fetchone()

        if not verify_password(user["password_hash"], current_password):
            flash("Current password is incorrect.", "danger")
            return render_template("auth/change_password.html")

        pwd_err = validate_password(new_password)
        if pwd_err:
            flash(pwd_err, "danger")
            return render_template("auth/change_password.html")

        if new_password == current_password:
            flash("New password must be different from your current password.", "danger")
            return render_template("auth/change_password.html")

        if new_password != confirm_password:
            flash("New password and confirmation do not match.", "danger")
            return render_template("auth/change_password.html")

        db.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(new_password), user["id"]),
        )
        db.commit()

        flash("Password updated successfully.", "success")
        return redirect(url_for(dashboard_endpoint_for_role(user["role"])))

    return render_template("auth/change_password.html")


@main_bp.route("/bill/<int:bill_id>")
@login_required
def view_bill(bill_id):
    """View and print/save-as-PDF a service bill (accessible by admin or owning customer)."""
    db = get_db()
    bill = db.execute(
        """
        SELECT
            bi.id,
            bi.booking_id,
            bi.customer_id,
            bi.labour_charges,
            bi.service_charges,
            bi.additional_charges,
            bi.tax_rate,
            bi.tax_amount,
            bi.total_amount,
            bi.bill_notes,
            bi.generated_at,
            b.service_type,
            b.preferred_date,
            b.issue_description,
            b.status AS booking_status,
            c.full_name AS customer_name,
            c.email AS customer_email,
            c.phone AS customer_phone,
            c.address AS customer_address,
            v.registration_number,
            v.brand,
            v.model,
            v.vehicle_type,
            v.subcategory,
            v.fuel_type,
            v.year AS vehicle_year,
            mu.full_name AS mechanic_name,
            mu.phone AS mechanic_phone,
            m.specialization AS mechanic_specialization
        FROM bills bi
        JOIN bookings b ON bi.booking_id = b.id
        JOIN users c ON bi.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN mechanics m ON bi.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        WHERE bi.id = ?
        """,
        (bill_id,),
    ).fetchone()

    if bill is None:
        abort(404)

    role = g.current_user["role"]
    if role == "admin":
        pass
    elif role == "customer" and bill["customer_id"] == g.current_user["id"]:
        pass
    else:
        abort(403)

    services_list = db.execute(
        """
        SELECT sc.name, sc.estimated_price
        FROM booking_services bs
        JOIN service_catalogue sc ON bs.service_id = sc.id
        WHERE bs.booking_id = ?
        ORDER BY sc.name
        """,
        (bill["booking_id"],),
    ).fetchall()

    return render_template("customer/bill_view.html", bill=bill, services_list=services_list)
