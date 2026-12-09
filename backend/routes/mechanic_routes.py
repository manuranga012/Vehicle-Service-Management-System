"""Mechanic module routes: dashboard, assigned jobs, status updates, repair notes, and completed history."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from backend.auth import role_required
from backend.services import create_notification
from backend.validators import clean_text
from database.db import get_db


mechanic_bp = Blueprint("mechanic", __name__, url_prefix="/mechanic")


@mechanic_bp.route("/dashboard")
@role_required("mechanic")
def dashboard():
    """Mechanic dashboard showing assigned jobs, skills, and customer ratings."""
    db = get_db()
    mech = g.current_mechanic
    if mech is None:
        flash("Mechanic profile is incomplete. Please contact the administrator.", "danger")
        return redirect(url_for("main.logout"))

    mech_id = mech["id"]
    rating_stats = db.execute(
        """
        SELECT COALESCE(ROUND(AVG(overall_rating), 2), 0) AS avg_rating,
               COUNT(*) AS rating_count
        FROM feedback
        WHERE mechanic_id = ?
        """,
        (mech_id,),
    ).fetchone()

    categories_handled = db.execute(
        """
        SELECT vc.display_name
        FROM mechanic_categories mc
        JOIN vehicle_categories vc ON mc.category_id = vc.id
        WHERE mc.mechanic_id = ?
        ORDER BY vc.id
        """,
        (mech_id,),
    ).fetchall()

    summary = {
        "assigned": db.execute(
            """
            SELECT COUNT(*) FROM assignments a
            JOIN bookings b ON a.booking_id = b.id
            WHERE a.mechanic_id = ? AND b.status = 'Mechanic Assigned'
            """,
            (mech_id,),
        ).fetchone()[0],
        "in_progress": db.execute(
            """
            SELECT COUNT(*) FROM assignments a
            JOIN bookings b ON a.booking_id = b.id
            WHERE a.mechanic_id = ? AND b.status = 'In Progress'
            """,
            (mech_id,),
        ).fetchone()[0],
        "completed": db.execute(
            """
            SELECT COUNT(*) FROM assignments a
            JOIN bookings b ON a.booking_id = b.id
            WHERE a.mechanic_id = ? AND b.status IN ('Completed', 'Bill Generated')
            """,
            (mech_id,),
        ).fetchone()[0],
        "avg_rating": rating_stats["avg_rating"],
        "rating_count": rating_stats["rating_count"],
    }

    active_jobs = db.execute(
        """
        SELECT
            b.*,
            a.assigned_at,
            a.notes AS assignment_notes,
            c.full_name AS customer_name,
            c.phone AS customer_phone,
            v.registration_number,
            v.brand,
            v.model,
            v.vehicle_type,
            v.subcategory,
            v.year AS vehicle_year
        FROM assignments a
        JOIN bookings b ON a.booking_id = b.id
        JOIN users c ON b.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE a.mechanic_id = ?
          AND b.status IN ('Mechanic Assigned', 'In Progress')
        ORDER BY b.preferred_date ASC, b.id DESC
        """,
        (mech_id,),
    ).fetchall()

    recent_feedback = db.execute(
        """
        SELECT f.*, u.full_name AS customer_name, v.registration_number
        FROM feedback f
        JOIN users u ON f.customer_id = u.id
        JOIN bookings b ON f.booking_id = b.id
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE f.mechanic_id = ?
        ORDER BY f.created_at DESC
        LIMIT 5
        """,
        (mech_id,),
    ).fetchall()

    return render_template(
        "mechanic/dashboard.html",
        mechanic=mech,
        summary=summary,
        active_jobs=active_jobs,
        categories_handled=[r["display_name"] for r in categories_handled],
        recent_feedback=recent_feedback,
    )


@mechanic_bp.route("/jobs")
@role_required("mechanic")
def jobs():
    """View active assigned jobs with full customer, vehicle, and repair-note controls."""
    db = get_db()
    mech = g.current_mechanic
    if mech is None:
        flash("Mechanic profile is missing.", "danger")
        return redirect(url_for("main.logout"))

    assigned_jobs = db.execute(
        """
        SELECT
            b.*,
            a.assigned_at,
            a.notes AS assignment_notes,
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
            v.year AS vehicle_year
        FROM assignments a
        JOIN bookings b ON a.booking_id = b.id
        JOIN users c ON b.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE a.mechanic_id = ?
          AND b.status IN ('Mechanic Assigned', 'In Progress')
        ORDER BY CASE WHEN b.status = 'In Progress' THEN 0 ELSE 1 END, b.preferred_date ASC
        """,
        (mech["id"],),
    ).fetchall()

    updates_by_booking = {}
    if assigned_jobs:
        ids = [row["id"] for row in assigned_jobs]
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
        "mechanic/jobs.html",
        mechanic=mech,
        jobs=assigned_jobs,
        updates_by_booking=updates_by_booking,
    )


@mechanic_bp.route("/jobs/<int:booking_id>/update", methods=["POST"])
@role_required("mechanic")
def update_job(booking_id):
    """Update status ('In Progress' or 'Completed') and notify customer."""
    db = get_db()
    mech = g.current_mechanic
    if mech is None:
        flash("Mechanic profile not found.", "danger")
        return redirect(url_for("main.logout"))

    job = db.execute(
        """
        SELECT b.*, a.mechanic_id, v.registration_number, v.brand, v.model
        FROM bookings b
        JOIN assignments a ON b.id = a.booking_id
        JOIN vehicles v ON b.vehicle_id = v.id
        WHERE b.id = ? AND a.mechanic_id = ?
        """,
        (booking_id, mech["id"]),
    ).fetchone()

    if job is None:
        abort(403)

    if job["status"] not in ("Mechanic Assigned", "In Progress"):
        flash("This job is already completed and cannot be modified.", "warning")
        return redirect(url_for("mechanic.jobs"))

    new_status = clean_text(request.form.get("status"))
    repair_notes = clean_text(request.form.get("repair_notes"))

    if new_status not in ("In Progress", "Completed"):
        flash("Invalid status transition selected.", "danger")
        return redirect(url_for("mechanic.jobs"))

    if not repair_notes:
        repair_notes = (
            "Service marked as In Progress by mechanic."
            if new_status == "In Progress"
            else "All requested service checks and repairs completed."
        )

    previous_status = job["status"]

    db.execute(
        """
        UPDATE bookings
        SET status = ?, updated_at = datetime('now', 'localtime')
        WHERE id = ?
        """,
        (new_status, booking_id),
    )
    db.execute(
        """
        INSERT INTO service_updates (booking_id, updated_by, status, repair_notes)
        VALUES (?, ?, ?, ?)
        """,
        (booking_id, g.current_user["id"], new_status, repair_notes),
    )

    vehicle_label = f"{job['brand']} {job['model']} ({job['registration_number']})"
    if new_status == "In Progress":
        notif_title = "Service Work Started" if previous_status != "In Progress" else "Repair Progress Updated"
        notif_msg = (
            f"Mechanic {g.current_user['full_name']} updated Booking #{booking_id} ({vehicle_label}): {repair_notes}"
        )
    else:
        notif_title = "Service Completed"
        notif_msg = (
            f"Service for Booking #{booking_id} ({vehicle_label}) is completed! "
            "You can now submit your feedback and rating from your dashboard."
        )

    create_notification(db, job["customer_id"], booking_id, notif_title, notif_msg)

    if new_status == "Completed":
        remaining_active = db.execute(
            """
            SELECT COUNT(*) FROM assignments a
            JOIN bookings b ON a.booking_id = b.id
            WHERE a.mechanic_id = ? AND b.status IN ('Mechanic Assigned', 'In Progress')
            """,
            (mech["id"],),
        ).fetchone()[0]
        if remaining_active == 0 and (mech["availability_status"] or "").strip().lower() == "busy":
            db.execute(
                "UPDATE mechanics SET availability_status = 'Available' WHERE id = ?",
                (mech["id"],),
            )

    db.commit()

    if new_status == "Completed":
        flash(f"Booking #{booking_id} marked as Completed!", "success")
    else:
        flash(f"Booking #{booking_id} updated to In Progress with repair notes.", "success")

    return redirect(url_for("mechanic.jobs"))


@mechanic_bp.route("/completed")
@role_required("mechanic")
def completed():
    """View previously completed jobs handled by the logged-in mechanic."""
    db = get_db()
    mech = g.current_mechanic
    if mech is None:
        flash("Mechanic profile is missing.", "danger")
        return redirect(url_for("main.logout"))

    completed_jobs = db.execute(
        """
        SELECT
            b.*,
            a.assigned_at,
            c.full_name AS customer_name,
            c.phone AS customer_phone,
            v.registration_number,
            v.brand,
            v.model,
            v.vehicle_type,
            v.subcategory,
            bi.total_amount AS bill_amount,
            f.overall_rating,
            f.comments AS feedback_comments,
            (SELECT su.repair_notes FROM service_updates su
             WHERE su.booking_id = b.id AND su.status = 'Completed'
             ORDER BY su.id DESC LIMIT 1) AS completion_notes
        FROM assignments a
        JOIN bookings b ON a.booking_id = b.id
        JOIN users c ON b.customer_id = c.id
        JOIN vehicles v ON b.vehicle_id = v.id
        LEFT JOIN bills bi ON b.id = bi.booking_id
        LEFT JOIN feedback f ON b.id = f.booking_id
        WHERE a.mechanic_id = ?
          AND b.status IN ('Completed', 'Bill Generated')
        ORDER BY b.updated_at DESC, b.id DESC
        """,
        (mech["id"],),
    ).fetchall()

    return render_template(
        "mechanic/completed.html",
        mechanic=mech,
        jobs=completed_jobs,
    )
