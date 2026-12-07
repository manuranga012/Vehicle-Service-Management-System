"""Administrator module routes: dashboard, OTP statuses, services, categories, mechanics, bookings, feedback, and billing."""

import os
from decimal import Decimal, ROUND_HALF_UP
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

from backend.auth import hash_password, role_required
from backend.email_service import deliver_otp
from backend.security import create_otp_record
from backend.services import (
    create_notification,
    find_matching_mechanics,
    get_booking_required_skills,
    validate_mechanic_assignment,
)
from backend.validators import (
    AVAILABILITY_STATUSES,
    SKILL_TAGS,
    VEHICLE_TYPES,
    WORKFLOW_STAGES,
    clean_text,
    parse_non_negative_decimal,
    parse_non_negative_float,
    validate_email,
    validate_password,
    validate_phone,
)
from config import BASE_DIR
from database.db import get_db


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")
ALLOWED_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_PHOTO_BYTES = 2 * 1024 * 1024


def _is_valid_image_header(header, ext):
    """Check binary magic bytes match the claimed image extension."""
    if ext in (".jpg", ".jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".webp":
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def _save_mechanic_photo(file_storage):
    """Save an optional uploaded mechanic profile photo after validating type, signature, and size."""
    if not file_storage or not file_storage.filename:
        return ""
    filename = secure_filename(file_storage.filename)
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_PHOTO_EXTS:
        return None
    data = file_storage.read(MAX_PHOTO_BYTES + 1)
    file_storage.seek(0)
    if not data or len(data) > MAX_PHOTO_BYTES or not _is_valid_image_header(data[:16], ext):
        return None
    upload_dir = os.path.join(BASE_DIR, "static", "uploads", "mechanics")
    os.makedirs(upload_dir, exist_ok=True)
    unique_name = f"mech_{os.urandom(6).hex()}{ext}"
    file_storage.save(os.path.join(upload_dir, unique_name))
    return f"uploads/mechanics/{unique_name}"


@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    """Admin dashboard with summary metrics, OTP verification counts, feedback, and recent bookings."""
    db = get_db()

    summary = {
        "customers": db.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'customer'"
        ).fetchone()[0],
        "unverified_customers": db.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'customer' AND is_verified = 0"
        ).fetchone()[0],
        "vehicles": db.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0],
        "pending_requests": db.execute(
            "SELECT COUNT(*) FROM bookings WHERE status = 'Booking Requested'"
        ).fetchone()[0],
        "active_services": db.execute(
            """
            SELECT COUNT(*) FROM bookings
            WHERE status IN ('Booking Approved', 'Mechanic Assigned', 'In Progress')
            """
        ).fetchone()[0],
        "completed_services": db.execute(
            "SELECT COUNT(*) FROM bookings WHERE status IN ('Completed', 'Bill Generated')"
        ).fetchone()[0],
        "mechanics": db.execute(
            "SELECT COUNT(*) FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.is_active = 1 AND u.is_verified = 1"
        ).fetchone()[0],
        "unverified_mechanics": db.execute(
            "SELECT COUNT(*) FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.is_verified = 0"
        ).fetchone()[0],
        "revenue": db.execute(
            "SELECT COALESCE(SUM(total_amount), 0) FROM bills"
        ).fetchone()[0],
        "awaiting_bill": db.execute(
            "SELECT COUNT(*) FROM bookings WHERE status = 'Completed'"
        ).fetchone()[0],
        "feedback_count": db.execute("SELECT COUNT(*) FROM feedback").fetchone()[0],
        "avg_rating": db.execute(
            "SELECT COALESCE(ROUND(AVG(overall_rating), 2), 0) FROM feedback"
        ).fetchone()[0],
        "active_services_catalogue": db.execute(
            "SELECT COUNT(*) FROM service_catalogue WHERE is_active = 1"
        ).fetchone()[0],
    }

    recent_bookings = db.execute(
        """
        SELECT
            b.*,
            c.full_name AS customer_name,
            c.phone AS customer_phone,
            v.registration_number,
            v.brand,
            v.model,
            v.vehicle_type,
            v.subcategory,
            mu.full_name AS mechanic_name,
            bi.id AS bill_id
        FROM bookings b
        JOIN users c ON b.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN assignments a ON b.id = a.booking_id
        LEFT JOIN mechanics m ON a.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        LEFT JOIN bills bi ON b.id = bi.booking_id
        ORDER BY b.created_at DESC, b.id DESC
        LIMIT 8
        """
    ).fetchall()

    recent_feedback = db.execute(
        """
        SELECT f.*, u.full_name AS customer_name, mu.full_name AS mechanic_name, v.registration_number
        FROM feedback f
        JOIN users u ON f.customer_id = u.id
        JOIN bookings b ON f.booking_id = b.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN mechanics m ON f.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        ORDER BY f.created_at DESC
        LIMIT 5
        """
    ).fetchall()

    return render_template(
        "admin/dashboard.html",
        summary=summary,
        recent_bookings=recent_bookings,
        recent_feedback=recent_feedback,
    )


@admin_bp.route("/customers")
@role_required("admin")
def customers():
    """View and manage registered customers including OTP verification status."""
    db = get_db()
    customer_rows = db.execute(
        """
        SELECT
            u.*,
            (SELECT COUNT(*) FROM vehicles v WHERE v.user_id = u.id) AS vehicle_count,
            (SELECT COUNT(*) FROM bookings b WHERE b.customer_id = u.id) AS booking_count
        FROM users u
        WHERE u.role = 'customer'
        ORDER BY u.created_at DESC, u.id DESC
        """
    ).fetchall()
    return render_template("admin/customers.html", customers=customer_rows)


@admin_bp.route("/customers/<int:user_id>/edit", methods=["POST"])
@role_required("admin")
def edit_customer(user_id):
    """Update customer details from the admin panel."""
    db = get_db()
    customer = db.execute(
        "SELECT * FROM users WHERE id = ? AND role = 'customer'", (user_id,)
    ).fetchone()
    if customer is None:
        flash("Customer record not found.", "danger")
        return redirect(url_for("admin.customers"))

    full_name = clean_text(request.form.get("full_name"))
    phone = validate_phone(request.form.get("phone"))
    address = clean_text(request.form.get("address"))

    if len(full_name) < 2:
        flash("Customer name must be at least 2 characters.", "danger")
    elif not phone:
        flash("Phone number must be exactly 10 digits (0-9 only).", "danger")
    else:
        db.execute(
            "UPDATE users SET full_name = ?, phone = ?, address = ? WHERE id = ?",
            (full_name, phone, address, user_id),
        )
        db.commit()
        flash(f"Customer '{full_name}' updated successfully.", "success")

    return redirect(url_for("admin.customers"))


@admin_bp.route("/customers/<int:user_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_customer_status(user_id):
    """Activate or deactivate a customer account."""
    db = get_db()
    customer = db.execute(
        "SELECT id, full_name, is_active FROM users WHERE id = ? AND role = 'customer'",
        (user_id,),
    ).fetchone()
    if customer is None:
        flash("Customer record not found.", "danger")
        return redirect(url_for("admin.customers"))

    new_state = 0 if customer["is_active"] else 1
    db.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_state, user_id))
    db.commit()
    state_label = "activated" if new_state else "deactivated"
    flash(f"Customer '{customer['full_name']}' {state_label}.", "info")
    return redirect(url_for("admin.customers"))


@admin_bp.route("/customers/<int:user_id>/resend-otp", methods=["POST"])
@role_required("admin")
def resend_customer_otp(user_id):
    """Resend verification OTP email to an unverified customer."""
    db = get_db()
    customer = db.execute(
        "SELECT * FROM users WHERE id = ? AND role = 'customer'", (user_id,)
    ).fetchone()
    if customer is None:
        flash("Customer not found.", "danger")
        return redirect(url_for("admin.customers"))
    if customer["is_verified"]:
        flash("Customer is already OTP verified.", "info")
        return redirect(url_for("admin.customers"))

    expiry_mins = current_app.config.get("OTP_EXPIRY_MINUTES", 10)
    max_attempts = current_app.config.get("OTP_MAX_ATTEMPTS", 5)
    _, otp_code, _ = create_otp_record(
        db, customer["id"], customer["email"], "customer_registration", expiry_mins, max_attempts
    )
    ok, delivery_mode, mail_msg = deliver_otp(
        customer["email"], customer["full_name"], otp_code, "customer_registration", expiry_mins
    )
    if not ok:
        db.rollback()
        flash(f"Failed to send OTP to {customer['email']}: {mail_msg}", "danger")
        return redirect(url_for("admin.customers"))

    db.commit()
    if delivery_mode == "sandbox":
        flash(
            f"Sandbox OTP Mode for {customer['email']}: verification OTP is {otp_code} (enter at /verify-otp).",
            "info",
        )
    else:
        flash(f"Verification OTP resent to {customer['email']}.", "success")
    return redirect(url_for("admin.customers"))


@admin_bp.route("/vehicles")
@role_required("admin")
def vehicles():
    """View all registered vehicles across all customers."""
    db = get_db()
    vehicle_rows = db.execute(
        """
        SELECT
            v.*,
            vc.display_name AS category_display,
            u.full_name AS owner_name,
            u.email AS owner_email,
            u.phone AS owner_phone,
            (SELECT COUNT(*) FROM bookings b WHERE b.vehicle_id = v.id) AS booking_count
        FROM vehicles v
        JOIN users u ON v.user_id = u.id
        LEFT JOIN vehicle_categories vc ON v.category_id = vc.id
        ORDER BY v.created_at DESC, v.id DESC
        """
    ).fetchall()
    return render_template("admin/vehicles.html", vehicles=vehicle_rows)


@admin_bp.route("/bookings")
@role_required("admin")
def bookings():
    """View all bookings, qualified mechanic recommendations, approve/reject, assign, and bill."""
    db = get_db()
    status_filter = clean_text(request.args.get("status"))

    query = """
        SELECT
            b.*,
            c.full_name AS customer_name,
            c.email AS customer_email,
            c.phone AS customer_phone,
            v.registration_number,
            v.brand,
            v.model,
            v.vehicle_type,
            v.subcategory,
            v.fuel_type,
            v.category_id,
            vc.display_name AS category_display,
            a.mechanic_id AS assigned_mechanic_id,
            a.assigned_at,
            a.notes AS assignment_notes,
            mu.full_name AS mechanic_name,
            mu.phone AS mechanic_phone,
            m.specialization AS mechanic_specialization,
            pmu.full_name AS preferred_mechanic_name,
            bi.id AS bill_id,
            bi.total_amount AS bill_amount
        FROM bookings b
        JOIN users c ON b.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN vehicle_categories vc ON v.category_id = vc.id
        LEFT JOIN assignments a ON b.id = a.booking_id
        LEFT JOIN mechanics m ON a.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        LEFT JOIN mechanics pm ON b.preferred_mechanic_id = pm.id
        LEFT JOIN users pmu ON pm.user_id = pmu.id
        LEFT JOIN bills bi ON b.id = bi.booking_id
    """
    params = []
    if status_filter and status_filter in (WORKFLOW_STAGES + ["Booking Rejected"]):
        query += " WHERE b.status = ?"
        params.append(status_filter)

    query += " ORDER BY b.created_at DESC, b.id DESC"
    booking_rows = db.execute(query, params).fetchall()

    qualified_by_booking = {}
    updates_by_booking = {}

    if booking_rows:
        ids = [row["id"] for row in booking_rows]
        placeholders = ",".join("?" for _ in ids)

        bs_rows = db.execute(
            f"""
            SELECT bs.booking_id, bs.service_id, sc.estimated_price
            FROM booking_services bs
            JOIN service_catalogue sc ON bs.service_id = sc.id
            WHERE bs.booking_id IN ({placeholders})
            """,
            ids,
        ).fetchall()
        service_ids_by_booking = {}
        service_estimate_by_booking = {}
        for bs in bs_rows:
            service_ids_by_booking.setdefault(bs["booking_id"], []).append(bs["service_id"])
            service_estimate_by_booking[bs["booking_id"]] = (
                service_estimate_by_booking.get(bs["booking_id"], Decimal("0.00"))
                + Decimal(str(bs["estimated_price"] or 0))
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        required_skills_by_booking = {}
        for row in booking_rows:
            _, req_display = get_booking_required_skills(db, row["id"], row["service_type"])
            required_skills_by_booking[row["id"]] = req_display
            if row["status"] in ("Booking Approved", "Mechanic Assigned"):
                s_ids = service_ids_by_booking.get(row["id"], [])
                if not s_ids and row["service_type"]:
                    names = [n.strip() for n in row["service_type"].split(",") if n.strip()]
                    if names:
                        ph = ",".join("?" for _ in names)
                        s_ids = [
                            r["id"]
                            for r in db.execute(
                                f"SELECT id FROM service_catalogue WHERE name IN ({ph})",
                                names,
                            ).fetchall()
                        ]
                qualified_by_booking[row["id"]] = find_matching_mechanics(
                    db,
                    row["category_id"],
                    s_ids,
                    preferred_date=row["preferred_date"],
                    exclude_booking_id=row["id"],
                )

        update_rows = db.execute(
            f"""
            SELECT su.*, u.full_name AS updated_by_name, u.role AS updated_by_role
            FROM service_updates su
            JOIN users u ON su.updated_by = u.id
            WHERE su.booking_id IN ({placeholders})
            ORDER BY su.updated_at ASC, su.id ASC
            """,
            ids,
        ).fetchall()
        for upd in update_rows:
            updates_by_booking.setdefault(upd["booking_id"], []).append(upd)

    all_active_mechanics = db.execute(
        """
        SELECT m.id, u.full_name, m.specialization, m.experience_years, m.availability_status,
               (SELECT COUNT(*) FROM assignments a
                JOIN bookings bk ON a.booking_id = bk.id
                WHERE a.mechanic_id = m.id AND bk.status IN ('Mechanic Assigned', 'In Progress')) AS active_jobs
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        WHERE u.is_active = 1 AND u.is_verified = 1
        ORDER BY u.full_name
        """
    ).fetchall()

    service_estimate_by_booking = service_estimate_by_booking if booking_rows else {}
    required_skills_by_booking = required_skills_by_booking if booking_rows else {}

    return render_template(
        "admin/bookings.html",
        bookings=booking_rows,
        mechanics=all_active_mechanics,
        qualified_by_booking=qualified_by_booking,
        required_skills_by_booking=required_skills_by_booking,
        service_estimate_by_booking=service_estimate_by_booking,
        updates_by_booking=updates_by_booking,
        status_filter=status_filter,
        all_statuses=WORKFLOW_STAGES + ["Booking Rejected"],
    )


@admin_bp.route("/bookings/<int:booking_id>/approve", methods=["POST"])
@role_required("admin")
def approve_booking(booking_id):
    """Approve a pending service request and notify customer."""
    db = get_db()
    booking = db.execute(
        """
        SELECT b.*, v.registration_number, v.brand, v.model
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if booking is None:
        flash("Booking not found.", "danger")
        return redirect(url_for("admin.bookings"))

    if booking["status"] != "Booking Requested":
        flash("Only 'Booking Requested' bookings can be approved.", "warning")
        return redirect(url_for("admin.bookings"))

    db.execute(
        """
        UPDATE bookings
        SET status = 'Booking Approved', updated_at = datetime('now', 'localtime')
        WHERE id = ?
        """,
        (booking_id,),
    )
    db.execute(
        """
        INSERT INTO service_updates (booking_id, updated_by, status, repair_notes)
        VALUES (?, ?, 'Booking Approved', 'Service request approved by administrator.')
        """,
        (booking_id, g.current_user["id"]),
    )
    create_notification(
        db,
        booking["customer_id"],
        booking_id,
        "Booking Approved",
        f"Your service booking #{booking_id} for {booking['brand']} {booking['model']} ({booking['registration_number']}) has been approved.",
    )
    db.commit()
    flash(f"Booking #{booking_id} approved. You can now assign a mechanic.", "success")
    return redirect(url_for("admin.bookings"))


@admin_bp.route("/bookings/<int:booking_id>/reject", methods=["POST"])
@role_required("admin")
def reject_booking(booking_id):
    """Reject a pending service request and notify customer."""
    db = get_db()
    booking = db.execute(
        """
        SELECT b.*, v.registration_number, v.brand, v.model
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if booking is None:
        flash("Booking not found.", "danger")
        return redirect(url_for("admin.bookings"))

    if booking["status"] != "Booking Requested":
        flash("Only 'Booking Requested' bookings can be rejected.", "warning")
        return redirect(url_for("admin.bookings"))

    reason = clean_text(request.form.get("rejection_reason")) or "Slot unavailable on requested date."
    db.execute(
        """
        UPDATE bookings
        SET status = 'Booking Rejected', rejection_reason = ?, updated_at = datetime('now', 'localtime')
        WHERE id = ?
        """,
        (reason, booking_id),
    )
    db.execute(
        """
        INSERT INTO service_updates (booking_id, updated_by, status, repair_notes)
        VALUES (?, ?, 'Booking Rejected', ?)
        """,
        (booking_id, g.current_user["id"], f"Booking rejected: {reason}"),
    )
    create_notification(
        db,
        booking["customer_id"],
        booking_id,
        "Booking Rejected",
        f"Your booking #{booking_id} ({booking['registration_number']}) was rejected. Reason: {reason}",
    )
    db.commit()
    flash(f"Booking #{booking_id} rejected.", "info")
    return redirect(url_for("admin.bookings"))


@admin_bp.route("/bookings/<int:booking_id>/assign", methods=["POST"])
@role_required("admin")
def assign_mechanic(booking_id):
    """Assign an eligible, verified, available mechanic with all required skills."""
    db = get_db()
    booking = db.execute(
        """
        SELECT b.*, v.registration_number, v.brand, v.model, v.category_id
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if booking is None:
        flash("Booking not found.", "danger")
        return redirect(url_for("admin.bookings"))

    if booking["status"] not in ("Booking Approved", "Mechanic Assigned"):
        flash(
            "Mechanics can only be assigned to 'Booking Approved' or 'Mechanic Assigned' bookings.",
            "warning",
        )
        return redirect(url_for("admin.bookings"))

    mechanic_id = request.form.get("mechanic_id", type=int)
    notes = clean_text(request.form.get("notes"))

    mechanic, assign_err = validate_mechanic_assignment(db, booking, mechanic_id)
    if assign_err:
        flash(assign_err, "danger")
        return redirect(url_for("admin.bookings"))

    existing_assignment = db.execute(
        "SELECT id FROM assignments WHERE booking_id = ?", (booking_id,)
    ).fetchone()

    if existing_assignment:
        db.execute(
            """
            UPDATE assignments
            SET mechanic_id = ?, assigned_by = ?, assigned_at = datetime('now', 'localtime'), notes = ?
            WHERE booking_id = ?
            """,
            (mechanic["id"], g.current_user["id"], notes, booking_id),
        )
    else:
        db.execute(
            """
            INSERT INTO assignments (booking_id, mechanic_id, assigned_by, notes)
            VALUES (?, ?, ?, ?)
            """,
            (booking_id, mechanic["id"], g.current_user["id"], notes),
        )

    db.execute(
        """
        UPDATE bookings
        SET status = 'Mechanic Assigned', updated_at = datetime('now', 'localtime')
        WHERE id = ?
        """,
        (booking_id,),
    )
    db.execute(
        """
        INSERT INTO service_updates (booking_id, updated_by, status, repair_notes)
        VALUES (?, ?, 'Mechanic Assigned', ?)
        """,
        (
            booking_id,
            g.current_user["id"],
            f"Assigned to mechanic {mechanic['full_name']}." + (f" Note: {notes}" if notes else ""),
        ),
    )
    create_notification(
        db,
        booking["customer_id"],
        booking_id,
        "Mechanic Assigned",
        f"Mechanic {mechanic['full_name']} ({mechanic['specialization']}) has been assigned to Booking #{booking_id} ({booking['registration_number']}).",
    )
    db.commit()
    flash(f"Mechanic {mechanic['full_name']} assigned to Booking #{booking_id}.", "success")
    return redirect(url_for("admin.bookings"))


@admin_bp.route("/bookings/<int:booking_id>/delete", methods=["POST"])
@role_required("admin")
def delete_booking(booking_id):
    """Remove a requested or rejected booking record safely."""
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if booking is None:
        flash("Booking not found.", "danger")
        return redirect(url_for("admin.bookings"))

    if booking["status"] not in ("Booking Requested", "Booking Rejected"):
        flash(
            "Only 'Booking Requested' or 'Booking Rejected' records can be deleted.",
            "warning",
        )
        return redirect(url_for("admin.bookings"))

    db.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
    db.commit()
    flash(f"Booking #{booking_id} deleted.", "info")
    return redirect(url_for("admin.bookings"))


@admin_bp.route("/mechanics")
@role_required("admin")
def mechanics():
    """List and manage mechanic accounts, OTP status, skills, categories, and ratings."""
    db = get_db()
    mechanic_rows = db.execute(
        """
        SELECT
            m.*,
            u.full_name,
            u.email,
            u.phone,
            u.address,
            u.is_active,
            u.is_verified,
            (SELECT COUNT(*) FROM assignments a
             JOIN bookings b ON a.booking_id = b.id
             WHERE a.mechanic_id = m.id AND b.status IN ('Mechanic Assigned', 'In Progress')) AS active_jobs,
            (SELECT COUNT(*) FROM assignments a
             JOIN bookings b ON a.booking_id = b.id
             WHERE a.mechanic_id = m.id AND b.status IN ('Completed', 'Bill Generated')) AS completed_jobs,
            COALESCE((SELECT ROUND(AVG(f.overall_rating), 2) FROM feedback f WHERE f.mechanic_id = m.id), 0) AS avg_rating,
            (SELECT COUNT(*) FROM feedback f WHERE f.mechanic_id = m.id) AS rating_count
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        ORDER BY u.full_name
        """
    ).fetchall()

    categories = db.execute(
        "SELECT * FROM vehicle_categories WHERE is_active = 1 ORDER BY id"
    ).fetchall()

    mech_cat_rows = db.execute(
        """
        SELECT mc.mechanic_id, vc.id AS category_id, vc.display_name
        FROM mechanic_categories mc
        JOIN vehicle_categories vc ON mc.category_id = vc.id
        """
    ).fetchall()
    mech_cat_ids = {}
    mech_cat_names = {}
    for row in mech_cat_rows:
        mech_cat_ids.setdefault(row["mechanic_id"], set()).add(row["category_id"])
        mech_cat_names.setdefault(row["mechanic_id"], []).append(row["display_name"])

    return render_template(
        "admin/mechanics.html",
        mechanics=mechanic_rows,
        availability_statuses=AVAILABILITY_STATUSES,
        categories=categories,
        skill_tags=SKILL_TAGS,
        mech_cat_ids=mech_cat_ids,
        mech_cat_names=mech_cat_names,
    )


@admin_bp.route("/mechanics/add", methods=["POST"])
@role_required("admin")
def add_mechanic():
    """Create a new mechanic account (OTP-pending until verified) and send OTP email."""
    db = get_db()
    full_name = clean_text(request.form.get("full_name"))
    email = validate_email(request.form.get("email"))
    phone = validate_phone(request.form.get("phone"))
    address = clean_text(request.form.get("address"))
    specialization = clean_text(request.form.get("specialization")) or "General Service & Maintenance"
    availability = clean_text(request.form.get("availability_status")) or "Available"
    password = request.form.get("password") or ""
    category_ids = request.form.getlist("category_ids")
    selected_skills = request.form.getlist("skills")
    custom_skills = clean_text(request.form.get("custom_skills"))

    raw_exp = clean_text(request.form.get("experience_years"))
    if raw_exp == "":
        experience_years = 0
    else:
        try:
            experience_years = int(raw_exp)
        except ValueError:
            experience_years = -1

    if len(full_name) < 2:
        flash("Mechanic name must be at least 2 characters.", "danger")
        return redirect(url_for("admin.mechanics"))
    if not email or not phone:
        flash("Please enter a valid email address and a 10-digit phone number (0-9 only).", "danger")
        return redirect(url_for("admin.mechanics"))
    if experience_years < 0 or experience_years > 60:
        flash("Experience years must be between 0 and 60.", "danger")
        return redirect(url_for("admin.mechanics"))
    if availability not in AVAILABILITY_STATUSES:
        flash("Invalid availability status.", "danger")
        return redirect(url_for("admin.mechanics"))
    pwd_err = validate_password(password)
    if pwd_err:
        flash(pwd_err, "danger")
        return redirect(url_for("admin.mechanics"))

    if db.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (email,)).fetchone():
        flash(f"An account with email {email} already exists.", "danger")
        return redirect(url_for("admin.mechanics"))

    photo_path = _save_mechanic_photo(request.files.get("profile_photo"))
    if photo_path is None:
        flash("Profile photo must be JPG, PNG, or WEBP.", "danger")
        return redirect(url_for("admin.mechanics"))

    all_skills = [s.strip() for s in selected_skills if s.strip()]
    if custom_skills:
        all_skills.extend([s.strip() for s in custom_skills.split(",") if s.strip()])
    skills_str = ", ".join(dict.fromkeys(all_skills)) or "General Service"

    cursor = db.execute(
        """
        INSERT INTO users (full_name, email, phone, address, password_hash, role, is_active, is_verified, must_change_password)
        VALUES (?, ?, ?, ?, ?, 'mechanic', 1, 0, 0)
        """,
        (full_name, email, phone, address, hash_password(password)),
    )
    user_id = cursor.lastrowid
    mech_cursor = db.execute(
        """
        INSERT INTO mechanics (user_id, specialization, experience_years, availability_status, profile_photo, skills)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, specialization, experience_years, availability, photo_path, skills_str),
    )
    mech_id = mech_cursor.lastrowid

    if not category_ids:
        default_cats = db.execute("SELECT id FROM vehicle_categories WHERE is_active = 1").fetchall()
        category_ids = [str(r["id"]) for r in default_cats]

    for cid in category_ids:
        try:
            db.execute(
                "INSERT OR IGNORE INTO mechanic_categories (mechanic_id, category_id) VALUES (?, ?)",
                (mech_id, int(cid)),
            )
        except ValueError:
            continue

    expiry_mins = current_app.config.get("OTP_EXPIRY_MINUTES", 10)
    max_attempts = current_app.config.get("OTP_MAX_ATTEMPTS", 5)
    _, otp_code, _ = create_otp_record(
        db, user_id, email, "mechanic_registration", expiry_mins, max_attempts
    )
    ok, delivery_mode, mail_msg = deliver_otp(
        email, full_name, otp_code, "mechanic_registration", expiry_mins
    )
    db.commit()

    if ok and delivery_mode == "sandbox":
        flash(
            f"Mechanic '{full_name}' created (Pending OTP). Sandbox OTP Mode active — verification OTP: {otp_code} (verify at /verify-otp).",
            "info",
        )
    elif ok:
        flash(
            f"Mechanic '{full_name}' created and verification OTP sent to {email}. Mechanic must verify OTP before logging in.",
            "success",
        )
    else:
        flash(
            f"Mechanic '{full_name}' saved as Pending OTP Verification, but OTP email failed to send ({mail_msg}). Configure SMTP and click Resend OTP.",
            "danger",
        )

    return redirect(url_for("admin.mechanics"))


@admin_bp.route("/mechanics/<int:mechanic_id>/resend-otp", methods=["POST"])
@role_required("admin")
def resend_mechanic_otp(mechanic_id):
    """Resend verification OTP email to an unverified mechanic."""
    db = get_db()
    mech = db.execute(
        """
        SELECT m.id, u.id AS user_id, u.full_name, u.email, u.is_verified
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        WHERE m.id = ?
        """,
        (mechanic_id,),
    ).fetchone()
    if mech is None:
        flash("Mechanic record not found.", "danger")
        return redirect(url_for("admin.mechanics"))
    if mech["is_verified"]:
        flash("This mechanic is already verified.", "info")
        return redirect(url_for("admin.mechanics"))

    expiry_mins = current_app.config.get("OTP_EXPIRY_MINUTES", 10)
    max_attempts = current_app.config.get("OTP_MAX_ATTEMPTS", 5)
    _, otp_code, _ = create_otp_record(
        db, mech["user_id"], mech["email"], "mechanic_registration", expiry_mins, max_attempts
    )
    ok, delivery_mode, mail_msg = deliver_otp(
        mech["email"], mech["full_name"], otp_code, "mechanic_registration", expiry_mins
    )
    if not ok:
        db.rollback()
        flash(f"Failed to send OTP to {mech['email']}: {mail_msg}", "danger")
        return redirect(url_for("admin.mechanics"))

    db.commit()
    if delivery_mode == "sandbox":
        flash(
            f"Sandbox OTP Mode for {mech['email']}: verification OTP is {otp_code} (enter at /verify-otp).",
            "info",
        )
    else:
        flash(f"Verification OTP sent to {mech['email']}.", "success")
    return redirect(url_for("admin.mechanics"))


@admin_bp.route("/mechanics/<int:mechanic_id>/edit", methods=["POST"])
@role_required("admin")
def edit_mechanic(mechanic_id):
    """Update an existing mechanic's account, skills, categories handled, and photo."""
    db = get_db()
    mech = db.execute("SELECT * FROM mechanics WHERE id = ?", (mechanic_id,)).fetchone()
    if mech is None:
        flash("Mechanic record not found.", "danger")
        return redirect(url_for("admin.mechanics"))

    full_name = clean_text(request.form.get("full_name"))
    phone = validate_phone(request.form.get("phone"))
    address = clean_text(request.form.get("address"))
    specialization = clean_text(request.form.get("specialization")) or mech["specialization"]
    availability = clean_text(request.form.get("availability_status"))
    new_password = request.form.get("new_password") or ""
    category_ids = request.form.getlist("category_ids")
    selected_skills = request.form.getlist("skills")
    custom_skills = clean_text(request.form.get("custom_skills"))

    try:
        experience_years = int(request.form.get("experience_years", "0"))
    except ValueError:
        experience_years = -1

    if len(full_name) < 2 or not phone:
        flash("Please provide a valid name and a 10-digit phone number (0-9 only).", "danger")
        return redirect(url_for("admin.mechanics"))
    if experience_years < 0 or experience_years > 60:
        flash("Experience years must be between 0 and 60.", "danger")
        return redirect(url_for("admin.mechanics"))
    if availability not in AVAILABILITY_STATUSES:
        flash("Invalid availability status.", "danger")
        return redirect(url_for("admin.mechanics"))
    if new_password:
        pwd_err = validate_password(new_password)
        if pwd_err:
            flash(pwd_err, "danger")
            return redirect(url_for("admin.mechanics"))

    photo_path = mech["profile_photo"]
    if "profile_photo" in request.files and request.files["profile_photo"].filename:
        saved = _save_mechanic_photo(request.files["profile_photo"])
        if saved is None:
            flash("Profile photo must be JPG, PNG, or WEBP.", "danger")
            return redirect(url_for("admin.mechanics"))
        photo_path = saved

    all_skills = [s.strip() for s in selected_skills if s.strip()]
    if custom_skills:
        all_skills.extend([s.strip() for s in custom_skills.split(",") if s.strip()])
    skills_str = ", ".join(dict.fromkeys(all_skills)) if all_skills else mech["skills"]

    db.execute(
        "UPDATE users SET full_name = ?, phone = ?, address = ? WHERE id = ?",
        (full_name, phone, address, mech["user_id"]),
    )
    if new_password:
        db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(new_password), mech["user_id"]),
        )
    db.execute(
        """
        UPDATE mechanics
        SET specialization = ?, experience_years = ?, availability_status = ?, profile_photo = ?, skills = ?
        WHERE id = ?
        """,
        (specialization, experience_years, availability, photo_path, skills_str, mechanic_id),
    )

    if category_ids:
        db.execute("DELETE FROM mechanic_categories WHERE mechanic_id = ?", (mechanic_id,))
        for cid in category_ids:
            try:
                db.execute(
                    "INSERT OR IGNORE INTO mechanic_categories (mechanic_id, category_id) VALUES (?, ?)",
                    (mechanic_id, int(cid)),
                )
            except ValueError:
                continue

    db.commit()
    flash(f"Mechanic '{full_name}' updated successfully.", "success")
    return redirect(url_for("admin.mechanics"))


@admin_bp.route("/mechanics/<int:mechanic_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_mechanic_status(mechanic_id):
    """Enable or disable a mechanic's login access."""
    db = get_db()
    mech = db.execute(
        """
        SELECT m.id, u.id AS user_id, u.full_name, u.is_active
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        WHERE m.id = ?
        """,
        (mechanic_id,),
    ).fetchone()
    if mech is None:
        flash("Mechanic record not found.", "danger")
        return redirect(url_for("admin.mechanics"))

    new_state = 0 if mech["is_active"] else 1
    db.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_state, mech["user_id"]))
    db.commit()
    flash(
        f"Mechanic '{mech['full_name']}' {'activated' if new_state else 'deactivated'}.",
        "info",
    )
    return redirect(url_for("admin.mechanics"))


@admin_bp.route("/services")
@role_required("admin")
def services():
    """Manage configurable service catalogue and vehicle category compatibility."""
    db = get_db()
    service_rows = db.execute(
        "SELECT * FROM service_catalogue ORDER BY is_active DESC, name ASC"
    ).fetchall()
    categories = db.execute(
        "SELECT * FROM vehicle_categories ORDER BY id"
    ).fetchall()

    compat_rows = db.execute(
        """
        SELECT svc.service_id, vc.id AS category_id, vc.display_name
        FROM service_vehicle_compatibility svc
        JOIN vehicle_categories vc ON svc.category_id = vc.id
        """
    ).fetchall()
    compat_ids_by_service = {}
    compat_names_by_service = {}
    for row in compat_rows:
        compat_ids_by_service.setdefault(row["service_id"], set()).add(row["category_id"])
        compat_names_by_service.setdefault(row["service_id"], []).append(row["display_name"])

    return render_template(
        "admin/services.html",
        services=service_rows,
        categories=categories,
        skill_tags=SKILL_TAGS,
        compat_ids_by_service=compat_ids_by_service,
        compat_names_by_service=compat_names_by_service,
    )


@admin_bp.route("/services/add", methods=["POST"])
@role_required("admin")
def add_service():
    """Add a new service to the service catalogue with compatible vehicle categories."""
    db = get_db()
    name = clean_text(request.form.get("name"))
    description = clean_text(request.form.get("description"))
    skill_tag = clean_text(request.form.get("skill_tag")) or "General Service"
    price, price_err = parse_non_negative_float(request.form.get("estimated_price"), "Estimated price")
    category_ids = request.form.getlist("category_ids")

    if len(name) < 2:
        flash("Service name must be at least 2 characters.", "danger")
        return redirect(url_for("admin.services"))
    if price_err:
        flash(price_err, "danger")
        return redirect(url_for("admin.services"))
    if not category_ids:
        flash("Select at least one compatible vehicle category.", "danger")
        return redirect(url_for("admin.services"))
    if db.execute("SELECT id FROM service_catalogue WHERE LOWER(name) = LOWER(?)", (name,)).fetchone():
        flash(f"Service '{name}' already exists.", "danger")
        return redirect(url_for("admin.services"))

    cur = db.execute(
        """
        INSERT INTO service_catalogue (name, description, skill_tag, estimated_price, is_active)
        VALUES (?, ?, ?, ?, 1)
        """,
        (name, description, skill_tag, price),
    )
    svc_id = cur.lastrowid
    for cid in category_ids:
        try:
            db.execute(
                "INSERT OR IGNORE INTO service_vehicle_compatibility (service_id, category_id) VALUES (?, ?)",
                (svc_id, int(cid)),
            )
        except ValueError:
            continue
    db.commit()
    flash(f"Service '{name}' added to catalogue.", "success")
    return redirect(url_for("admin.services"))


@admin_bp.route("/services/<int:service_id>/edit", methods=["POST"])
@role_required("admin")
def edit_service(service_id):
    """Modify an existing service's details and compatible vehicle categories."""
    db = get_db()
    svc = db.execute("SELECT * FROM service_catalogue WHERE id = ?", (service_id,)).fetchone()
    if svc is None:
        flash("Service not found.", "danger")
        return redirect(url_for("admin.services"))

    name = clean_text(request.form.get("name"))
    description = clean_text(request.form.get("description"))
    skill_tag = clean_text(request.form.get("skill_tag")) or svc["skill_tag"]
    price, price_err = parse_non_negative_float(request.form.get("estimated_price"), "Estimated price")
    category_ids = request.form.getlist("category_ids")

    if len(name) < 2 or price_err or not category_ids:
        flash(price_err or "Provide a valid service name and at least one compatible category.", "danger")
        return redirect(url_for("admin.services"))

    conflict = db.execute(
        "SELECT id FROM service_catalogue WHERE LOWER(name) = LOWER(?) AND id != ?",
        (name, service_id),
    ).fetchone()
    if conflict:
        flash(f"Another service named '{name}' already exists.", "danger")
        return redirect(url_for("admin.services"))

    db.execute(
        """
        UPDATE service_catalogue
        SET name = ?, description = ?, skill_tag = ?, estimated_price = ?
        WHERE id = ?
        """,
        (name, description, skill_tag, price, service_id),
    )
    db.execute("DELETE FROM service_vehicle_compatibility WHERE service_id = ?", (service_id,))
    for cid in category_ids:
        try:
            db.execute(
                "INSERT OR IGNORE INTO service_vehicle_compatibility (service_id, category_id) VALUES (?, ?)",
                (service_id, int(cid)),
            )
        except ValueError:
            continue
    db.commit()
    flash(f"Service '{name}' updated.", "success")
    return redirect(url_for("admin.services"))


@admin_bp.route("/services/<int:service_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_service_status(service_id):
    """Activate or deactivate a service in the catalogue."""
    db = get_db()
    svc = db.execute("SELECT * FROM service_catalogue WHERE id = ?", (service_id,)).fetchone()
    if svc is None:
        flash("Service not found.", "danger")
        return redirect(url_for("admin.services"))

    new_state = 0 if svc["is_active"] else 1
    db.execute("UPDATE service_catalogue SET is_active = ? WHERE id = ?", (new_state, service_id))
    db.commit()
    flash(f"Service '{svc['name']}' {'activated' if new_state else 'deactivated'}.", "info")
    return redirect(url_for("admin.services"))


@admin_bp.route("/categories")
@role_required("admin")
def categories():
    """Manage vehicle categories and subcategories."""
    db = get_db()
    cat_rows = db.execute(
        """
        SELECT
            vc.*,
            (SELECT COUNT(*) FROM vehicles v WHERE v.category_id = vc.id) AS vehicle_count,
            (SELECT COUNT(*) FROM service_vehicle_compatibility svc WHERE svc.category_id = vc.id) AS service_count
        FROM vehicle_categories vc
        ORDER BY vc.id
        """
    ).fetchall()
    return render_template(
        "admin/categories.html",
        categories=cat_rows,
        vehicle_types=VEHICLE_TYPES,
    )


@admin_bp.route("/categories/add", methods=["POST"])
@role_required("admin")
def add_category():
    """Add a new vehicle category / subcategory."""
    db = get_db()
    vehicle_type = clean_text(request.form.get("vehicle_type"))
    subcategory = clean_text(request.form.get("subcategory"))
    display_name = clean_text(request.form.get("display_name")) or f"{vehicle_type} - {subcategory}"
    description = clean_text(request.form.get("description"))

    if vehicle_type not in VEHICLE_TYPES:
        flash("Please select a valid base vehicle type.", "danger")
        return redirect(url_for("admin.categories"))
    if len(subcategory) < 2:
        flash("Please enter a valid subcategory name.", "danger")
        return redirect(url_for("admin.categories"))
    if db.execute(
        "SELECT id FROM vehicle_categories WHERE LOWER(display_name) = LOWER(?)",
        (display_name,),
    ).fetchone():
        flash(f"Category '{display_name}' already exists.", "danger")
        return redirect(url_for("admin.categories"))

    db.execute(
        """
        INSERT INTO vehicle_categories (vehicle_type, subcategory, display_name, description, is_active)
        VALUES (?, ?, ?, ?, 1)
        """,
        (vehicle_type, subcategory, display_name, description),
    )
    db.commit()
    flash(f"Vehicle category '{display_name}' added.", "success")
    return redirect(url_for("admin.categories"))


@admin_bp.route("/categories/<int:category_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_category_status(category_id):
    """Enable or disable a vehicle category."""
    db = get_db()
    cat = db.execute("SELECT * FROM vehicle_categories WHERE id = ?", (category_id,)).fetchone()
    if cat is None:
        flash("Category not found.", "danger")
        return redirect(url_for("admin.categories"))

    new_state = 0 if cat["is_active"] else 1
    db.execute("UPDATE vehicle_categories SET is_active = ? WHERE id = ?", (new_state, category_id))
    db.commit()
    flash(
        f"Category '{cat['display_name']}' {'activated' if new_state else 'deactivated'}.",
        "info",
    )
    return redirect(url_for("admin.categories"))


@admin_bp.route("/feedback")
@role_required("admin")
def feedback():
    """View all customer feedback ratings, comments, and mechanic performance rankings."""
    db = get_db()
    feedback_rows = db.execute(
        """
        SELECT
            f.*,
            c.full_name AS customer_name,
            c.email AS customer_email,
            b.service_type,
            v.registration_number,
            v.brand,
            v.model,
            mu.full_name AS mechanic_name
        FROM feedback f
        JOIN users c ON f.customer_id = c.id
        JOIN bookings b ON f.booking_id = b.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN mechanics m ON f.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        ORDER BY f.created_at DESC, f.id DESC
        """
    ).fetchall()

    mechanic_performance = db.execute(
        """
        SELECT
            m.id,
            u.full_name,
            m.specialization,
            m.experience_years,
            m.availability_status,
            m.skills,
            (SELECT COUNT(*) FROM assignments a
             JOIN bookings b ON a.booking_id = b.id
             WHERE a.mechanic_id = m.id AND b.status IN ('Completed', 'Bill Generated')) AS completed_jobs,
            COALESCE((SELECT ROUND(AVG(f.overall_rating), 2) FROM feedback f WHERE f.mechanic_id = m.id), 0) AS avg_overall,
            COALESCE((SELECT ROUND(AVG(f.service_quality), 2) FROM feedback f WHERE f.mechanic_id = m.id), 0) AS avg_quality,
            COALESCE((SELECT ROUND(AVG(f.mechanic_behaviour), 2) FROM feedback f WHERE f.mechanic_id = m.id), 0) AS avg_behaviour,
            (SELECT COUNT(*) FROM feedback f WHERE f.mechanic_id = m.id) AS total_reviews
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        ORDER BY avg_overall DESC, completed_jobs DESC
        """
    ).fetchall()

    return render_template(
        "admin/feedback.html",
        feedback_list=feedback_rows,
        mechanic_performance=mechanic_performance,
    )


@admin_bp.route("/notifications")
@role_required("admin")
def notifications():
    """View customer notification log across the service center."""
    db = get_db()
    notif_rows = db.execute(
        """
        SELECT n.*, u.full_name AS customer_name, u.email AS customer_email
        FROM notifications n
        JOIN users u ON n.user_id = u.id
        ORDER BY n.created_at DESC, n.id DESC
        LIMIT 100
        """
    ).fetchall()
    return render_template("admin/notifications.html", notifications=notif_rows)


@admin_bp.route("/bills")
@role_required("admin")
def bills():
    """View billing history and generate bills for completed services."""
    db = get_db()
    bill_rows = db.execute(
        """
        SELECT
            bi.*,
            b.service_type,
            b.preferred_date,
            c.full_name AS customer_name,
            c.phone AS customer_phone,
            v.registration_number,
            v.brand,
            v.model,
            mu.full_name AS mechanic_name
        FROM bills bi
        JOIN bookings b ON bi.booking_id = b.id
        JOIN users c ON bi.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN mechanics m ON bi.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        ORDER BY bi.generated_at DESC, bi.id DESC
        """
    ).fetchall()

    ready_for_billing = db.execute(
        """
        SELECT
            b.*,
            c.full_name AS customer_name,
            v.registration_number,
            v.brand,
            v.model,
            mu.full_name AS mechanic_name,
            COALESCE(
                (SELECT SUM(sc.estimated_price)
                 FROM booking_services bs
                 JOIN service_catalogue sc ON bs.service_id = sc.id
                 WHERE bs.booking_id = b.id),
                0
            ) AS estimated_service_total,
            (SELECT su.repair_notes FROM service_updates su
             WHERE su.booking_id = b.id ORDER BY su.id DESC LIMIT 1) AS latest_note
        FROM bookings b
        JOIN users c ON b.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN assignments a ON b.id = a.booking_id
        LEFT JOIN mechanics m ON a.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        LEFT JOIN bills bi ON b.id = bi.booking_id
        WHERE b.status = 'Completed' AND bi.id IS NULL
        ORDER BY b.updated_at DESC, b.id DESC
        """
    ).fetchall()

    total_revenue = sum(
        (Decimal(str(row["total_amount"])) for row in bill_rows),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return render_template(
        "admin/bills.html",
        bills=bill_rows,
        ready_for_billing=ready_for_billing,
        total_revenue=float(total_revenue),
    )


@admin_bp.route("/bookings/<int:booking_id>/generate-bill", methods=["POST"])
@role_required("admin")
def generate_bill(booking_id):
    """Generate a service bill using exact Decimal calculations and notify the customer."""
    db = get_db()
    booking = db.execute(
        """
        SELECT b.*, a.mechanic_id, v.registration_number, v.brand, v.model
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN assignments a ON b.id = a.booking_id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()

    if booking is None:
        flash("Booking not found.", "danger")
        return redirect(url_for("admin.bills"))

    if booking["status"] != "Completed":
        flash("Bills can only be generated for 'Completed' service bookings.", "warning")
        return redirect(url_for("admin.bills"))

    existing_bill = db.execute(
        "SELECT id FROM bills WHERE booking_id = ?", (booking_id,)
    ).fetchone()
    if existing_bill:
        flash(f"A bill already exists for Booking #{booking_id}.", "info")
        return redirect(url_for("main.view_bill", bill_id=existing_bill["id"]))

    labour_dec, err1 = parse_non_negative_decimal(
        request.form.get("labour_charges"), "Labour charges"
    )
    service_dec, err2 = parse_non_negative_decimal(
        request.form.get("service_charges"), "Service charges"
    )
    additional_dec, err3 = parse_non_negative_decimal(
        request.form.get("additional_charges"), "Additional service charges"
    )
    tax_rate_dec, err4 = parse_non_negative_decimal(
        request.form.get("tax_rate"), "Tax percentage", max_value="100"
    )
    bill_notes = clean_text(request.form.get("bill_notes"))

    if err1 or err2 or err3 or err4:
        flash(err1 or err2 or err3 or err4, "danger")
        return redirect(url_for("admin.bills"))

    subtotal = (labour_dec + service_dec + additional_dec).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    tax_amount = ((subtotal * tax_rate_dec) / Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    total_dec = (subtotal + tax_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if total_dec <= Decimal("0.00"):
        flash("Total bill amount must be greater than zero.", "danger")
        return redirect(url_for("admin.bills"))

    cursor = db.execute(
        """
        INSERT INTO bills (
            booking_id, customer_id, mechanic_id,
            labour_charges, service_charges, additional_charges,
            tax_rate, tax_amount, total_amount, bill_notes, generated_by
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            booking_id,
            booking["customer_id"],
            booking["mechanic_id"],
            float(labour_dec),
            float(service_dec),
            float(additional_dec),
            float(tax_rate_dec),
            float(tax_amount),
            float(total_dec),
            bill_notes,
            g.current_user["id"],
        ),
    )
    bill_id = cursor.lastrowid

    db.execute(
        """
        UPDATE bookings
        SET status = 'Bill Generated', updated_at = datetime('now', 'localtime')
        WHERE id = ?
        """,
        (booking_id,),
    )
    db.execute(
        """
        INSERT INTO service_updates (booking_id, updated_by, status, repair_notes)
        VALUES (?, ?, 'Bill Generated', ?)
        """,
        (
            booking_id,
            g.current_user["id"],
            f"Final bill #{bill_id} generated for Rs. {total_dec:.2f}.",
        ),
    )
    create_notification(
        db,
        booking["customer_id"],
        booking_id,
        "Bill Generated",
        f"Invoice #INV-{bill_id:04d} (Rs. {total_dec:.2f}) for Booking #{booking_id} ({booking['registration_number']}) is ready to view and download.",
    )
    db.commit()
    flash(f"Bill #{bill_id} generated successfully for Booking #{booking_id}.", "success")
    return redirect(url_for("main.view_bill", bill_id=bill_id))
