"""Customer module routes: dashboard, profile, vehicles, dynamic booking, notifications, feedback, and bills."""

from datetime import date
from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from backend.auth import role_required
from backend.services import (
    create_notification,
    evaluate_mechanic_eligibility,
    find_matching_mechanics,
    get_compatible_services_for_category,
    validate_booking_services,
)
from backend.validators import (
    FUEL_TYPES,
    clean_text,
    normalize_registration_number,
    parse_rating_1_to_5,
    validate_future_or_today_date,
    validate_phone,
    validate_vehicle_year,
)
from database.db import get_db


customer_bp = Blueprint("customer", __name__, url_prefix="/customer")


@customer_bp.route("/dashboard")
@role_required("customer")
def dashboard():
    """Customer dashboard showing summary metrics, latest service status, and notifications."""
    db = get_db()
    uid = g.current_user["id"]

    summary = {
        "vehicles": db.execute(
            "SELECT COUNT(*) FROM vehicles WHERE user_id = ?", (uid,)
        ).fetchone()[0],
        "active_bookings": db.execute(
            """
            SELECT COUNT(*) FROM bookings
            WHERE customer_id = ?
              AND status IN ('Booking Requested', 'Booking Approved', 'Mechanic Assigned', 'In Progress')
            """,
            (uid,),
        ).fetchone()[0],
        "completed_services": db.execute(
            """
            SELECT COUNT(*) FROM bookings
            WHERE customer_id = ? AND status IN ('Completed', 'Bill Generated')
            """,
            (uid,),
        ).fetchone()[0],
        "total_billed": db.execute(
            "SELECT COALESCE(SUM(total_amount), 0) FROM bills WHERE customer_id = ?",
            (uid,),
        ).fetchone()[0],
        "unread_notifications": db.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0",
            (uid,),
        ).fetchone()[0],
    }

    recent_bookings = db.execute(
        """
        SELECT
            b.*,
            v.registration_number,
            v.brand,
            v.model,
            v.vehicle_type,
            v.subcategory,
            mu.full_name AS mechanic_name,
            mu.phone AS mechanic_phone,
            m.specialization AS mechanic_specialization,
            m.experience_years AS mechanic_experience,
            pmu.full_name AS preferred_mechanic_name,
            COALESCE((SELECT ROUND(AVG(f2.overall_rating), 2) FROM feedback f2 WHERE f2.mechanic_id = m.id), 0) AS mechanic_rating,
            bi.id AS bill_id,
            bi.total_amount AS bill_amount,
            f.id AS feedback_id
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN assignments a ON b.id = a.booking_id
        LEFT JOIN mechanics m ON a.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        LEFT JOIN mechanics pm ON b.preferred_mechanic_id = pm.id
        LEFT JOIN users pmu ON pm.user_id = pmu.id
        LEFT JOIN bills bi ON b.id = bi.booking_id
        LEFT JOIN feedback f ON b.id = f.booking_id
        WHERE b.customer_id = ?
        ORDER BY b.updated_at DESC, b.id DESC
        LIMIT 5
        """,
        (uid,),
    ).fetchall()

    latest_booking = recent_bookings[0] if recent_bookings else None

    notifications = db.execute(
        """
        SELECT * FROM notifications
        WHERE user_id = ?
        ORDER BY created_at DESC, id DESC
        LIMIT 5
        """,
        (uid,),
    ).fetchall()

    return render_template(
        "customer/dashboard.html",
        summary=summary,
        recent_bookings=recent_bookings,
        latest_booking=latest_booking,
        notifications=notifications,
    )


@customer_bp.route("/profile", methods=["GET", "POST"])
@role_required("customer")
def profile():
    """View and update customer profile details."""
    db = get_db()
    uid = g.current_user["id"]

    if request.method == "POST":
        full_name = clean_text(request.form.get("full_name"))
        phone = validate_phone(request.form.get("phone"))
        address = clean_text(request.form.get("address"))

        if len(full_name) < 2:
            flash("Full name must be at least 2 characters.", "danger")
        elif not phone:
            flash("Phone number must be exactly 10 digits (0-9 only).", "danger")
        else:
            db.execute(
                "UPDATE users SET full_name = ?, phone = ?, address = ? WHERE id = ?",
                (full_name, phone, address, uid),
            )
            db.commit()
            flash("Profile updated successfully.", "success")
            return redirect(url_for("customer.profile"))

    user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return render_template("customer/profile.html", user=user)


@customer_bp.route("/vehicles")
@role_required("customer")
def vehicles():
    """List and manage customer's registered vehicles with accurate categories."""
    db = get_db()
    uid = g.current_user["id"]
    vehicle_rows = db.execute(
        """
        SELECT
            v.*,
            vc.display_name AS category_display,
            (SELECT COUNT(*) FROM bookings b WHERE b.vehicle_id = v.id) AS booking_count
        FROM vehicles v
        LEFT JOIN vehicle_categories vc ON v.category_id = vc.id
        WHERE v.user_id = ?
        ORDER BY v.created_at DESC, v.id DESC
        """,
        (uid,),
    ).fetchall()

    categories = db.execute(
        "SELECT * FROM vehicle_categories WHERE is_active = 1 ORDER BY id"
    ).fetchall()

    return render_template(
        "customer/vehicles.html",
        vehicles=vehicle_rows,
        categories=categories,
        fuel_types=FUEL_TYPES,
    )


@customer_bp.route("/vehicles/add", methods=["POST"])
@role_required("customer")
def add_vehicle():
    """Register a new vehicle under the logged-in customer."""
    db = get_db()
    uid = g.current_user["id"]

    reg_no = normalize_registration_number(request.form.get("registration_number"))
    brand = clean_text(request.form.get("brand"))
    model = clean_text(request.form.get("model"))
    category_id = request.form.get("category_id", type=int)
    fuel_type = clean_text(request.form.get("fuel_type")) or "Petrol"
    year, year_err = validate_vehicle_year(request.form.get("year"))

    category = (
        db.execute(
            "SELECT * FROM vehicle_categories WHERE id = ? AND is_active = 1",
            (category_id,),
        ).fetchone()
        if category_id
        else None
    )

    if not reg_no:
        flash(
            "Invalid registration number. Use 5–15 alphanumeric characters (e.g., KA01AB1234).",
            "danger",
        )
        return redirect(url_for("customer.vehicles"))
    if len(brand) < 2 or len(model) < 1:
        flash("Please enter valid vehicle brand and model.", "danger")
        return redirect(url_for("customer.vehicles"))
    if category is None:
        flash("Please select a valid vehicle type and subcategory.", "danger")
        return redirect(url_for("customer.vehicles"))
    if fuel_type not in FUEL_TYPES:
        flash("Please select a valid fuel type.", "danger")
        return redirect(url_for("customer.vehicles"))
    if category["vehicle_type"] == "Electric Vehicle (EV)" and fuel_type != "Electric":
        fuel_type = "Electric"
    if year_err:
        flash(year_err, "danger")
        return redirect(url_for("customer.vehicles"))

    existing = db.execute(
        "SELECT id FROM vehicles WHERE UPPER(REPLACE(registration_number, '-', '')) = ?",
        (reg_no.replace("-", ""),),
    ).fetchone()
    if existing:
        flash(f"Vehicle with registration number {reg_no} is already registered.", "danger")
        return redirect(url_for("customer.vehicles"))

    db.execute(
        """
        INSERT INTO vehicles (user_id, registration_number, brand, model, vehicle_type, category_id, subcategory, fuel_type, year)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            uid,
            reg_no,
            brand,
            model,
            category["vehicle_type"],
            category["id"],
            category["subcategory"],
            fuel_type,
            year,
        ),
    )
    db.commit()
    flash(f"Vehicle {brand} {model} ({reg_no}) added successfully.", "success")
    return redirect(url_for("customer.vehicles"))


@customer_bp.route("/vehicles/<int:vehicle_id>/edit", methods=["POST"])
@role_required("customer")
def edit_vehicle(vehicle_id):
    """Update details of a customer-owned vehicle."""
    db = get_db()
    uid = g.current_user["id"]

    vehicle = db.execute(
        "SELECT * FROM vehicles WHERE id = ? AND user_id = ?",
        (vehicle_id, uid),
    ).fetchone()
    if vehicle is None:
        flash("Vehicle not found or you do not have permission to edit it.", "danger")
        return redirect(url_for("customer.vehicles"))

    reg_no = normalize_registration_number(request.form.get("registration_number"))
    brand = clean_text(request.form.get("brand"))
    model = clean_text(request.form.get("model"))
    category_id = request.form.get("category_id", type=int)
    fuel_type = clean_text(request.form.get("fuel_type")) or "Petrol"
    year, year_err = validate_vehicle_year(request.form.get("year"))

    category = (
        db.execute(
            "SELECT * FROM vehicle_categories WHERE id = ? AND is_active = 1",
            (category_id,),
        ).fetchone()
        if category_id
        else None
    )

    if not reg_no:
        flash("Invalid registration number format.", "danger")
        return redirect(url_for("customer.vehicles"))
    if len(brand) < 2 or len(model) < 1 or category is None or fuel_type not in FUEL_TYPES:
        flash("Please enter valid brand, model, vehicle category, and fuel type.", "danger")
        return redirect(url_for("customer.vehicles"))
    if category["vehicle_type"] == "Electric Vehicle (EV)":
        fuel_type = "Electric"
    if year_err:
        flash(year_err, "danger")
        return redirect(url_for("customer.vehicles"))

    conflict = db.execute(
        "SELECT id FROM vehicles WHERE UPPER(REPLACE(registration_number, '-', '')) = ? AND id != ?",
        (reg_no.replace("-", ""), vehicle_id),
    ).fetchone()
    if conflict:
        flash(f"Registration number {reg_no} belongs to another vehicle.", "danger")
        return redirect(url_for("customer.vehicles"))

    db.execute(
        """
        UPDATE vehicles
        SET registration_number = ?, brand = ?, model = ?, vehicle_type = ?, category_id = ?, subcategory = ?, fuel_type = ?, year = ?
        WHERE id = ? AND user_id = ?
        """,
        (
            reg_no,
            brand,
            model,
            category["vehicle_type"],
            category["id"],
            category["subcategory"],
            fuel_type,
            year,
            vehicle_id,
            uid,
        ),
    )
    db.commit()
    flash(f"Vehicle {reg_no} updated successfully.", "success")
    return redirect(url_for("customer.vehicles"))


@customer_bp.route("/vehicles/<int:vehicle_id>/delete", methods=["POST"])
@role_required("customer")
def delete_vehicle(vehicle_id):
    """Delete a customer vehicle if it has no associated service bookings."""
    db = get_db()
    uid = g.current_user["id"]

    vehicle = db.execute(
        "SELECT * FROM vehicles WHERE id = ? AND user_id = ?",
        (vehicle_id, uid),
    ).fetchone()
    if vehicle is None:
        flash("Vehicle not found.", "danger")
        return redirect(url_for("customer.vehicles"))

    booking_cnt = db.execute(
        "SELECT COUNT(*) FROM bookings WHERE vehicle_id = ?",
        (vehicle_id,),
    ).fetchone()[0]
    if booking_cnt > 0:
        flash(
            "Cannot delete this vehicle because it has existing service booking records.",
            "warning",
        )
        return redirect(url_for("customer.vehicles"))

    db.execute("DELETE FROM vehicles WHERE id = ? AND user_id = ?", (vehicle_id, uid))
    db.commit()
    flash(f"Vehicle {vehicle['registration_number']} removed.", "info")
    return redirect(url_for("customer.vehicles"))


@customer_bp.route("/api/vehicle-services/<int:vehicle_id>")
@role_required("customer")
def api_vehicle_services(vehicle_id):
    """Return compatible services and skill-matched mechanics for the selected vehicle."""
    db = get_db()
    uid = g.current_user["id"]

    vehicle = db.execute(
        """
        SELECT v.*, vc.display_name AS category_display
        FROM vehicles v
        LEFT JOIN vehicle_categories vc ON v.category_id = vc.id
        WHERE v.id = ? AND v.user_id = ?
        """,
        (vehicle_id, uid),
    ).fetchone()
    if vehicle is None:
        return jsonify({"error": "Vehicle not found."}), 404

    services = get_compatible_services_for_category(db, vehicle["category_id"])

    raw_service_ids = request.args.get("service_ids", "")
    preferred_date = clean_text(request.args.get("preferred_date"))
    selected_ids = [s.strip() for s in raw_service_ids.split(",") if s.strip()]
    matched_mechanics = find_matching_mechanics(
        db, vehicle["category_id"], selected_ids, preferred_date=preferred_date or None
    )

    return jsonify(
        {
            "vehicle": {
                "id": vehicle["id"],
                "registration_number": vehicle["registration_number"],
                "brand": vehicle["brand"],
                "model": vehicle["model"],
                "vehicle_type": vehicle["vehicle_type"],
                "subcategory": vehicle["subcategory"],
                "fuel_type": vehicle["fuel_type"],
                "category_id": vehicle["category_id"],
                "category_display": vehicle["category_display"] or vehicle["vehicle_type"],
            },
            "services": [dict(s) for s in services],
            "mechanics": matched_mechanics,
        }
    )


@customer_bp.route("/book-service", methods=["GET", "POST"])
@role_required("customer")
def book_service():
    """Book a vehicle service appointment with backend vehicle-service compatibility validation."""
    db = get_db()
    uid = g.current_user["id"]

    my_vehicles = db.execute(
        """
        SELECT v.*, vc.display_name AS category_display
        FROM vehicles v
        LEFT JOIN vehicle_categories vc ON v.category_id = vc.id
        WHERE v.user_id = ?
        ORDER BY v.brand, v.model
        """,
        (uid,),
    ).fetchall()

    selected_vehicle_id = request.args.get("vehicle_id", type=int) or (
        my_vehicles[0]["id"] if my_vehicles else None
    )

    if request.method == "POST":
        vehicle_id_raw = request.form.get("vehicle_id", "")
        service_ids = request.form.getlist("service_ids")
        preferred_mechanic_id = request.form.get("preferred_mechanic_id", type=int)
        preferred_date_raw = request.form.get("preferred_date")
        issue_description = clean_text(request.form.get("issue_description"))

        try:
            vehicle_id = int(vehicle_id_raw)
        except ValueError:
            vehicle_id = None

        vehicle = (
            db.execute(
                """
                SELECT v.*, vc.display_name AS category_display
                FROM vehicles v
                LEFT JOIN vehicle_categories vc ON v.category_id = vc.id
                WHERE v.id = ? AND v.user_id = ?
                """,
                (vehicle_id, uid),
            ).fetchone()
            if vehicle_id
            else None
        )

        selected_vehicle_id = vehicle_id or selected_vehicle_id
        valid_date, date_err = validate_future_or_today_date(preferred_date_raw)

        if vehicle is None:
            flash("Please select one of your registered vehicles.", "danger")
        elif date_err:
            flash(date_err, "danger")
        else:
            valid_services, svc_err = validate_booking_services(
                db, vehicle["category_id"], service_ids
            )
            if svc_err:
                flash(svc_err, "danger")
            else:
                pref_note = ""
                if preferred_mechanic_id:
                    pref_mech = db.execute(
                        """
                        SELECT m.*, u.full_name, u.is_active, u.is_verified,
                               (
                                   SELECT COUNT(*) FROM assignments a
                                   JOIN bookings b ON a.booking_id = b.id
                                   WHERE a.mechanic_id = m.id AND b.status IN ('Mechanic Assigned', 'In Progress')
                               ) AS active_jobs
                        FROM mechanics m
                        JOIN users u ON m.user_id = u.id
                        WHERE m.id = ?
                        """,
                        (preferred_mechanic_id,),
                    ).fetchone()
                    if pref_mech is None:
                        preferred_mechanic_id = None
                    else:
                        req_disp = sorted({s["skill_tag"].strip() for s in valid_services if s["skill_tag"]})
                        ev = evaluate_mechanic_eligibility(
                            db,
                            pref_mech,
                            category_id=vehicle["category_id"],
                            required_display=req_disp,
                            preferred_date=valid_date,
                            category_display=vehicle["category_display"] or vehicle["vehicle_type"],
                        )
                        if not ev["is_eligible"]:
                            pref_note = (
                                f" Note: Preferred mechanic {pref_mech['full_name']} has been saved, "
                                f"but currently has an eligibility issue ({ev['reason_summary']}); "
                                "Admin will review assignment."
                            )

                service_names_summary = ", ".join(s["name"] for s in valid_services)
                cursor = db.execute(
                    """
                    INSERT INTO bookings (customer_id, vehicle_id, service_type, preferred_date, issue_description, preferred_mechanic_id, status)
                    VALUES (?, ?, ?, ?, ?, ?, 'Booking Requested')
                    """,
                    (
                        uid,
                        vehicle_id,
                        service_names_summary,
                        valid_date,
                        issue_description,
                        preferred_mechanic_id,
                    ),
                )
                booking_id = cursor.lastrowid
                for svc in valid_services:
                    db.execute(
                        "INSERT INTO booking_services (booking_id, service_id) VALUES (?, ?)",
                        (booking_id, svc["id"]),
                    )
                db.execute(
                    """
                    INSERT INTO service_updates (booking_id, updated_by, status, repair_notes)
                    VALUES (?, ?, 'Booking Requested', ?)
                    """,
                    (
                        booking_id,
                        uid,
                        f"Booking submitted for {service_names_summary} on {valid_date}.",
                    ),
                )
                create_notification(
                    db,
                    uid,
                    booking_id,
                    "Booking Request Submitted",
                    f"Your service request #{booking_id} for {vehicle['brand']} {vehicle['model']} ({vehicle['registration_number']}) on {valid_date} has been submitted.",
                )
                db.commit()
                flash(
                    f"Service appointment #{booking_id} requested successfully! Track progress below.{pref_note}",
                    "success" if not pref_note else "info",
                )
                return redirect(url_for("customer.bookings"))

    initial_vehicle = next(
        (v for v in my_vehicles if v["id"] == selected_vehicle_id), None
    )
    initial_services = (
        get_compatible_services_for_category(db, initial_vehicle["category_id"])
        if initial_vehicle
        else []
    )
    initial_mechanics = (
        find_matching_mechanics(
            db, initial_vehicle["category_id"], preferred_date=date.today().isoformat()
        )
        if initial_vehicle
        else []
    )

    return render_template(
        "customer/book_service.html",
        vehicles=my_vehicles,
        min_date=date.today().isoformat(),
        preselected_vehicle_id=selected_vehicle_id,
        initial_services=initial_services,
        initial_mechanics=initial_mechanics,
    )


@customer_bp.route("/bookings")
@role_required("customer")
def bookings():
    """View booking history, real-time workflow status, mechanic details, bills, and feedback."""
    db = get_db()
    uid = g.current_user["id"]

    booking_rows = db.execute(
        """
        SELECT
            b.*,
            v.registration_number,
            v.brand,
            v.model,
            v.vehicle_type,
            v.subcategory,
            v.fuel_type,
            mu.full_name AS mechanic_name,
            mu.phone AS mechanic_phone,
            m.specialization AS mechanic_specialization,
            m.experience_years AS mechanic_experience,
            pmu.full_name AS preferred_mechanic_name,
            pm.specialization AS preferred_mechanic_specialization,
            pm.availability_status AS preferred_mechanic_availability,
            COALESCE((SELECT ROUND(AVG(f2.overall_rating), 2) FROM feedback f2 WHERE f2.mechanic_id = m.id), 0) AS mechanic_rating,
            a.assigned_at,
            bi.id AS bill_id,
            bi.labour_charges,
            bi.additional_charges,
            bi.total_amount,
            bi.generated_at AS bill_generated_at,
            f.id AS feedback_id,
            f.overall_rating,
            f.service_quality,
            f.mechanic_behaviour,
            f.work_satisfaction,
            f.comments AS feedback_comments,
            f.created_at AS feedback_created_at
        FROM bookings b
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN assignments a ON b.id = a.booking_id
        LEFT JOIN mechanics m ON a.mechanic_id = m.id
        LEFT JOIN users mu ON m.user_id = mu.id
        LEFT JOIN mechanics pm ON b.preferred_mechanic_id = pm.id
        LEFT JOIN users pmu ON pm.user_id = pmu.id
        LEFT JOIN bills bi ON b.id = bi.booking_id
        LEFT JOIN feedback f ON b.id = f.booking_id
        WHERE b.customer_id = ?
        ORDER BY b.created_at DESC, b.id DESC
        """,
        (uid,),
    ).fetchall()

    updates_by_booking = {}
    if booking_rows:
        ids = [row["id"] for row in booking_rows]
        placeholders = ",".join("?" for _ in ids)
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

    return render_template(
        "customer/bookings.html",
        bookings=booking_rows,
        updates_by_booking=updates_by_booking,
    )


@customer_bp.route("/bookings/<int:booking_id>/feedback", methods=["POST"])
@role_required("customer")
def submit_feedback(booking_id):
    """Submit feedback and ratings for a customer's own completed booking."""
    db = get_db()
    uid = g.current_user["id"]

    booking = db.execute(
        """
        SELECT b.*, a.mechanic_id
        FROM bookings b
        LEFT JOIN assignments a ON b.id = a.booking_id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()

    if booking is None:
        abort(404)
    if booking["customer_id"] != uid:
        abort(403)

    if booking["status"] not in ("Completed", "Bill Generated"):
        flash("Feedback can only be submitted after the service is Completed.", "warning")
        return redirect(url_for("customer.bookings"))

    existing_fb = db.execute(
        "SELECT id FROM feedback WHERE booking_id = ?", (booking_id,)
    ).fetchone()
    if existing_fb:
        flash("You have already submitted feedback for this booking.", "warning")
        return redirect(url_for("customer.bookings"))

    overall, err1 = parse_rating_1_to_5(request.form.get("overall_rating"), "Overall rating")
    quality, err2 = parse_rating_1_to_5(request.form.get("service_quality"), "Service quality")
    behaviour, err3 = parse_rating_1_to_5(request.form.get("mechanic_behaviour"), "Mechanic behaviour")
    satisfaction, err4 = parse_rating_1_to_5(request.form.get("work_satisfaction"), "Work completion satisfaction")
    comments = clean_text(request.form.get("comments"))

    if err1 or err2 or err3 or err4:
        flash(err1 or err2 or err3 or err4, "danger")
        return redirect(url_for("customer.bookings"))

    db.execute(
        """
        INSERT INTO feedback (
            booking_id, customer_id, mechanic_id,
            overall_rating, service_quality, mechanic_behaviour, work_satisfaction, comments
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            booking_id,
            uid,
            booking["mechanic_id"],
            overall,
            quality,
            behaviour,
            satisfaction,
            comments,
        ),
    )
    db.commit()
    flash(f"Thank you! Your feedback for Booking #{booking_id} has been recorded.", "success")
    return redirect(url_for("customer.bookings"))


@customer_bp.route("/notifications")
@role_required("customer")
def notifications():
    """Display all customer notifications and automatically mark unread ones as read."""
    db = get_db()
    uid = g.current_user["id"]
    rows = db.execute(
        """
        SELECT n.*, b.status AS booking_status
        FROM notifications n
        LEFT JOIN bookings b ON n.booking_id = b.id
        WHERE n.user_id = ?
        ORDER BY n.created_at DESC, n.id DESC
        """,
        (uid,),
    ).fetchall()

    newly_read_ids = {r["id"] for r in rows if not r["is_read"]}
    if newly_read_ids:
        max_id = max(r["id"] for r in rows)
        cur = db.execute(
            "UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0 AND id <= ?",
            (uid, max_id),
        )
        if cur.rowcount > 0:
            db.commit()

    return render_template(
        "customer/notifications.html",
        notifications=rows,
        newly_read_ids=newly_read_ids,
    )


@customer_bp.route("/api/notifications/mark-read", methods=["POST"])
@role_required("customer")
def api_mark_notifications_read():
    """Automatically mark unread notifications as read when the customer opens the notification panel."""
    db = get_db()
    uid = g.current_user["id"]

    payload = request.get_json(silent=True) or {}
    raw_max_id = payload.get("max_id")
    max_id = None
    if raw_max_id is not None and str(raw_max_id).strip() != "":
        try:
            parsed = int(raw_max_id)
            if parsed > 0:
                max_id = parsed
        except (TypeError, ValueError):
            max_id = None

    if max_id is not None:
        cur = db.execute(
            "UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0 AND id <= ?",
            (uid, max_id),
        )
    else:
        cur = db.execute(
            "UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0",
            (uid,),
        )

    marked_count = cur.rowcount or 0
    if marked_count > 0:
        db.commit()

    remaining_unread = db.execute(
        "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0",
        (uid,),
    ).fetchone()[0]

    return jsonify(
        {
            "status": "ok",
            "marked_count": marked_count,
            "unread_count": remaining_unread,
        }
    )


@customer_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@role_required("customer")
def mark_notification_read(notif_id):
    """Mark a specific notification owned by the customer as read."""
    db = get_db()
    uid = g.current_user["id"]
    notif = db.execute(
        "SELECT id, user_id FROM notifications WHERE id = ?", (notif_id,)
    ).fetchone()
    if notif is None:
        abort(404)
    if notif["user_id"] != uid:
        abort(403)

    db.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notif_id,))
    db.commit()
    return redirect(request.referrer or url_for("customer.notifications"))


@customer_bp.route("/notifications/read-all", methods=["POST"])
@role_required("customer")
def mark_all_notifications_read():
    """Mark all unread notifications for the logged-in customer as read."""
    db = get_db()
    uid = g.current_user["id"]
    db.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (uid,))
    db.commit()
    flash("All notifications marked as read.", "info")
    return redirect(url_for("customer.notifications"))
