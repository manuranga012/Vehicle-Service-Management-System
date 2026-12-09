"""Domain services: notifications, vehicle-service compatibility, and mechanic skill matching."""

import re

from backend.email_service import send_notification_email


def normalize_token(text):
    """Normalize whitespace, dashes, and case without conflating distinct categories or skills."""
    cleaned = (text or "").replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def parse_skill_set(skills_str):
    """Parse comma-separated mechanic skills into a set of normalized tokens."""
    return {
        normalize_token(part)
        for part in (skills_str or "").split(",")
        if normalize_token(part)
    }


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
    """Return canonical set of normalized required skill tags and display labels for a booking."""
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
        names = [n.strip().lower() for n in fallback_service_type.split(",") if n.strip()]
        if names:
            placeholders = ",".join("?" for _ in names)
            rows = db.execute(
                f"SELECT DISTINCT skill_tag FROM service_catalogue WHERE LOWER(TRIM(name)) IN ({placeholders})",
                names,
            ).fetchall()

    by_norm = {}
    for r in rows:
        raw = (r["skill_tag"] or "").strip()
        if not raw:
            continue
        norm = normalize_token(raw)
        if norm and norm not in by_norm:
            by_norm[norm] = re.sub(r"\s+", " ", raw)

    display_skills = sorted(by_norm.values())
    lower_skills = set(by_norm.keys())
    return lower_skills, display_skills


def _find_conflicting_bookings(db, mechanic_id, preferred_date, exclude_booking_id=None):
    """Return IDs of active bookings assigned to `mechanic_id` on `preferred_date`."""
    clean_date = (preferred_date or "").strip()
    if not clean_date:
        return []
    query = """
        SELECT b.id
        FROM assignments a
        JOIN bookings b ON a.booking_id = b.id
        WHERE a.mechanic_id = ?
          AND TRIM(b.preferred_date) = ?
          AND b.status IN ('Mechanic Assigned', 'In Progress')
    """
    params = [mechanic_id, clean_date]
    if exclude_booking_id is not None:
        query += " AND b.id != ?"
        params.append(exclude_booking_id)
    rows = db.execute(query + " ORDER BY b.id", params).fetchall()
    return [r["id"] for r in rows]


def _mechanic_has_date_conflict(db, mechanic_id, preferred_date, exclude_booking_id=None):
    """Return True if mechanic already has an active assignment on `preferred_date`."""
    return bool(
        _find_conflicting_bookings(
            db, mechanic_id, preferred_date, exclude_booking_id=exclude_booking_id
        )
    )


def evaluate_mechanic_eligibility(
    db,
    mech,
    category_id,
    required_display=None,
    required_lower=None,
    preferred_date=None,
    exclude_booking_id=None,
    category_display=None,
    handled_category_ids=None,
    handled_categories_text=None,
):
    """Evaluate a mechanic against all 6 eligibility rules and return detailed reasons."""
    reasons = []
    missing_skills = []
    conflict_ids = []

    if not mech["is_active"]:
        reasons.append("Mechanic account is deactivated")

    if not mech["is_verified"]:
        reasons.append("Has not completed OTP verification")

    raw_avail = (mech["availability_status"] or "").strip()
    norm_avail = normalize_token(raw_avail)
    active_jobs = mech["active_jobs"] if "active_jobs" in mech.keys() else None
    if norm_avail == "on leave":
        reasons.append("Currently On Leave")
    elif norm_avail != "available":
        if active_jobs == 0:
            reasons.append(
                f"Currently {raw_avail or 'Unavailable'} (0 active jobs — update status to Available in Manage Mechanics)"
            )
        elif active_jobs:
            reasons.append(f"Currently {raw_avail or 'Unavailable'} ({active_jobs} active job(s))")
        else:
            reasons.append(f"Currently {raw_avail or 'Unavailable'}")

    if handled_category_ids is None:
        cat_rows = db.execute(
            """
            SELECT mc.category_id, vc.display_name
            FROM mechanic_categories mc
            JOIN vehicle_categories vc ON mc.category_id = vc.id
            WHERE mc.mechanic_id = ?
            ORDER BY vc.id
            """,
            (mech["id"],),
        ).fetchall()
        handled_ids = {r["category_id"] for r in cat_rows}
        handled_text = ", ".join(r["display_name"] for r in cat_rows)
    else:
        handled_ids = set(handled_category_ids)
        handled_text = handled_categories_text or ""

    if not category_id or int(category_id) not in handled_ids:
        target_label = category_display or "this vehicle category"
        reasons.append(
            f"Does not handle {target_label} (handles: {handled_text or 'None'})"
        )

    req_disp = list(required_display or [])
    req_low = set(required_lower or {normalize_token(s) for s in req_disp if normalize_token(s)})
    mech_skills = parse_skill_set(mech["skills"])
    if req_low:
        for disp in req_disp:
            if normalize_token(disp) not in mech_skills:
                missing_skills.append(disp)
        if not req_disp:
            for norm in sorted(req_low):
                if norm not in mech_skills:
                    missing_skills.append(norm)
        if missing_skills:
            reasons.append(f"Missing required skill(s): {', '.join(missing_skills)}")

    conflict_ids = _find_conflicting_bookings(
        db, mech["id"], preferred_date, exclude_booking_id=exclude_booking_id
    )
    if conflict_ids:
        c_str = ", ".join(f"#{cid}" for cid in conflict_ids)
        reasons.append(f"Scheduling conflict on {(preferred_date or '').strip()} (assigned to {c_str})")

    return {
        "is_eligible": len(reasons) == 0,
        "reasons": reasons,
        "reason_summary": "; ".join(reasons),
        "missing_skills": missing_skills,
        "conflict_booking_ids": conflict_ids,
    }


def _fetch_mechanics_overview(db):
    """Fetch all mechanics with profile, ratings, job counts, and handled category metadata."""
    rows = db.execute(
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
            u.is_active,
            u.is_verified,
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
            ) AS categories_handled,
            (
                SELECT GROUP_CONCAT(mc3.category_id, ',')
                FROM mechanic_categories mc3
                WHERE mc3.mechanic_id = m.id
            ) AS category_ids_csv
        FROM mechanics m
        JOIN users u ON m.user_id = u.id
        ORDER BY m.experience_years DESC, avg_rating DESC, completed_jobs DESC, u.full_name ASC
        """
    ).fetchall()
    return rows


def evaluate_booking_mechanics(db, booking):
    """Evaluate all mechanics for a booking, highlighting eligible options and exact exclusion reasons."""
    category_id = booking["category_id"]
    cat_row = (
        db.execute(
            "SELECT display_name FROM vehicle_categories WHERE id = ?", (category_id,)
        ).fetchone()
        if category_id
        else None
    )
    category_display = cat_row["display_name"] if cat_row else (booking["vehicle_type"] or "Unknown")

    req_lower, req_display = get_booking_required_skills(
        db, booking["id"], booking["service_type"]
    )
    preferred_mech_id = booking["preferred_mechanic_id"]

    eligible = []
    ineligible = []
    preferred_eval = None

    for row in _fetch_mechanics_overview(db):
        handled_ids = {
            int(cid)
            for cid in (row["category_ids_csv"] or "").split(",")
            if cid.strip().isdigit()
        }
        ev = evaluate_mechanic_eligibility(
            db,
            row,
            category_id=category_id,
            required_display=req_display,
            required_lower=req_lower,
            preferred_date=booking["preferred_date"],
            exclude_booking_id=booking["id"],
            category_display=category_display,
            handled_category_ids=handled_ids,
            handled_categories_text=row["categories_handled"],
        )
        item = dict(row)
        item.update(ev)
        item["is_preferred"] = preferred_mech_id is not None and row["id"] == preferred_mech_id

        if item["is_preferred"]:
            preferred_eval = item

        if ev["is_eligible"]:
            eligible.append(item)
        else:
            ineligible.append(item)

    eligible.sort(
        key=lambda x: (
            1 if x["is_preferred"] else 0,
            x["experience_years"],
            x["avg_rating"],
            x["completed_jobs"],
        ),
        reverse=True,
    )
    ineligible.sort(key=lambda x: (1 if x["is_preferred"] else 0, x["experience_years"]), reverse=True)

    return {
        "eligible": eligible,
        "ineligible": ineligible,
        "preferred": preferred_eval,
        "required_skills": req_display,
        "category_display": category_display,
    }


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
                normalize_token(r["skill_tag"]) for r in skill_rows if normalize_token(r["skill_tag"])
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
          AND LOWER(TRIM(m.availability_status)) = 'available'
        """,
        (category_id,),
    ).fetchall()

    qualified = []
    for row in candidates:
        mech_skills = parse_skill_set(row["skills"])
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
        (mechanic_id,),
    ).fetchone()

    if mech is None:
        return None, "Selected mechanic does not exist."
    if not mech["is_active"]:
        return None, f"Cannot assign {mech['full_name']}: mechanic account is deactivated."
    if not mech["is_verified"]:
        return None, f"Cannot assign {mech['full_name']}: mechanic has not completed OTP verification."

    avail = (mech["availability_status"] or "").strip()
    if normalize_token(avail) == "on leave":
        return None, f"Cannot assign {mech['full_name']}: mechanic is currently On Leave."
    if normalize_token(avail) != "available":
        return None, f"Cannot assign {mech['full_name']}: mechanic is currently {avail or 'Unavailable'}."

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
    mech_skills = parse_skill_set(mech["skills"])
    missing = [s for s in required_display if normalize_token(s) not in mech_skills]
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
