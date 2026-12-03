"""Domain services: notifications, vehicle-service compatibility, and mechanic skill matching."""

from backend.email_service import send_notification_email


def create_notification(db, user_id, booking_id, title, message, send_mail=True):
    """Persist an in-app notification in SQLite and optionally send an email alert."""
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


def find_matching_mechanics(db, category_id, service_ids=None):
    """Find and rank active, verified mechanics qualified for the vehicle category and services.

    Only returns mechanics who handle `category_id` AND possess at least one matching skill
    for the requested services (when services are selected). Returns an empty list if none qualify.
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
            required_skills = {r["skill_tag"].strip().lower() for r in skill_rows if r["skill_tag"]}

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
          AND m.availability_status != 'On Leave'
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
        matched_skills = required_skills.intersection(mech_skills) if required_skills else set()
        if required_skills and not matched_skills:
            # Do not recommend an unsuitable mechanic who lacks the required skills
            continue

        item = dict(row)
        item["matched_skill_count"] = len(matched_skills)
        item["total_required_skills"] = len(required_skills)
        item["is_full_match"] = bool(required_skills and len(matched_skills) == len(required_skills))
        qualified.append(item)

    qualified.sort(
        key=lambda x: (
            1 if x["availability_status"] == "Available" else 0,
            x["matched_skill_count"],
            x["experience_years"],
            x["avg_rating"],
            x["completed_jobs"],
        ),
        reverse=True,
    )
    return qualified
