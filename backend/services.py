"""Domain services: notifications, vehicle-service compatibility, and mechanic skill matching."""

from backend.email_service import send_notification_email


def create_notification(db, user_id, booking_id, title, message, send_mail=True):
    """Persist an in-app notification in SQLite (deduplicated) and optionally send email."""
    duplicate = db.execute(
        """
        SELECT id FROM notifications
        WHERE user_id = ?
          AND booking_id IS ?
          AND title = ?
          AND message = ?
          AND created_at >= datetime('now', 'localtime', '-2 minutes')
        LIMIT 1
        """,
        (user_id, booking_id, title, message),
    ).fetchone()
    if duplicate is not None:
        return

    db.execute(
        """
        INSERT INTO notifications (user_id, booking_id, title, message, is_read)
        VALUES (?, ?, ?, ?, 0)
        """,
        (user_id, booking_id, title, message),
    )

    if send_mail:
        user = db.execute(
            "SELECT full_name, email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if user:
            send_notification_email(user["email"], user["full_name"], title, message)


def get_compatible_services_for_category(db, category_id):
    """Return active services compatible with the specified vehicle category."""
    if not category_id:
        return []
    return db.execute(
        """
        SELECT sc.*
        FROM service_catalogue sc
        JOIN service_vehicle_compatibility svc ON sc.id = svc.service_id
        WHERE svc.category_id = ? AND sc.is_active = 1
        ORDER BY sc.name
        """,
        (category_id,),
    ).fetchall()


def validate_booking_services(db, category_id, service_ids):
    """Validate selected service IDs exist, are active, and match the vehicle category.

    Returns (valid_services_rows, error_message).
    """
    if not category_id:
        return [], "Selected vehicle does not have a valid vehicle category configured."

    clean_ids = []
    for raw in service_ids:
        try:
            sid = int(raw)
            if sid not in clean_ids:
                clean_ids.append(sid)
        except (TypeError, ValueError):
            return [], "Invalid service selection."

    if not clean_ids:
        return [], "Please select at least one compatible service."

    placeholders = ",".join("?" for _ in clean_ids)
    compatible_rows = db.execute(
        f"""
        SELECT sc.*
        FROM service_catalogue sc
        JOIN service_vehicle_compatibility svc ON sc.id = svc.service_id
        WHERE svc.category_id = ? AND sc.is_active = 1 AND sc.id IN ({placeholders})
        ORDER BY sc.name
        """,
        [category_id] + clean_ids,
    ).fetchall()

    if len(compatible_rows) != len(clean_ids):
        return (
            [],
            "One or more selected services are inactive or incompatible with this vehicle's category.",
        )

    return compatible_rows, None


def get_booking_required_skills(db, booking_id, fallback_service_type=""):
    """Return canonical set of lowercase required skill tags and display labels for a booking."""
    rows = db.execute(
        """
        SELECT DISTINCT sc.skill_tag
        FROM booking_services bs
        JOIN service_catalogue sc ON bs.service_id = sc.id
        WHERE bs.booking_id = ?
        """,
        (booking_id,),
    ).fetchall()

    if not rows and fallback_service_type:
        names = [n.strip() for n in fallback_service_type.split(",") if n.strip()]
        if names:
            placeholders = ",".join("?" for _ in names)
            rows = db.execute(
                f"SELECT DISTINCT skill_tag FROM service_catalogue WHERE name IN ({placeholders})",
                names,
            ).fetchall()

    display_skills = sorted({r["skill_tag"].strip() for r in rows if r["skill_tag"]})
    lower_skills = {s.lower() for s in display_skills}
    return lower_skills, display_skills


def _mechanic_has_date_conflict(db, mechanic_id, preferred_date, exclude_booking_id=None):
    """Return True if mechanic already has an active assignment on `preferred_date`."""
    if not preferred_date:
        return False
    query = """
        SELECT b.id
        FROM assignments a
        JOIN bookings b ON a.booking_id = b.id
        WHERE a.mechanic_id = ?
          AND b.preferred_date = ?
          AND b.status IN ('Mechanic Assigned', 'In Progress')
    """
    params = [mechanic_id, preferred_date]
    if exclude_booking_id is not None:
        query += " AND b.id != ?"
        params.append(exclude_booking_id)
    return db.execute(query + " LIMIT 1", params).fetchone() is not None


def find_matching_mechanics(
    db, category_id, service_ids=None, preferred_date=None, exclude_booking_id=None
):
    """Find and rank active, verified, available mechanics qualified for ALL requested services.

    Only returns mechanics who:
    - are active (`u.is_active = 1`) and OTP verified (`u.is_verified = 1`),
    - have `availability_status == 'Available'`,
    - handle `category_id`,
    - possess ALL required skill tags for `service_ids`, and
    - have no conflicting active assignment on `preferred_date`.
    """
    if not category_id:
        return []

    required_skills = set()
    if service_ids:
        clean_ids = []
        for raw in service_ids:
            try:
                clean_ids.append(int(raw))
            except (TypeError, ValueError):
                continue
        if clean_ids:
            placeholders = ",".join("?" for _ in clean_ids)
            skill_rows = db.execute(
                f"SELECT DISTINCT skill_tag FROM service_catalogue WHERE id IN ({placeholders})",
                clean_ids,
            ).fetchall()
            required_skills = {
                r["skill_tag"].strip().lower() for r in skill_rows if r["skill_tag"]
            }

    candidates = db.execute(
        """
        SELECT
            m.id,
            m.user_id,
            m.specialization,
            m.experience_years,
            m.availability_status,
            m.profile_photo,
            m.skills,
            u.full_name,
            u.phone,
            u.email,
            (
                SELECT COUNT(*) FROM assignments a
                JOIN bookings b ON a.booking_id = b.id
                WHERE a.mechanic_id = m.id AND b.status IN ('Completed', 'Bill Generated')
            ) AS completed_jobs,
            (
                SELECT COUNT(*) FROM assignments a
                JOIN bookings b ON a.booking_id = b.id
                WHERE a.mechanic_id = m.id AND b.status IN ('Mechanic Assigned', 'In Progress')
            ) AS active_jobs,
            COALESCE(
                (SELECT ROUND(AVG(f.overall_rating), 2) FROM feedback f WHERE f.mechanic_id = m.id),
                0
            ) AS avg_rating,
            (SELECT COUNT(*) FROM feedback f WHERE f.mechanic_id = m.id) AS rating_count,
            (
                SELECT GROUP_CONCAT(vc2.display_name, ', ')
                FROM mechanic_categories mc2
                JOIN vehicle_categories vc2 ON mc2.category_id = vc2.id
                WHERE mc2.mechanic_id = m.id
            ) AS categories_handled
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        JOIN mechanic_categories mc ON m.id = mc.mechanic_id
        WHERE mc.category_id = ?
          AND u.is_active = 1
          AND u.is_verified = 1
          AND m.availability_status = 'Available'
        """,
        (category_id,),
    ).fetchall()

    qualified = []
    for row in candidates:
        mech_skills = {
            s.strip().lower()
            for s in (row["skills"] or "").split(",")
            if s.strip()
        }
        if required_skills and not required_skills.issubset(mech_skills):
            # Reject incomplete skill matches when multiple services are requested
            continue

        if _mechanic_has_date_conflict(
            db, row["id"], preferred_date, exclude_booking_id=exclude_booking_id
        ):
            continue

        matched_skills = required_skills.intersection(mech_skills) if required_skills else set()
        item = dict(row)
        item["matched_skill_count"] = len(matched_skills)
        item["total_required_skills"] = len(required_skills)
        item["is_full_match"] = True
        qualified.append(item)

    qualified.sort(
        key=lambda x: (
            x["experience_years"],
            x["avg_rating"],
            x["completed_jobs"],
        ),
        reverse=True,
    )
    return qualified


def validate_mechanic_assignment(db, booking, mechanic_id):
    """Strictly validate mechanic eligibility for a booking on the backend.

    Returns (mechanic_row, error_message).
    """
    if not mechanic_id:
        return None, "Please select an eligible mechanic."

    mech = db.execute(
        """
        SELECT m.*, u.full_name, u.is_active, u.is_verified
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        WHERE m.id = ?
        """,
        (mechanic_id,),
    ).fetchone()

    if mech is None:
        return None, "Selected mechanic does not exist."
    if not mech["is_active"]:
        return None, f"Cannot assign {mech['full_name']}: mechanic account is deactivated."
    if not mech["is_verified"]:
        return None, f"Cannot assign {mech['full_name']}: mechanic has not completed OTP verification."
    if mech["availability_status"] == "On Leave":
        return None, f"Cannot assign {mech['full_name']}: mechanic is currently On Leave."
    if mech["availability_status"] != "Available":
        return None, f"Cannot assign {mech['full_name']}: mechanic is currently {mech['availability_status']}."

    vehicle_category_id = booking["category_id"]
    handles_category = db.execute(
        """
        SELECT 1 FROM mechanic_categories
        WHERE mechanic_id = ? AND category_id = ?
        """,
        (mech["id"], vehicle_category_id),
    ).fetchone()
    if handles_category is None:
        return None, f"Cannot assign {mech['full_name']}: mechanic does not handle this vehicle category."

    required_lower, required_display = get_booking_required_skills(
        db, booking["id"], booking["service_type"]
    )
    mech_skills = {
        s.strip().lower() for s in (mech["skills"] or "").split(",") if s.strip()
    }
    missing = [s for s in required_display if s.lower() not in mech_skills]
    if required_lower and missing:
        return (
            None,
            f"Cannot assign {mech['full_name']}: missing required skill(s): {', '.join(missing)}.",
        )

    if _mechanic_has_date_conflict(
        db, mech["id"], booking["preferred_date"], exclude_booking_id=booking["id"]
    ):
        return (
            None,
            f"Cannot assign {mech['full_name']}: already assigned to another active job on {booking['preferred_date']}.",
        )

    return mech, None
