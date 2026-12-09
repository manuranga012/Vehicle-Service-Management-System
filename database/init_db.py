"""Database initialization, safe schema migration, and sample data seeder."""

import os
import sys
from datetime import date, timedelta
from werkzeug.security import generate_password_hash

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from config import Config
from database.db import create_connection


SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "schema.sql")


def _existing_columns(conn, table_name):
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {r["name"] for r in rows}


def _apply_safe_migrations(conn):
    """Add new columns to pre-existing tables without dropping or altering existing rows."""
    user_cols = _existing_columns(conn, "users")
    if "is_verified" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_verified INTEGER NOT NULL DEFAULT 1")

    vehicle_cols = _existing_columns(conn, "vehicles")
    if "category_id" not in vehicle_cols:
        conn.execute(
            "ALTER TABLE vehicles ADD COLUMN category_id INTEGER REFERENCES vehicle_categories(id)"
        )
    if "subcategory" not in vehicle_cols:
        conn.execute("ALTER TABLE vehicles ADD COLUMN subcategory TEXT DEFAULT ''")
    if "fuel_type" not in vehicle_cols:
        conn.execute("ALTER TABLE vehicles ADD COLUMN fuel_type TEXT DEFAULT 'Petrol'")

    mech_cols = _existing_columns(conn, "mechanics")
    if "profile_photo" not in mech_cols:
        conn.execute("ALTER TABLE mechanics ADD COLUMN profile_photo TEXT DEFAULT ''")
    if "skills" not in mech_cols:
        conn.execute("ALTER TABLE mechanics ADD COLUMN skills TEXT DEFAULT ''")

    booking_cols = _existing_columns(conn, "bookings")
    if "preferred_mechanic_id" not in booking_cols:
        conn.execute(
            "ALTER TABLE bookings ADD COLUMN preferred_mechanic_id INTEGER REFERENCES mechanics(id)"
        )

    bill_cols = _existing_columns(conn, "bills")
    if "service_charges" not in bill_cols:
        conn.execute("ALTER TABLE bills ADD COLUMN service_charges REAL NOT NULL DEFAULT 0")
    if "tax_rate" not in bill_cols:
        conn.execute("ALTER TABLE bills ADD COLUMN tax_rate REAL NOT NULL DEFAULT 0")
    if "tax_amount" not in bill_cols:
        conn.execute("ALTER TABLE bills ADD COLUMN tax_amount REAL NOT NULL DEFAULT 0")

    # Migrate otp_verifications CHECK constraint to allow 'password_reset' while preserving rows
    otp_ddl_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'otp_verifications'"
    ).fetchone()
    if otp_ddl_row and "password_reset" not in (otp_ddl_row["sql"] or ""):
        conn.execute("DROP TABLE IF EXISTS otp_verifications_legacy")
        conn.execute("ALTER TABLE otp_verifications RENAME TO otp_verifications_legacy")
        conn.execute(
            """
            CREATE TABLE otp_verifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                email TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN ('customer_registration', 'mechanic_registration', 'password_reset')),
                otp_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 5,
                is_used INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            INSERT INTO otp_verifications (id, user_id, email, purpose, otp_hash, expires_at, attempts, max_attempts, is_used, created_at)
            SELECT id, user_id, email, purpose, otp_hash, expires_at, attempts, max_attempts, is_used, created_at
            FROM otp_verifications_legacy
            """
        )
        conn.execute("DROP TABLE otp_verifications_legacy")

    # Reconcile stale 'Busy' status for mechanics who have no active assigned/in-progress jobs
    conn.execute(
        """
        UPDATE mechanics
        SET availability_status = 'Available'
        WHERE LOWER(TRIM(availability_status)) = 'busy'
          AND NOT EXISTS (
              SELECT 1
              FROM assignments a
              JOIN bookings b ON a.booking_id = b.id
              WHERE a.mechanic_id = mechanics.id
                AND b.status IN ('Mechanic Assigned', 'In Progress')
          )
        """
    )


def seed_vehicle_categories_and_services(conn):
    """Ensure standard vehicle categories and compatible service catalogue exist."""
    cat_count = conn.execute("SELECT COUNT(*) FROM vehicle_categories").fetchone()[0]
    if cat_count == 0:
        categories = [
            (
                "Two Wheeler",
                "With Gear",
                "Two Wheeler - With Gear",
                "Motorcycles with manual clutch and geared transmission.",
            ),
            (
                "Two Wheeler",
                "Without Gear",
                "Two Wheeler - Without Gear",
                "Gearless scooters and mopeds with CVT/belt drive.",
            ),
            (
                "Four Wheeler",
                "Standard",
                "Four Wheeler",
                "Hatchbacks, Sedans, SUVs, MUVs, and passenger cars (Petrol/Diesel/CNG/Hybrid).",
            ),
            (
                "Electric Vehicle (EV)",
                "Electric Two Wheeler",
                "Electric Two Wheeler",
                "Battery-powered electric scooters and electric motorcycles.",
            ),
            (
                "Electric Vehicle (EV)",
                "Electric Four Wheeler",
                "Electric Four Wheeler",
                "Battery-electric passenger cars and SUVs.",
            ),
        ]
        conn.executemany(
            """
            INSERT INTO vehicle_categories (vehicle_type, subcategory, display_name, description, is_active)
            VALUES (?, ?, ?, ?, 1)
            """,
            categories,
        )

    cat_map = {
        r["display_name"]: r["id"]
        for r in conn.execute("SELECT id, display_name FROM vehicle_categories").fetchall()
    }

    svc_count = conn.execute("SELECT COUNT(*) FROM service_catalogue").fetchone()[0]
    if svc_count == 0:
        # (name, description, skill_tag, estimated_price, compatible_category_display_names)
        services_spec = [
            (
                "Engine Oil Change",
                "Drain old engine oil, replace oil filter, and refill manufacturer-grade oil.",
                "Engine Oil",
                950.0,
                ["Two Wheeler - With Gear", "Two Wheeler - Without Gear", "Four Wheeler"],
            ),
            (
                "Chain Cleaning and Lubrication",
                "Degrease drive chain, adjust slack tension, and apply high-grade chain lube.",
                "Chain & Gearbox",
                350.0,
                ["Two Wheeler - With Gear"],
            ),
            (
                "Clutch Inspection",
                "Inspect clutch plates, cable/hydraulic actuation, and free-play adjustment.",
                "Clutch Inspection",
                650.0,
                ["Two Wheeler - With Gear", "Four Wheeler"],
            ),
            (
                "Gearbox Inspection",
                "Check gear shifting smoothness, transmission oil level, and selector linkage.",
                "Chain & Gearbox",
                700.0,
                ["Two Wheeler - With Gear"],
            ),
            (
                "CVT Inspection",
                "Inspect continuously variable transmission rollers, variator, and clutch shoes.",
                "CVT & Belt",
                600.0,
                ["Two Wheeler - Without Gear"],
            ),
            (
                "Belt Inspection",
                "Inspect V-belt wear, cracks, tension, and pulley alignment for gearless drive.",
                "CVT & Belt",
                550.0,
                ["Two Wheeler - Without Gear"],
            ),
            (
                "Brake Service",
                "Inspect brake pads/shoes, clean discs/drums, check brake fluid, and calibrate.",
                "Brake Service",
                800.0,
                [
                    "Two Wheeler - With Gear",
                    "Two Wheeler - Without Gear",
                    "Four Wheeler",
                    "Electric Two Wheeler",
                    "Electric Four Wheeler",
                ],
            ),
            (
                "Tyre Inspection",
                "Check tread depth, sidewall damage, air pressure, and valve stems.",
                "Tyre Inspection",
                300.0,
                [
                    "Two Wheeler - With Gear",
                    "Two Wheeler - Without Gear",
                    "Electric Two Wheeler",
                ],
            ),
            (
                "Wheel Alignment",
                "Computerized camber, caster, and toe alignment calibration for four-wheelers.",
                "Wheel Alignment & Balancing",
                900.0,
                ["Four Wheeler"],
            ),
            (
                "Wheel Balancing",
                "Dynamic wheel weight balancing to eliminate high-speed steering vibration.",
                "Wheel Alignment & Balancing",
                700.0,
                ["Four Wheeler"],
            ),
            (
                "Battery Check",
                "12V starter battery voltage, cranking amps, and terminal corrosion check.",
                "Battery & Electrical",
                450.0,
                ["Four Wheeler"],
            ),
            (
                "AC Service",
                "Cabin cooling performance test, refrigerant top-up, and cabin filter cleaning.",
                "AC Service",
                1600.0,
                ["Four Wheeler"],
            ),
            (
                "General Service",
                "Complete multi-point preventive maintenance, filter cleaning, and road safety check.",
                "General Service",
                1400.0,
                ["Two Wheeler - With Gear", "Two Wheeler - Without Gear", "Four Wheeler"],
            ),
            (
                "Battery Health Check",
                "EV traction battery cell balance check, SoH scan, and thermal inspection.",
                "EV Battery",
                850.0,
                ["Electric Two Wheeler"],
            ),
            (
                "Battery Health Diagnostics",
                "High-voltage EV battery pack State-of-Health diagnostics and BMS scan.",
                "EV Battery",
                1500.0,
                ["Electric Four Wheeler"],
            ),
            (
                "Motor Inspection",
                "Electric traction motor bearing, insulation resistance, and cooling check.",
                "EV Motor & Controller",
                1100.0,
                ["Electric Two Wheeler", "Electric Four Wheeler"],
            ),
            (
                "Controller Inspection",
                "Inverter/motor controller firmware, thermal paste, and phase connector check.",
                "EV Motor & Controller",
                950.0,
                ["Electric Two Wheeler", "Electric Four Wheeler"],
            ),
            (
                "Charging System Check",
                "On-board charger, charging port pins, and DC fast-charge communication test.",
                "Charging System",
                1000.0,
                ["Electric Four Wheeler"],
            ),
            (
                "Electrical System Check",
                "DC-DC converter, lighting, horn, and wiring harness diagnostics.",
                "Battery & Electrical",
                600.0,
                ["Electric Two Wheeler"],
            ),
            (
                "AC System Check",
                "Electric compressor HVAC performance and battery thermal chiller loop inspection.",
                "AC Service",
                1700.0,
                ["Electric Four Wheeler"],
            ),
            (
                "Electrical System Diagnostics",
                "Full EV low-voltage auxiliary system, sensor bus, and relay diagnostics.",
                "Battery & Electrical",
                1200.0,
                ["Electric Four Wheeler"],
            ),
        ]

        for name, desc, skill_tag, price, compat_names in services_spec:
            cur = conn.execute(
                """
                INSERT INTO service_catalogue (name, description, skill_tag, estimated_price, is_active)
                VALUES (?, ?, ?, ?, 1)
                """,
                (name, desc, skill_tag, price),
            )
            svc_id = cur.lastrowid
            for cname in compat_names:
                cid = cat_map.get(cname)
                if cid:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO service_vehicle_compatibility (service_id, category_id)
                        VALUES (?, ?)
                        """,
                        (svc_id, cid),
                    )


def _backfill_existing_records(conn):
    """Map legacy vehicles and mechanics cleanly onto the new relational categories and skills."""
    cat_rows = conn.execute("SELECT * FROM vehicle_categories").fetchall()
    cat_by_name = {r["display_name"]: r for r in cat_rows}

    vehicles_missing_cat = conn.execute(
        "SELECT * FROM vehicles WHERE category_id IS NULL"
    ).fetchall()
    for v in vehicles_missing_cat:
        vtype = (v["vehicle_type"] or "").strip()
        if vtype in ("Two-Wheeler", "Two Wheeler"):
            cat = cat_by_name.get("Two Wheeler - Without Gear")
            fuel = "Petrol"
        elif vtype == "Electric Vehicle":
            cat = cat_by_name.get("Electric Four Wheeler")
            fuel = "Electric"
        else:
            cat = cat_by_name.get("Four Wheeler")
            fuel = "Petrol"
        if cat:
            conn.execute(
                """
                UPDATE vehicles
                SET vehicle_type = ?, category_id = ?, subcategory = ?, fuel_type = ?
                WHERE id = ?
                """,
                (cat["vehicle_type"], cat["id"], cat["subcategory"], fuel, v["id"]),
            )

    # Backfill mechanic skills & categories if mechanic_categories is empty
    mc_count = conn.execute("SELECT COUNT(*) FROM mechanic_categories").fetchone()[0]
    if mc_count == 0:
        defaults_by_email = {
            "rajesh.mechanic@vsms.com": (
                "Engine Oil, Chain & Gearbox, Clutch Inspection, CVT & Belt, Brake Service, Tyre Inspection, General Service",
                ["Four Wheeler", "Two Wheeler - With Gear", "Two Wheeler - Without Gear"],
            ),
            "vikram.mechanic@vsms.com": (
                "Brake Service, Tyre Inspection, Wheel Alignment & Balancing, Clutch Inspection, General Service, Battery & Electrical",
                ["Four Wheeler", "Two Wheeler - With Gear", "Two Wheeler - Without Gear"],
            ),
            "anita.mechanic@vsms.com": (
                "EV Battery, EV Motor & Controller, Charging System, AC Service, Battery & Electrical",
                ["Electric Two Wheeler", "Electric Four Wheeler", "Four Wheeler"],
            ),
        }
        mechs = conn.execute(
            """
            SELECT m.id, u.email, m.skills
            FROM mechanics m
            JOIN users u ON m.user_id = u.id
            """
        ).fetchall()
        for m in mechs:
            skills_str, cat_names = defaults_by_email.get(
                m["email"],
                (
                    "General Service, Brake Service, Engine Oil",
                    ["Four Wheeler", "Two Wheeler - With Gear", "Two Wheeler - Without Gear"],
                ),
            )
            if not (m["skills"] or "").strip():
                conn.execute(
                    "UPDATE mechanics SET skills = ? WHERE id = ?",
                    (skills_str, m["id"]),
                )
            for cname in cat_names:
                cat = cat_by_name.get(cname)
                if cat:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO mechanic_categories (mechanic_id, category_id)
                        VALUES (?, ?)
                        """,
                        (m["id"], cat["id"]),
                    )


def initialize_database(db_path=None, reset=False):
    """Create tables, run safe migrations, and seed initial data without losing existing records."""
    target_path = db_path or Config.DATABASE_PATH
    if reset and os.path.exists(target_path):
        os.remove(target_path)

    conn = create_connection(target_path)
    try:
        existing_tables = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        # Run safe column migrations on pre-existing tables before executing schema indexes
        if "users" in existing_tables:
            _apply_safe_migrations(conn)

        with open(SCHEMA_PATH, "r", encoding="utf-8") as schema_file:
            conn.executescript(schema_file.read())

        seed_vehicle_categories_and_services(conn)

        existing_users = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
        if existing_users == 0:
            seed_sample_data(conn)

        _backfill_existing_records(conn)
        conn.commit()
    finally:
        conn.close()


def seed_sample_data(conn):
    """Populate realistic sample accounts, vehicles, bookings, assignments, updates, bills, notifications, and feedback."""
    today = date.today()
    d_minus_6 = (today - timedelta(days=6)).isoformat()
    d_minus_4 = (today - timedelta(days=4)).isoformat()
    d_minus_1 = (today - timedelta(days=1)).isoformat()
    d_today = today.isoformat()
    d_plus_2 = (today + timedelta(days=2)).isoformat()
    d_plus_4 = (today + timedelta(days=4)).isoformat()

    # 1. Users (1 Default Admin, 3 Mechanics, 3 Customers — pre-seeded accounts are verified)
    users_data = [
        (
            "System Administrator",
            "admin@vsms.com",
            "9800000001",
            "AutoCare Hub HQ, Bengaluru",
            generate_password_hash("Admin@123"),
            "admin",
            1,
            1,
            1,
        ),
        (
            "Rajesh Sharma",
            "rajesh.mechanic@vsms.com",
            "9845011101",
            "Bay 1, AutoCare Service Center",
            generate_password_hash("Mech@123"),
            "mechanic",
            1,
            1,
            0,
        ),
        (
            "Vikram Nair",
            "vikram.mechanic@vsms.com",
            "9845011102",
            "Bay 2, AutoCare Service Center",
            generate_password_hash("Mech@123"),
            "mechanic",
            1,
            1,
            0,
        ),
        (
            "Anita Deshmukh",
            "anita.mechanic@vsms.com",
            "9845011103",
            "Bay 3, AutoCare Service Center",
            generate_password_hash("Mech@123"),
            "mechanic",
            1,
            1,
            0,
        ),
        (
            "Arjun Mehta",
            "arjun@example.com",
            "9886022201",
            "42 MG Road, Indiranagar, Bengaluru",
            generate_password_hash("Cust@123"),
            "customer",
            1,
            1,
            0,
        ),
        (
            "Priya Kulkarni",
            "priya@example.com",
            "9886022202",
            "18 Koramangala 4th Block, Bengaluru",
            generate_password_hash("Cust@123"),
            "customer",
            1,
            1,
            0,
        ),
        (
            "Rohan Verma",
            "rohan@example.com",
            "9886022203",
            "77 Jayanagar 3rd Block, Bengaluru",
            generate_password_hash("Cust@123"),
            "customer",
            1,
            1,
            0,
        ),
    ]

    conn.executemany(
        """
        INSERT INTO users (full_name, email, phone, address, password_hash, role, is_active, is_verified, must_change_password)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        users_data,
    )

    user_ids = {
        row["email"]: row["id"]
        for row in conn.execute("SELECT id, email FROM users").fetchall()
    }

    # 2. Mechanics profile details
    mechanics_data = [
        (
            user_ids["rajesh.mechanic@vsms.com"],
            "Engine Diagnostics & Transmission",
            8,
            "Busy",
            "",
            "Engine Oil, Chain & Gearbox, Clutch Inspection, CVT & Belt, Brake Service, Tyre Inspection, General Service",
        ),
        (
            user_ids["vikram.mechanic@vsms.com"],
            "Brake, Suspension & Wheel Alignment",
            6,
            "Available",
            "",
            "Brake Service, Tyre Inspection, Wheel Alignment & Balancing, Clutch Inspection, General Service, Battery & Electrical",
        ),
        (
            user_ids["anita.mechanic@vsms.com"],
            "AC, Electrical & EV Systems",
            5,
            "Available",
            "",
            "EV Battery, EV Motor & Controller, Charging System, AC Service, Battery & Electrical",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO mechanics (user_id, specialization, experience_years, availability_status, profile_photo, skills)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        mechanics_data,
    )

    mech_ids = {
        row["user_id"]: row["id"]
        for row in conn.execute("SELECT id, user_id FROM mechanics").fetchall()
    }

    cat_by_name = {
        r["display_name"]: r
        for r in conn.execute("SELECT * FROM vehicle_categories").fetchall()
    }
    svc_by_name = {
        r["name"]: r["id"]
        for r in conn.execute("SELECT id, name FROM service_catalogue").fetchall()
    }

    # 3. Vehicles
    fw = cat_by_name["Four Wheeler"]
    ev4 = cat_by_name["Electric Four Wheeler"]
    twg = cat_by_name["Two Wheeler - With Gear"]

    vehicles_data = [
        (user_ids["arjun@example.com"], "KA01AB4521", "Hyundai", "Creta SX", fw["vehicle_type"], fw["id"], fw["subcategory"], "Diesel", 2022),
        (user_ids["arjun@example.com"], "KA03MN7810", "Honda", "City ZX", fw["vehicle_type"], fw["id"], fw["subcategory"], "Petrol", 2020),
        (user_ids["priya@example.com"], "KA05CD9034", "Tata", "Nexon EV", ev4["vehicle_type"], ev4["id"], ev4["subcategory"], "Electric", 2023),
        (user_ids["rohan@example.com"], "KA02EF3319", "Yamaha", "FZ-S FI V3", twg["vehicle_type"], twg["id"], twg["subcategory"], "Petrol", 2021),
    ]
    conn.executemany(
        """
        INSERT INTO vehicles (user_id, registration_number, brand, model, vehicle_type, category_id, subcategory, fuel_type, year)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        vehicles_data,
    )

    vehicle_ids = {
        row["registration_number"]: row["id"]
        for row in conn.execute("SELECT id, registration_number FROM vehicles").fetchall()
    }

    # 4. Bookings across all 6 workflow stages
    bookings_data = [
        (
            user_ids["arjun@example.com"],
            vehicle_ids["KA03MN7810"],
            "Engine Oil Change, General Service",
            d_minus_6,
            "10,000 km scheduled service, engine oil replacement, and brake pad check.",
            "Bill Generated",
            "",
        ),
        (
            user_ids["priya@example.com"],
            vehicle_ids["KA05CD9034"],
            "AC System Check, Battery Health Diagnostics",
            d_minus_4,
            "Cabin cooling is weak during afternoon traffic and range readout flickers.",
            "Completed",
            "",
        ),
        (
            user_ids["arjun@example.com"],
            vehicle_ids["KA01AB4521"],
            "General Service, Brake Service",
            d_minus_1,
            "Slight knocking noise on cold start and front brake inspection needed.",
            "In Progress",
            "",
        ),
        (
            user_ids["rohan@example.com"],
            vehicle_ids["KA02EF3319"],
            "Chain Cleaning and Lubrication, Brake Service",
            d_today,
            "Chain slack noise and front disc brake squeak.",
            "Mechanic Assigned",
            "",
        ),
        (
            user_ids["priya@example.com"],
            vehicle_ids["KA05CD9034"],
            "Charging System Check",
            d_plus_2,
            "Verify DC fast charging port communication and thermal loop.",
            "Booking Approved",
            "",
        ),
        (
            user_ids["rohan@example.com"],
            vehicle_ids["KA02EF3319"],
            "Clutch Inspection, Gearbox Inspection",
            d_plus_4,
            "Hard gear shifts between 2nd and 3rd gear.",
            "Booking Requested",
            "",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO bookings (customer_id, vehicle_id, service_type, preferred_date, issue_description, status, rejection_reason)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        bookings_data,
    )

    booking_rows = conn.execute("SELECT id, status FROM bookings ORDER BY id").fetchall()
    b1, b2, b3, b4, b5, b6 = [r["id"] for r in booking_rows]

    booking_service_links = [
        (b1, svc_by_name["Engine Oil Change"]),
        (b1, svc_by_name["General Service"]),
        (b2, svc_by_name["AC System Check"]),
        (b2, svc_by_name["Battery Health Diagnostics"]),
        (b3, svc_by_name["General Service"]),
        (b3, svc_by_name["Brake Service"]),
        (b4, svc_by_name["Chain Cleaning and Lubrication"]),
        (b4, svc_by_name["Brake Service"]),
        (b5, svc_by_name["Charging System Check"]),
        (b6, svc_by_name["Clutch Inspection"]),
        (b6, svc_by_name["Gearbox Inspection"]),
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO booking_services (booking_id, service_id) VALUES (?, ?)",
        booking_service_links,
    )

    admin_id = user_ids["admin@vsms.com"]
    rajesh_uid = user_ids["rajesh.mechanic@vsms.com"]
    vikram_uid = user_ids["vikram.mechanic@vsms.com"]
    anita_uid = user_ids["anita.mechanic@vsms.com"]

    # 5. Assignments
    assignments_data = [
        (b1, mech_ids[rajesh_uid], admin_id, "Standard 10k km maintenance slot."),
        (b2, mech_ids[anita_uid], admin_id, "Priority EV & AC bay inspection."),
        (b3, mech_ids[rajesh_uid], admin_id, "Diesel diagnostic bay assigned."),
        (b4, mech_ids[vikram_uid], admin_id, "Check chain tension and front brake pads."),
    ]
    conn.executemany(
        """
        INSERT INTO assignments (booking_id, mechanic_id, assigned_by, notes)
        VALUES (?, ?, ?, ?)
        """,
        assignments_data,
    )

    # 6. Service Updates
    updates_data = [
        (b1, user_ids["arjun@example.com"], "Booking Requested", "Customer submitted booking request."),
        (b1, admin_id, "Booking Approved", "Booking verified and approved by service desk."),
        (b1, admin_id, "Mechanic Assigned", "Assigned to Rajesh Sharma."),
        (b1, rajesh_uid, "In Progress", "Drained old engine oil, replaced oil & air filters, inspected brakes."),
        (b1, rajesh_uid, "Completed", "Synthetic oil refill complete, road-tested OK."),
        (b1, admin_id, "Bill Generated", "Final service invoice generated."),
        (b2, user_ids["priya@example.com"], "Booking Requested", "Customer submitted booking request."),
        (b2, admin_id, "Booking Approved", "Approved for EV electrical & AC bay."),
        (b2, admin_id, "Mechanic Assigned", "Assigned to Anita Deshmukh."),
        (b2, anita_uid, "In Progress", "Checked EV battery SoH and chiller valve."),
        (b2, anita_uid, "Completed", "EV battery 96% SoH verified; AC refrigerant recharged."),
        (b3, user_ids["arjun@example.com"], "Booking Requested", "Customer submitted booking request."),
        (b3, admin_id, "Booking Approved", "Approved for maintenance bay."),
        (b3, admin_id, "Mechanic Assigned", "Assigned to Rajesh Sharma."),
        (b3, rajesh_uid, "In Progress", "Inspecting front brake pads and engine mounts."),
        (b4, user_ids["rohan@example.com"], "Booking Requested", "Customer submitted booking request."),
        (b4, admin_id, "Booking Approved", "Approved for two-wheeler bay."),
        (b4, admin_id, "Mechanic Assigned", "Assigned to Vikram Nair."),
        (b5, user_ids["priya@example.com"], "Booking Requested", "Customer submitted booking request."),
        (b5, admin_id, "Booking Approved", "Slot confirmed; mechanic assignment pending."),
        (b6, user_ids["rohan@example.com"], "Booking Requested", "Customer submitted booking request."),
    ]
    conn.executemany(
        """
        INSERT INTO service_updates (booking_id, updated_by, status, repair_notes)
        VALUES (?, ?, ?, ?)
        """,
        updates_data,
    )

    # 7. Bills
    conn.execute(
        """
        INSERT INTO bills (booking_id, customer_id, mechanic_id, labour_charges, additional_charges, total_amount, bill_notes, generated_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            b1,
            user_ids["arjun@example.com"],
            mech_ids[rajesh_uid],
            1450.00,
            2850.00,
            4300.00,
            "Includes 5W-30 full synthetic engine oil (4L), OEM oil & air filters, and 40-point inspection.",
            admin_id,
        ),
    )

    # 8. Sample Notifications & Feedback
    conn.executemany(
        """
        INSERT INTO notifications (user_id, booking_id, title, message, is_read)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            (
                user_ids["arjun@example.com"],
                b1,
                "Bill Generated",
                f"Invoice for Booking #{b1} (Rs. 4300.00) is ready to view and print.",
                1,
            ),
            (
                user_ids["arjun@example.com"],
                b3,
                "Service In Progress",
                f"Mechanic Rajesh Sharma has started work on Booking #{b3} (KA01AB4521).",
                0,
            ),
            (
                user_ids["priya@example.com"],
                b2,
                "Service Completed",
                f"Your Tata Nexon EV (Booking #{b2}) service is completed! Please share your feedback.",
                0,
            ),
        ],
    )

    conn.execute(
        """
        INSERT INTO feedback (booking_id, customer_id, mechanic_id, overall_rating, service_quality, mechanic_behaviour, work_satisfaction, comments)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            b1,
            user_ids["arjun@example.com"],
            mech_ids[rajesh_uid],
            5,
            5,
            5,
            5,
            "Very smooth oil change and thorough inspection. Delivered on time.",
        ),
    )


if __name__ == "__main__":
    reset_flag = "--reset" in sys.argv
    initialize_database(reset=reset_flag)
    print(f"Database initialized successfully at: {Config.DATABASE_PATH}")
