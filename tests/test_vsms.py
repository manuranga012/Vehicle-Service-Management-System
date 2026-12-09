"""Comprehensive end-to-end integration tests for the upgraded VSMS."""

import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta

from app import create_app
from database.db import create_connection
from database.init_db import initialize_database


class TestVSMSUpgraded(unittest.TestCase):
    """Verify OTP verification, CSRF, vehicle categories, compatible services, skill matching, notifications, feedback, and billing."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_vsms.db")
        initialize_database(db_path=self.db_path, reset=True)
        self.sent_emails = []

        def fake_mail_sender(to_email, subject, body_text):
            self.sent_emails.append(
                {"to": to_email, "subject": subject, "body": body_text}
            )
            return True, "Sent via test backend"

        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "SECRET_KEY": "test-secret-key",
                "CSRF_ENABLED": True,
                "OTP_RESEND_COOLDOWN_SECONDS": 0,
                "MAIL_SENDER": fake_mail_sender,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _csrf_for(self, path="/login"):
        res = self.client.get(path)
        match = re.search(rb'name="csrf_token"\s+value="([^"]+)"', res.data)
        if not match:
            match = re.search(rb'<meta name="csrf-token" content="([^"]+)"', res.data)
        if not match:
            raise AssertionError(f"CSRF token not found on {path}")
        return match.group(1).decode("utf-8")

    def _post(self, path, data=None, form_page="/login", follow_redirects=False):
        payload = dict(data or {})
        payload["csrf_token"] = self._csrf_for(form_page)
        return self.client.post(path, data=payload, follow_redirects=follow_redirects)

    def login(self, email, password, follow_redirects=False):
        return self._post(
            "/login",
            {"email": email, "password": password},
            form_page="/login",
            follow_redirects=follow_redirects,
        )

    def logout(self):
        return self.client.get("/logout", follow_redirects=True)

    def _extract_last_otp(self, recipient_email):
        for mail in reversed(self.sent_emails):
            if mail["to"].lower() == recipient_email.lower():
                m = re.search(r"\b(\d{6})\b", mail["body"])
                if m:
                    return m.group(1)
        return None

    def test_all_post_forms_have_csrf_and_csrf_enforced(self):
        # 1. Verify every POST form across all templates contains csrf_token
        missing = []
        for root, _, files in os.walk("templates"):
            for fname in files:
                if not fname.endswith(".html"):
                    continue
                full_path = os.path.join(root, fname)
                with open(full_path, encoding="utf-8") as fh:
                    content = fh.read()
                for m in re.finditer(r'<form\b[^>]*method=["\']POST["\'][^>]*>', content, re.I):
                    snippet = content[m.end() : m.end() + 300]
                    if "csrf_token" not in snippet:
                        missing.append((full_path, m.group(0)))
        self.assertEqual(missing, [], f"POST forms missing CSRF token: {missing}")

        # 2. Verify submitting POST without CSRF token returns 400
        no_csrf = self.client.post(
            "/login",
            data={"email": "admin@vsms.com", "password": "Admin@123"},
        )
        self.assertEqual(no_csrf.status_code, 400)

    def test_smtp_failure_never_pretends_otp_sent(self):
        # When Sandbox Mode is disabled ('false') and SMTP is unconfigured, registration fails honestly
        self.app.config["MAIL_SENDER"] = None
        self.app.config["SMTP_HOST"] = ""
        self.app.config["OTP_SANDBOX_MODE"] = "false"
        resp = self._post(
            "/register",
            {
                "full_name": "Fail Mail User",
                "email": "failmail@example.com",
                "phone": "9900112233",
                "address": "Test",
                "password": "Password@1",
                "confirm_password": "Password@1",
            },
            form_page="/register",
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Unable to send verification OTP email", resp.data)

        conn = create_connection(self.db_path)
        user = conn.execute(
            "SELECT * FROM users WHERE email = 'failmail@example.com'"
        ).fetchone()
        conn.close()
        self.assertIsNone(user)

    def test_sandbox_otp_mode_for_customer_and_mechanic(self):
        # Default auto sandbox mode without SMTP displays Sandbox OTP and enforces real verification
        self.app.config["MAIL_SENDER"] = None
        self.app.config["SMTP_HOST"] = ""
        self.app.config["OTP_SANDBOX_MODE"] = "auto"

        reg = self._post(
            "/register",
            {
                "full_name": "Sandbox Customer",
                "email": "sandboxcust@example.com",
                "phone": "9876501234",
                "address": "Bengaluru",
                "password": "Password@1",
                "confirm_password": "Password@1",
            },
            form_page="/register",
            follow_redirects=True,
        )
        self.assertIn(b"Sandbox OTP Verification Mode", reg.data)
        otp_match = re.search(rb"Sandbox OTP Verification Mode[\s\S]*?>\s*(\d{6})\s*<", reg.data)
        self.assertIsNotNone(otp_match)
        sandbox_otp = otp_match.group(1).decode("utf-8")

        ver = self._post(
            "/verify-otp",
            {"email": "sandboxcust@example.com", "otp": sandbox_otp},
            form_page="/verify-otp",
            follow_redirects=True,
        )
        self.assertIn(b"OTP verified! Your account is now active", ver.data)

        login_ok = self.login("sandboxcust@example.com", "Password@1", follow_redirects=True)
        self.assertIn(b"Customer Dashboard", login_ok.data)
        self.logout()

        # Admin adds mechanic in Sandbox Mode -> shows Sandbox OTP and allows mechanic verification
        self.login("admin@vsms.com", "Admin@123")
        mech_add = self._post(
            "/admin/mechanics/add",
            {
                "full_name": "Sandbox Mech",
                "email": "sandboxmech@vsms.com",
                "phone": "9876509999",
                "password": "Password@1",
            },
            form_page="/admin/mechanics",
            follow_redirects=True,
        )
        self.assertIn(b"Sandbox OTP Mode active", mech_add.data)
        mech_otp_match = re.search(rb"verification OTP:\s*(\d{6})", mech_add.data)
        self.assertIsNotNone(mech_otp_match)
        self.logout()

        m_ver = self._post(
            "/verify-otp",
            {"email": "sandboxmech@vsms.com", "otp": mech_otp_match.group(1).decode("utf-8")},
            form_page="/verify-otp",
            follow_redirects=True,
        )
        self.assertIn(b"OTP verified! Your account is now active", m_ver.data)

        m_login = self.login("sandboxmech@vsms.com", "Password@1", follow_redirects=True)
        self.assertIn(b"Mechanic Workshop Dashboard", m_login.data)
        self.logout()

    def test_customer_and_mechanic_otp_verification_expiry_and_attempts(self):
        # 1. Customer registers -> receives OTP email (hashed in DB)
        reg = self._post(
            "/register",
            {
                "full_name": "Kiran Rao",
                "email": "kiran@example.com",
                "phone": "9900112233",
                "address": "12 HSR Layout",
                "role": "admin",  # Spoof attempt must be ignored
                "password": "Password@1",
                "confirm_password": "Password@1",
            },
            form_page="/register",
            follow_redirects=True,
        )
        self.assertIn(b"6-digit verification OTP has been sent", reg.data)

        otp1 = self._extract_last_otp("kiran@example.com")
        self.assertIsNotNone(otp1)

        conn = create_connection(self.db_path)
        user_row = conn.execute(
            "SELECT * FROM users WHERE email = 'kiran@example.com'"
        ).fetchone()
        otp_row = conn.execute(
            "SELECT * FROM otp_verifications WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_row["id"],),
        ).fetchone()
        conn.close()
        self.assertEqual(user_row["role"], "customer")
        self.assertEqual(user_row["is_verified"], 0)
        # OTP must NEVER be stored in plain text
        self.assertNotEqual(otp_row["otp_hash"], otp1)
        self.assertNotIn(otp1, otp_row["otp_hash"])

        # Unverified customer cannot log in
        unverified_login = self.login("kiran@example.com", "Password@1", follow_redirects=True)
        self.assertIn(b"not verified yet", unverified_login.data)

        # Invalid OTP decrements attempts
        wrong_otp = self._post(
            "/verify-otp",
            {"email": "kiran@example.com", "otp": "000000"},
            form_page="/verify-otp",
            follow_redirects=True,
        )
        self.assertIn(b"Incorrect OTP", wrong_otp.data)

        # Simulate expired OTP
        conn = create_connection(self.db_path)
        past_ts = (datetime.now() - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE otp_verifications SET expires_at = ? WHERE user_id = ?",
            (past_ts, user_row["id"]),
        )
        conn.commit()
        conn.close()

        exp_resp = self._post(
            "/verify-otp",
            {"email": "kiran@example.com", "otp": otp1},
            form_page="/verify-otp",
            follow_redirects=True,
        )
        self.assertIn(b"expired", exp_resp.data)

        # Resend OTP and verify successfully
        resend = self._post(
            "/resend-otp",
            {"email": "kiran@example.com"},
            form_page="/verify-otp",
            follow_redirects=True,
        )
        self.assertIn(b"A new 6-digit OTP has been sent", resend.data)
        otp2 = self._extract_last_otp("kiran@example.com")
        self.assertIsNotNone(otp2)

        ok_ver = self._post(
            "/verify-otp",
            {"email": "kiran@example.com", "otp": otp2},
            form_page="/verify-otp",
            follow_redirects=True,
        )
        self.assertIn(b"OTP verified! Your account is now active", ok_ver.data)

        # Duplicate registration using verified email rejected
        dup = self._post(
            "/register",
            {
                "full_name": "Kiran Clone",
                "email": "kiran@example.com",
                "phone": "9900112299",
                "password": "Password@1",
                "confirm_password": "Password@1",
            },
            form_page="/register",
            follow_redirects=True,
        )
        self.assertIn(b"already exists", dup.data)

        # Now Kiran can log in cleanly
        cust_login = self.login("kiran@example.com", "Password@1", follow_redirects=True)
        self.assertIn(b"Customer Dashboard", cust_login.data)
        self.logout()

        # 2. Admin creates a mechanic -> mechanic starts unverified, receives OTP, verifies, logs in
        self.login("admin@vsms.com", "Admin@123")
        conn = create_connection(self.db_path)
        ev2_cat = conn.execute(
            "SELECT id FROM vehicle_categories WHERE display_name = 'Electric Two Wheeler'"
        ).fetchone()
        conn.close()

        add_m = self._post(
            "/admin/mechanics/add",
            {
                "full_name": "Karthik EV",
                "email": "karthik.ev@vsms.com",
                "phone": "9845055443",
                "specialization": "EV Battery & Motor",
                "experience_years": "4",
                "availability_status": "Available",
                "category_ids": [str(ev2_cat["id"])],
                "skills": ["EV Battery", "EV Motor & Controller"],
                "password": "MechOtp@1",
            },
            form_page="/admin/mechanics",
            follow_redirects=True,
        )
        self.assertIn(b"verification OTP sent to karthik.ev@vsms.com", add_m.data)
        self.assertIn(b"Pending OTP", add_m.data)
        self.logout()

        # Unverified mechanic blocked from logging in
        mech_blocked = self.login("karthik.ev@vsms.com", "MechOtp@1", follow_redirects=True)
        self.assertIn(b"not verified yet", mech_blocked.data)

        mech_otp = self._extract_last_otp("karthik.ev@vsms.com")
        self.assertIsNotNone(mech_otp)
        mech_ver = self._post(
            "/verify-otp",
            {"email": "karthik.ev@vsms.com", "otp": mech_otp},
            form_page="/verify-otp",
            follow_redirects=True,
        )
        self.assertIn(b"OTP verified", mech_ver.data)

        mech_login = self.login("karthik.ev@vsms.com", "MechOtp@1")
        self.assertEqual(mech_login.status_code, 302)
        self.assertIn("/mechanic/dashboard", mech_login.headers["Location"])
        self.logout()

    def test_vehicle_categories_compatible_services_skill_matching_and_full_workflow(self):
        # Log in as Priya (existing verified customer)
        self.login("priya@example.com", "Cust@123")

        conn = create_connection(self.db_path)
        cat_ev2 = conn.execute(
            "SELECT id FROM vehicle_categories WHERE display_name = 'Electric Two Wheeler'"
        ).fetchone()["id"]
        cat_tw_nogear = conn.execute(
            "SELECT id FROM vehicle_categories WHERE display_name = 'Two Wheeler - Without Gear'"
        ).fetchone()["id"]
        oil_change_id = conn.execute(
            "SELECT id FROM service_catalogue WHERE name = 'Engine Oil Change'"
        ).fetchone()["id"]
        chain_clean_id = conn.execute(
            "SELECT id FROM service_catalogue WHERE name = 'Chain Cleaning and Lubrication'"
        ).fetchone()["id"]
        ev_batt_id = conn.execute(
            "SELECT id FROM service_catalogue WHERE name = 'Battery Health Check'"
        ).fetchone()["id"]
        ev_motor_id = conn.execute(
            "SELECT id FROM service_catalogue WHERE name = 'Motor Inspection'"
        ).fetchone()["id"]
        conn.close()

        # Add an Electric Two Wheeler (Ather 450X) and a Two Wheeler Without Gear (Honda Activa)
        self._post(
            "/customer/vehicles/add",
            {
                "registration_number": "KA05EV1111",
                "brand": "Ather",
                "model": "450X",
                "category_id": str(cat_ev2),
                "fuel_type": "Electric",
                "year": "2024",
            },
            form_page="/customer/vehicles",
        )
        self._post(
            "/customer/vehicles/add",
            {
                "registration_number": "KA05SC2222",
                "brand": "Honda",
                "model": "Activa 6G",
                "category_id": str(cat_tw_nogear),
                "fuel_type": "Petrol",
                "year": "2023",
            },
            form_page="/customer/vehicles",
        )

        conn = create_connection(self.db_path)
        ather_id = conn.execute(
            "SELECT id FROM vehicles WHERE registration_number = 'KA05EV1111'"
        ).fetchone()["id"]
        activa_id = conn.execute(
            "SELECT id FROM vehicles WHERE registration_number = 'KA05SC2222'"
        ).fetchone()["id"]
        conn.close()

        # Verify Electric Two Wheeler compatible services exclude Engine Oil Change & Chain Cleaning
        api_ev = self.client.get(
            f"/customer/api/vehicle-services/{ather_id}?service_ids={ev_batt_id},{ev_motor_id}"
        )
        self.assertEqual(api_ev.status_code, 200)
        ev_data = api_ev.get_json()
        ev_service_names = {s["name"] for s in ev_data["services"]}
        self.assertIn("Battery Health Check", ev_service_names)
        self.assertIn("Motor Inspection", ev_service_names)
        self.assertNotIn("Engine Oil Change", ev_service_names)
        self.assertNotIn("Clutch Inspection", ev_service_names)
        self.assertNotIn("Gearbox Inspection", ev_service_names)

        # Verify skill-matched mechanic for EV2 Battery & Motor is Anita Deshmukh (and NOT Rajesh)
        matched_names = [m["full_name"] for m in ev_data["mechanics"]]
        self.assertIn("Anita Deshmukh", matched_names)
        self.assertNotIn("Rajesh Sharma", matched_names)

        # Verify Two Wheeler Without Gear excludes Chain Cleaning and Clutch/Gearbox
        api_sc = self.client.get(f"/customer/api/vehicle-services/{activa_id}")
        sc_names = {s["name"] for s in api_sc.get_json()["services"]}
        self.assertIn("CVT Inspection", sc_names)
        self.assertIn("Belt Inspection", sc_names)
        self.assertNotIn("Chain Cleaning and Lubrication", sc_names)
        self.assertNotIn("Clutch Inspection", sc_names)
        self.assertNotIn("Gearbox Inspection", sc_names)

        # Backend MUST reject incompatible vehicle-service combinations
        bad_book = self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ather_id),
                "service_ids": [str(oil_change_id)],
                "preferred_date": (date.today() + timedelta(days=1)).isoformat(),
                "issue_description": "Invalid ICE service on EV",
            },
            form_page="/customer/book-service",
            follow_redirects=True,
        )
        self.assertIn(b"incompatible with this vehicle", bad_book.data)

        bad_book2 = self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(activa_id),
                "service_ids": [str(chain_clean_id)],
                "preferred_date": (date.today() + timedelta(days=1)).isoformat(),
            },
            form_page="/customer/book-service",
            follow_redirects=True,
        )
        self.assertIn(b"incompatible with this vehicle", bad_book2.data)

        # Submit valid compatible EV booking with multiple services
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        good_book = self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ather_id),
                "service_ids": [str(ev_batt_id), str(ev_motor_id)],
                "preferred_date": tomorrow,
                "issue_description": "Range drop and slight motor whine.",
            },
            form_page="/customer/book-service",
            follow_redirects=True,
        )
        self.assertIn(b"requested successfully", good_book.data)

        conn = create_connection(self.db_path)
        booking = conn.execute(
            "SELECT * FROM bookings WHERE vehicle_id = ? ORDER BY id DESC LIMIT 1",
            (ather_id,),
        ).fetchone()
        anita_mech_id = conn.execute(
            "SELECT m.id FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.email = 'anita.mechanic@vsms.com'"
        ).fetchone()["id"]
        conn.close()
        booking_id = booking["id"]

        # Feedback must NOT be allowed before completion
        early_fb = self._post(
            f"/customer/bookings/{booking_id}/feedback",
            {
                "overall_rating": "5",
                "service_quality": "5",
                "mechanic_behaviour": "5",
                "work_satisfaction": "5",
                "comments": "Too early!",
            },
            form_page="/customer/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"after the service is Completed", early_fb.data)
        self.logout()

        # Admin approves and assigns Anita
        self.login("admin@vsms.com", "Admin@123")
        self._post(f"/admin/bookings/{booking_id}/approve", form_page="/admin/bookings")
        self._post(
            f"/admin/bookings/{booking_id}/assign",
            {"mechanic_id": str(anita_mech_id), "notes": "Check BMS cells."},
            form_page="/admin/bookings",
        )
        self.logout()

        # Anita updates to In Progress and Completed
        self.login("anita.mechanic@vsms.com", "Mech@123")
        self._post(
            f"/mechanic/jobs/{booking_id}/update",
            {"status": "In Progress", "repair_notes": "Running EV battery cell balance scan."},
            form_page="/mechanic/jobs",
        )
        self._post(
            f"/mechanic/jobs/{booking_id}/update",
            {"status": "Completed", "repair_notes": "Battery SoH 98%, motor bearing lubricated."},
            form_page="/mechanic/jobs",
        )
        self.logout()

        # Admin generates bill
        self.login("admin@vsms.com", "Admin@123")
        bill_res = self._post(
            f"/admin/bookings/{booking_id}/generate-bill",
            {
                "labour_charges": "900.00",
                "additional_charges": "350.00",
                "bill_notes": "EV diagnostic report & bearing lube.",
            },
            form_page="/admin/bills",
            follow_redirects=True,
        )
        self.assertIn(b"1250.00", bill_res.data)
        self.logout()

        # Customer checks notifications (submitted, approved, assigned, started, completed, bill generated = 6!)
        self.login("priya@example.com", "Cust@123")
        notif_page = self.client.get("/customer/notifications")
        self.assertIn(b"Booking Request Submitted", notif_page.data)
        self.assertIn(b"Booking Approved", notif_page.data)
        self.assertIn(b"Mechanic Assigned", notif_page.data)
        self.assertIn(b"Service Work Started", notif_page.data)
        self.assertIn(b"Service Completed", notif_page.data)
        self.assertIn(b"Bill Generated", notif_page.data)

        # Mark all notifications read
        self._post("/customer/notifications/read-all", form_page="/customer/notifications")
        conn = create_connection(self.db_path)
        unread_after = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0",
            (booking["customer_id"],),
        ).fetchone()[0]
        conn.close()
        self.assertEqual(unread_after, 0)

        # Customer submits feedback & rating; duplicate feedback is rejected
        fb_ok = self._post(
            f"/customer/bookings/{booking_id}/feedback",
            {
                "overall_rating": "5",
                "service_quality": "5",
                "mechanic_behaviour": "5",
                "work_satisfaction": "5",
                "comments": "Excellent EV diagnostic service by Anita!",
            },
            form_page="/customer/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"Thank you! Your feedback", fb_ok.data)

        fb_dup = self._post(
            f"/customer/bookings/{booking_id}/feedback",
            {
                "overall_rating": "4",
                "service_quality": "4",
                "mechanic_behaviour": "4",
                "work_satisfaction": "4",
                "comments": "Duplicate attempt",
            },
            form_page="/customer/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"already submitted feedback", fb_dup.data)
        self.logout()

        # Another customer gets 403 if attempting to submit feedback for Priya's booking
        self.login("arjun@example.com", "Cust@123")
        unauth_fb = self._post(
            f"/customer/bookings/{booking_id}/feedback",
            {
                "overall_rating": "1",
                "service_quality": "1",
                "mechanic_behaviour": "1",
                "work_satisfaction": "1",
            },
            form_page="/customer/bookings",
        )
        self.assertEqual(unauth_fb.status_code, 403)
        self.logout()

        # Admin views feedback & mechanic ratings, and manages service catalogue / categories
        self.login("admin@vsms.com", "Admin@123")
        fb_admin = self.client.get("/admin/feedback")
        self.assertEqual(fb_admin.status_code, 200)
        self.assertIn(b"Excellent EV diagnostic service by Anita!", fb_admin.data)

        # Admin adds a new service to catalogue & toggles a category
        add_svc = self._post(
            "/admin/services/add",
            {
                "name": "EV Software Firmware Update",
                "skill_tag": "EV Motor & Controller",
                "estimated_price": "400.00",
                "category_ids": [str(cat_ev2)],
                "description": "Update motor controller firmware.",
            },
            form_page="/admin/services",
            follow_redirects=True,
        )
        self.assertIn(b"EV Software Firmware Update", add_svc.data)

        add_cat = self._post(
            "/admin/categories/add",
            {
                "vehicle_type": "Four Wheeler",
                "subcategory": "Luxury Sedan",
                "display_name": "Four Wheeler - Luxury Sedan",
                "description": "Premium sedan servicing",
            },
            form_page="/admin/categories",
            follow_redirects=True,
        )
        self.assertIn(b"Four Wheeler - Luxury Sedan", add_cat.data)

    def test_strict_10_digit_phone_validation_and_new_logo_across_pages(self):
        # Verify strict 10-digit phone validation on Customer registration
        invalid_phones = ["987654321", "98765432101", "98765abc12", "98765 43210", "+919876543210", "98765-43210"]
        for bad_phone in invalid_phones:
            resp = self._post(
                "/register",
                {
                    "full_name": "Phone Test",
                    "email": "phonetest@example.com",
                    "phone": bad_phone,
                    "password": "Password@1",
                    "confirm_password": "Password@1",
                },
                form_page="/register",
                follow_redirects=True,
            )
            self.assertIn(b"exactly 10 digits", resp.data, f"Failed to reject phone: {bad_phone}")

        # Verify strict 10-digit phone validation on Admin Add Mechanic
        self.login("admin@vsms.com", "Admin@123")
        for bad_phone in ("123456789", "12345678901", "98ab567890"):
            m_resp = self._post(
                "/admin/mechanics/add",
                {
                    "full_name": "Bad Phone Mech",
                    "email": "badmech@vsms.com",
                    "phone": bad_phone,
                    "password": "Password@1",
                },
                form_page="/admin/mechanics",
                follow_redirects=True,
            )
            self.assertIn(b"10-digit phone number", m_resp.data)

        # Verify AUTOCARE logo asset exists & renders across public, auth, and all 3 role dashboards (and old VS brand-mark is gone)
        self.assertTrue(os.path.isfile("static/images/autocare-logo.png"))

        admin_dash = self.client.get("/admin/dashboard")
        self.assertIn(b"autocare-logo.png", admin_dash.data)
        self.assertNotIn(b"brand-mark", admin_dash.data)
        self.logout()

        for path in ["/", "/login", "/register", "/verify-otp", "/forgot-password"]:
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"autocare-logo.png", page.data)
            self.assertNotIn(b"brand-mark", page.data)

        self.login("priya@example.com", "Cust@123")
        cust_dash = self.client.get("/customer/dashboard")
        self.assertIn(b"autocare-logo.png", cust_dash.data)
        self.assertNotIn(b"brand-mark", cust_dash.data)
        self.logout()

        self.login("rajesh.mechanic@vsms.com", "Mech@123")
        mech_dash = self.client.get("/mechanic/dashboard")
        self.assertIn(b"autocare-logo.png", mech_dash.data)
        self.assertNotIn(b"brand-mark", mech_dash.data)
        self.logout()

    def test_otp_resend_cooldown_and_otp_password_recovery(self):
        self.app.config["OTP_RESEND_COOLDOWN_SECONDS"] = 60

        # Step 1: Request password recovery OTP for verified customer Priya
        req = self._post(
            "/forgot-password",
            {"email": "priya@example.com"},
            form_page="/forgot-password",
            follow_redirects=True,
        )
        self.assertIn(b"password recovery OTP has been sent", req.data)
        otp1 = self._extract_last_otp("priya@example.com")
        self.assertIsNotNone(otp1)

        # Immediate resend must be blocked by 60s cooldown
        cool = self._post(
            "/resend-reset-otp",
            {"email": "priya@example.com"},
            form_page="/reset-password",
            follow_redirects=True,
        )
        self.assertIn(b"Please wait", cool.data)

        # Wrong OTP is rejected and decrements attempts
        bad_reset = self._post(
            "/reset-password",
            {
                "email": "priya@example.com",
                "otp": "000000",
                "new_password": "PriyaNew@99",
                "confirm_password": "PriyaNew@99",
            },
            form_page="/reset-password",
            follow_redirects=True,
        )
        self.assertIn(b"Incorrect OTP", bad_reset.data)

        # Valid recovery OTP resets password
        ok_reset = self._post(
            "/reset-password",
            {
                "email": "priya@example.com",
                "otp": otp1,
                "new_password": "PriyaNew@99",
                "confirm_password": "PriyaNew@99",
            },
            form_page="/reset-password",
            follow_redirects=True,
        )
        self.assertIn(b"Password reset successfully", ok_reset.data)

        # Used OTP cannot be reused
        reuse_reset = self._post(
            "/reset-password",
            {
                "email": "priya@example.com",
                "otp": otp1,
                "new_password": "PriyaReuse@1",
                "confirm_password": "PriyaReuse@1",
            },
            form_page="/reset-password",
            follow_redirects=True,
        )
        self.assertIn(b"No active OTP found", reuse_reset.data)

        # Log in with new password succeeds
        login_ok = self.login("priya@example.com", "PriyaNew@99", follow_redirects=True)
        self.assertIn(b"Customer Dashboard", login_ok.data)
        self.logout()

    def test_strict_mechanic_assignment_skills_availability_and_conflicts(self):
        # Create a booking requiring TWO skills (EV Battery + AC Service) on Electric Four Wheeler
        self.login("priya@example.com", "Cust@123")
        conn = create_connection(self.db_path)
        ev4_id = conn.execute(
            "SELECT id FROM vehicles WHERE registration_number = 'KA05CD9034'"
        ).fetchone()["id"]
        ev4_cat_id = conn.execute(
            "SELECT category_id FROM vehicles WHERE id = ?", (ev4_id,)
        ).fetchone()["category_id"]
        ev_batt_svc = conn.execute(
            "SELECT id FROM service_catalogue WHERE name = 'Battery Health Diagnostics'"
        ).fetchone()["id"]
        ev_ac_svc = conn.execute(
            "SELECT id FROM service_catalogue WHERE name = 'AC System Check'"
        ).fetchone()["id"]
        rajesh_mech_id = conn.execute(
            "SELECT m.id FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.email = 'rajesh.mechanic@vsms.com'"
        ).fetchone()["id"]
        anita_mech_id = conn.execute(
            "SELECT m.id FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.email = 'anita.mechanic@vsms.com'"
        ).fetchone()["id"]
        conn.close()

        target_date = (date.today() + timedelta(days=5)).isoformat()
        self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ev4_id),
                "service_ids": [str(ev_batt_svc), str(ev_ac_svc)],
                "preferred_date": target_date,
                "issue_description": "EV battery & AC check",
            },
            form_page="/customer/book-service",
        )
        # Create a second booking on the SAME date to test conflict prevention
        self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ev4_id),
                "service_ids": [str(ev_batt_svc)],
                "preferred_date": target_date,
                "issue_description": "Second EV check same date",
            },
            form_page="/customer/book-service",
        )
        self.logout()

        conn = create_connection(self.db_path)
        new_bookings = conn.execute(
            "SELECT id FROM bookings WHERE preferred_date = ? ORDER BY id ASC",
            (target_date,),
        ).fetchall()
        b_one, b_two = new_bookings[0]["id"], new_bookings[1]["id"]
        conn.close()

        self.login("admin@vsms.com", "Admin@123")
        self._post(f"/admin/bookings/{b_one}/approve", form_page="/admin/bookings")
        self._post(f"/admin/bookings/{b_two}/approve", form_page="/admin/bookings")

        # 1. Add a partial-skill EV mechanic (has EV Battery ONLY, missing AC Service)
        self._post(
            "/admin/mechanics/add",
            {
                "full_name": "Partial Skill EV",
                "email": "partial.ev@vsms.com",
                "phone": "9845001122",
                "experience_years": "5",
                "availability_status": "Available",
                "category_ids": [str(ev4_cat_id)],
                "skills": ["EV Battery"],
                "password": "Password@1",
            },
            form_page="/admin/mechanics",
        )
        partial_otp = self._extract_last_otp("partial.ev@vsms.com")
        conn = create_connection(self.db_path)
        partial_mech_id = conn.execute(
            "SELECT m.id FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.email = 'partial.ev@vsms.com'"
        ).fetchone()["id"]
        conn.close()

        # Unverified mechanic must be blocked
        unver_assign = self._post(
            f"/admin/bookings/{b_one}/assign",
            {"mechanic_id": str(partial_mech_id)},
            form_page="/admin/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"not completed OTP verification", unver_assign.data)

        # Verify partial mechanic, then confirm incomplete skill match is STILL blocked
        self.logout()
        self._post(
            "/verify-otp",
            {"email": "partial.ev@vsms.com", "otp": partial_otp},
            form_page="/verify-otp",
        )
        self.login("admin@vsms.com", "Admin@123")

        partial_assign = self._post(
            f"/admin/bookings/{b_one}/assign",
            {"mechanic_id": str(partial_mech_id)},
            form_page="/admin/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"missing required skill(s): AC Service", partial_assign.data)

        # 2. Busy / wrong-category mechanic (Rajesh) must be blocked
        busy_assign = self._post(
            f"/admin/bookings/{b_one}/assign",
            {"mechanic_id": str(rajesh_mech_id)},
            form_page="/admin/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"currently Busy", busy_assign.data)

        # 3. Eligible mechanic (Anita) succeeds on b_one
        ok_assign = self._post(
            f"/admin/bookings/{b_one}/assign",
            {"mechanic_id": str(anita_mech_id)},
            form_page="/admin/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"Anita Deshmukh assigned", ok_assign.data)

        # 4. Conflicting same-date assignment for Anita on b_two must be blocked
        conflict_assign = self._post(
            f"/admin/bookings/{b_two}/assign",
            {"mechanic_id": str(anita_mech_id)},
            form_page="/admin/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"already assigned to another active job", conflict_assign.data)
        self.logout()

    def test_decimal_billing_dedup_notifications_upload_validation_and_prod_guard(self):
        from io import BytesIO
        from backend.services import create_notification

        # 1. Notification deduplication prevents duplicate inserts within 2 minutes
        conn = create_connection(self.db_path)
        cust_id = conn.execute("SELECT id FROM users WHERE email = 'priya@example.com'").fetchone()["id"]
        before_cnt = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ?", (cust_id,)).fetchone()[0]
        with self.app.app_context():
            create_notification(conn, cust_id, None, "Test Event", "Same message", send_mail=False)
            create_notification(conn, cust_id, None, "Test Event", "Same message", send_mail=False)
            conn.commit()
        after_cnt = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ?", (cust_id,)).fetchone()[0]
        conn.close()
        self.assertEqual(after_cnt - before_cnt, 1)

        # 2. Decimal billing with service + labour + additional + tax_rate on Booking #2 (Completed)
        self.login("admin@vsms.com", "Admin@123")
        conn = create_connection(self.db_path)
        b2_id = conn.execute("SELECT id FROM bookings WHERE status = 'Completed' LIMIT 1").fetchone()["id"]
        conn.close()

        bill_csrf = self._csrf_for("/admin/bills")
        bill_res = self._post(
            f"/admin/bookings/{b2_id}/generate-bill",
            {
                "service_charges": "3200.00",
                "labour_charges": "800.00",
                "additional_charges": "150.55",
                "tax_rate": "18",
                "bill_notes": "Exact Decimal billing check",
            },
            form_page="/admin/bills",
            follow_redirects=True,
        )
        # subtotal = 4150.55; 18% tax = 747.099 -> 747.10; total = 4897.65
        self.assertIn(b"4897.65", bill_res.data)
        self.assertIn(b"747.10", bill_res.data)

        # Duplicate bill generation for same booking prevented
        dup_bill = self.client.post(
            f"/admin/bookings/{b2_id}/generate-bill",
            data={"csrf_token": bill_csrf, "labour_charges": "100", "additional_charges": "0"},
            follow_redirects=True,
        )
        self.assertIn(b"Completed", dup_bill.data)

        # 3. Malicious fake-JPG upload rejected by magic-byte validator
        csrf = self._csrf_for("/admin/mechanics")
        bad_upload = self.client.post(
            "/admin/mechanics/add",
            data={
                "csrf_token": csrf,
                "full_name": "Fake Photo Mech",
                "email": "fakephoto@vsms.com",
                "phone": "9845003344",
                "password": "Password@1",
                "profile_photo": (BytesIO(b"not-actually-a-jpg-file"), "evil.jpg"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Profile photo must be JPG, PNG, or WEBP", bad_upload.data)
        self.logout()

        # 4. Production mode rejects weak default SECRET_KEY
        with self.assertRaises(RuntimeError):
            create_app(
                {
                    "IS_PRODUCTION": True,
                    "SECRET_KEY": "vsms-dev-secret-key-change-in-production",
                    "DATABASE_PATH": self.db_path,
                }
            )

    def test_real_smtp_delivery_paths_and_dotenv_loader(self):
        import smtplib
        from unittest.mock import MagicMock, patch
        from config import _load_dotenv_file

        # 1. Test .env parser
        dotenv_path = os.path.join(self.tmp_dir.name, ".env")
        with open(dotenv_path, "w", encoding="utf-8") as fh:
            fh.write("VSMS_TEST_DOTENV_KEY='loaded-from-dotenv'\n")
        _load_dotenv_file(dotenv_path)
        self.assertEqual(os.environ.pop("VSMS_TEST_DOTENV_KEY", None), "loaded-from-dotenv")

        # 2. Test STARTTLS SMTP delivery path (port 587)
        sent_messages = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=15):
                self.host = host
                self.port = port
                self.tls_started = False
                self.logged_in = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def ehlo(self):
                pass

            def starttls(self):
                self.tls_started = True

            def login(self, user, pwd):
                self.logged_in = (user, pwd)

            def send_message(self, msg):
                body_part = msg.get_body(preferencelist=("plain",))
                body_txt = body_part.get_content() if body_part else msg.as_string()
                sent_messages.append(
                    {"to": msg["To"], "subject": msg["Subject"], "body": body_txt, "tls": self.tls_started}
                )

        self.app.config["MAIL_SENDER"] = None
        self.app.config["SMTP_HOST"] = "smtp.gmail.com"
        self.app.config["SMTP_PORT"] = 587
        self.app.config["SMTP_USER"] = "noreply@autocare.local"
        self.app.config["SMTP_PASSWORD"] = "app-pass-1234"
        self.app.config["SMTP_FROM"] = "noreply@autocare.local"
        self.app.config["SMTP_USE_TLS"] = True
        self.app.config["SMTP_USE_SSL"] = False

        with patch("backend.email_service.smtplib.SMTP", FakeSMTP):
            reg = self._post(
                "/register",
                {
                    "full_name": "Real SMTP User",
                    "email": "realsmtp@example.com",
                    "phone": "9876543210",
                    "address": "Bengaluru",
                    "password": "Password@1",
                    "confirm_password": "Password@1",
                },
                form_page="/register",
                follow_redirects=True,
            )
            self.assertIn(b"6-digit verification OTP has been sent", reg.data)
            self.assertEqual(len(sent_messages), 1)
            self.assertTrue(sent_messages[0]["tls"])
            otp_match = re.search(r"\b(\d{6})\b", sent_messages[0]["body"])
            self.assertIsNotNone(otp_match)

            ver = self._post(
                "/verify-otp",
                {"email": "realsmtp@example.com", "otp": otp_match.group(1)},
                form_page="/verify-otp",
                follow_redirects=True,
            )
            self.assertIn(b"OTP verified! Your account is now active", ver.data)

        # 3. Test SMTPAuthenticationError handling returns honest error
        bad_smtp = MagicMock()
        bad_smtp.__enter__.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Bad credentials")
        with patch("backend.email_service.smtplib.SMTP", return_value=bad_smtp):
            fail_reg = self._post(
                "/register",
                {
                    "full_name": "Auth Fail",
                    "email": "authfail@example.com",
                    "phone": "9876543211",
                    "password": "Password@1",
                    "confirm_password": "Password@1",
                },
                form_page="/register",
                follow_redirects=True,
            )
            self.assertIn(b"SMTP authentication failed", fail_reg.data)

    def test_automatic_notification_read_on_open_and_authorization(self):
        """Opening the notification dropdown or page automatically marks only that customer's unread notifications read."""
        from backend.services import create_notification

        # Unauthenticated requests are blocked (with valid CSRF token from /login)
        csrf_anon = self._csrf_for("/login")
        anon_res = self.client.post(
            "/customer/api/notifications/mark-read",
            headers={"X-CSRFToken": csrf_anon},
            json={},
        )
        self.assertEqual(anon_res.status_code, 302)

        # Admin and Mechanic cannot call customer notification API
        self.login("admin@vsms.com", "Admin@123")
        csrf_admin = self._csrf_for("/admin/dashboard")
        admin_res = self.client.post(
            "/customer/api/notifications/mark-read",
            headers={"X-CSRFToken": csrf_admin},
            json={},
        )
        self.assertEqual(admin_res.status_code, 403)
        self.logout()

        # Seed distinct unread notifications for Priya and Arjun
        conn = create_connection(self.db_path)
        try:
            priya_id = conn.execute("SELECT id FROM users WHERE email = 'priya@example.com'").fetchone()["id"]
            arjun_id = conn.execute("SELECT id FROM users WHERE email = 'arjun@example.com'").fetchone()["id"]
            conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id IN (?, ?)", (priya_id, arjun_id))
            create_notification(conn, priya_id, None, "Priya Update 1", "Inspection started.", send_mail=False)
            create_notification(conn, priya_id, None, "Priya Update 2", "Service completed.", send_mail=False)
            create_notification(conn, arjun_id, None, "Arjun Private Update", "Your bill is ready.", send_mail=False)
            conn.commit()
            priya_unread_before = conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (priya_id,)
            ).fetchone()[0]
            arjun_unread_before = conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (arjun_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(priya_unread_before, 2)
        self.assertEqual(arjun_unread_before, 1)

        # Priya logs in and sees unread badge + CSRF meta + auto-read bell attributes across customer pages
        self.login("priya@example.com", "Cust@123")
        dash = self.client.get("/customer/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b'data-unread-count="2"', dash.data)
        self.assertIn(b'id="notifUnreadBadge"', dash.data)
        self.assertIn(b'id="sidebarNotifBadge"', dash.data)

        vehicles_page = self.client.get("/customer/vehicles")
        self.assertEqual(vehicles_page.status_code, 200)
        self.assertIn(b'data-unread-count="2"', vehicles_page.data)

        meta_match = re.search(rb'<meta name="csrf-token" content="([^"]+)"', vehicles_page.data)
        max_id_match = re.search(rb'data-max-notif-id="(\d+)"', vehicles_page.data)
        self.assertIsNotNone(meta_match)
        self.assertIsNotNone(max_id_match)
        csrf_priya = meta_match.group(1).decode("utf-8")
        max_id = int(max_id_match.group(1).decode("utf-8"))

        # Missing CSRF token is rejected
        no_csrf = self.client.post("/customer/api/notifications/mark-read", json={"max_id": max_id})
        self.assertEqual(no_csrf.status_code, 400)

        # Opening notification bell dropdown triggers automatic mark-read
        mark_res = self.client.post(
            "/customer/api/notifications/mark-read",
            headers={"X-CSRFToken": csrf_priya},
            json={"max_id": max_id},
        )
        self.assertEqual(mark_res.status_code, 200)
        payload = mark_res.get_json()
        self.assertEqual(payload["marked_count"], 2)
        self.assertEqual(payload["unread_count"], 0)

        # Second call performs zero duplicate updates
        second_res = self.client.post(
            "/customer/api/notifications/mark-read",
            headers={"X-CSRFToken": csrf_priya},
            json={"max_id": max_id},
        )
        self.assertEqual(second_res.status_code, 200)
        self.assertEqual(second_res.get_json()["marked_count"], 0)

        # Verify SQLite: Priya has 0 unread, Arjun still has 1 unread
        conn = create_connection(self.db_path)
        try:
            priya_unread_after = conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (priya_id,)
            ).fetchone()[0]
            arjun_unread_after = conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (arjun_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(priya_unread_after, 0)
        self.assertEqual(arjun_unread_after, 1)

        # Subsequent customer page load reflects 0 unread cleanly
        dash_after = self.client.get("/customer/dashboard")
        self.assertIn(b'data-unread-count="0"', dash_after.data)
        self.assertNotIn(b'id="notifUnreadBadge"', dash_after.data)
        self.assertIn(b"Notifications (0 unread)", dash_after.data)

        # New notification created AFTER panel was opened remains UNREAD until opened again
        conn = create_connection(self.db_path)
        try:
            create_notification(conn, priya_id, None, "Invoice Ready", "Your new bill is ready.", send_mail=False)
            conn.commit()
            unread_new = conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (priya_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(unread_new, 1)

        dash_new = self.client.get("/customer/dashboard")
        self.assertIn(b'data-unread-count="1"', dash_new.data)
        self.assertIn(b'id="notifUnreadBadge"', dash_new.data)

        # Opening /customer/notifications page directly auto-marks the new notification as READ
        notif_page = self.client.get("/customer/notifications")
        self.assertEqual(notif_page.status_code, 200)
        self.assertIn(b"Invoice Ready", notif_page.data)
        self.assertIn(b"Notifications (0 unread)", notif_page.data)
        self.assertNotIn(b'id="notifUnreadBadge"', notif_page.data)

        conn = create_connection(self.db_path)
        final_unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (priya_id,)
        ).fetchone()[0]
        conn.close()
        self.assertEqual(final_unread, 0)

    def test_preferred_mechanic_selection_eligibility_reasons_and_busy_release(self):
        """Test Booking #8 scenario (Without Gear + Belt Inspection), all 8 preference/assignment scenarios, and skill/category normalization."""
        from backend.services import evaluate_booking_mechanics, parse_skill_set

        # Verify skill normalization handles casing and extra whitespace cleanly
        norm_skills = parse_skill_set("  cvt  &  belt ,  Engine   Oil ")
        self.assertIn("cvt & belt", norm_skills)
        self.assertIn("engine oil", norm_skills)

        conn = create_connection(self.db_path)
        try:
            tw_ng_cat_id = conn.execute(
                "SELECT id FROM vehicle_categories WHERE display_name = 'Two Wheeler - Without Gear'"
            ).fetchone()["id"]
            belt_svc_id = conn.execute(
                "SELECT id FROM service_catalogue WHERE name = 'Belt Inspection'"
            ).fetchone()["id"]
            rajesh_id = conn.execute(
                "SELECT m.id FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.email = 'rajesh.mechanic@vsms.com'"
            ).fetchone()["id"]
            vikram_id = conn.execute(
                "SELECT m.id FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.email = 'vikram.mechanic@vsms.com'"
            ).fetchone()["id"]
            anita_id = conn.execute(
                "SELECT m.id FROM mechanics m JOIN users u ON m.user_id = u.id WHERE u.email = 'anita.mechanic@vsms.com'"
            ).fetchone()["id"]
            # Make an OTP-unverified mechanic who handles Two Wheeler - Without Gear and CVT & Belt
            unverified_cur = conn.execute(
                """
                INSERT INTO users (full_name, email, phone, address, password_hash, role, is_active, is_verified, must_change_password)
                VALUES ('Unverified Mech', 'unverified.mech@vsms.com', '9800001122', 'Workshop', 'hash', 'mechanic', 1, 0, 0)
                """
            )
            unverified_uid = unverified_cur.lastrowid
            unverified_mech_id = conn.execute(
                """
                INSERT INTO mechanics (user_id, specialization, experience_years, availability_status, profile_photo, skills)
                VALUES (?, 'Scooter CVT', 4, 'Available', '', 'CVT & Belt')
                """,
                (unverified_uid,),
            ).lastrowid
            conn.execute(
                "INSERT INTO mechanic_categories (mechanic_id, category_id) VALUES (?, ?)",
                (unverified_mech_id, tw_ng_cat_id),
            )
            conn.commit()
        finally:
            conn.close()

        # Customer registers TVS NTROQ 2018 (Two Wheeler - Without Gear)
        self.login("priya@example.com", "Cust@123")
        self._post(
            "/customer/vehicles/add",
            {
                "registration_number": "KA04JU2288",
                "brand": "TVS NTORQ",
                "model": "2018",
                "vehicle_type": "Two Wheeler",
                "category_id": str(tw_ng_cat_id),
                "fuel_type": "Petrol",
                "year": "2018",
            },
            form_page="/customer/vehicles",
        )
        conn = create_connection(self.db_path)
        ntorq_id = conn.execute(
            "SELECT id FROM vehicles WHERE registration_number = 'KA04JU2288'"
        ).fetchone()["id"]
        # Find Rajesh's currently active Booking #3 so we can complete it later and verify auto-release from Busy -> Available
        rajesh_active_booking = conn.execute(
            """
            SELECT b.id FROM bookings b
            JOIN assignments a ON a.booking_id = b.id
            WHERE a.mechanic_id = ? AND b.status IN ('Mechanic Assigned', 'In Progress')
            LIMIT 1
            """,
            (rajesh_id,),
        ).fetchone()["id"]
        conn.close()

        slot_busy = (date.today() + timedelta(days=2)).isoformat()
        slot_skill_missing = (date.today() + timedelta(days=3)).isoformat()
        slot_diff_cat = (date.today() + timedelta(days=4)).isoformat()
        slot_unverified = (date.today() + timedelta(days=5)).isoformat()
        slot_alt = (date.today() + timedelta(days=6)).isoformat()

        # Scenario 2: Customer selects Rajesh (who has CVT & Belt + Without Gear, currently Busy)
        r_busy = self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ntorq_id),
                "service_ids": [str(belt_svc_id)],
                "preferred_mechanic_id": str(rajesh_id),
                "preferred_date": slot_busy,
                "issue_description": "Scenario 2 - busy preferred",
            },
            form_page="/customer/book-service",
            follow_redirects=True,
        )
        self.assertIn(b"Preferred Mechanic", r_busy.data)
        self.assertIn(b"Rajesh Sharma", r_busy.data)
        self.assertIn(b"Awaiting Admin Assignment", r_busy.data)
        self.assertIn(b"Assignment Status: Pending", r_busy.data)

        # Scenario 3: Customer selects Vikram (handles Without Gear, missing CVT & Belt)
        self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ntorq_id),
                "service_ids": [str(belt_svc_id)],
                "preferred_mechanic_id": str(vikram_id),
                "preferred_date": slot_skill_missing,
                "issue_description": "Scenario 3 - missing skill preferred",
            },
            form_page="/customer/book-service",
        )

        # Scenario 4: Customer selects Anita (handles different categories, not Two Wheeler - Without Gear)
        self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ntorq_id),
                "service_ids": [str(belt_svc_id)],
                "preferred_mechanic_id": str(anita_id),
                "preferred_date": slot_diff_cat,
                "issue_description": "Scenario 4 - different category preferred",
            },
            form_page="/customer/book-service",
        )

        # Scenario 5: Customer selects OTP-unverified mechanic
        self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ntorq_id),
                "service_ids": [str(belt_svc_id)],
                "preferred_mechanic_id": str(unverified_mech_id),
                "preferred_date": slot_unverified,
                "issue_description": "Scenario 5 - unverified preferred",
            },
            form_page="/customer/book-service",
        )
        self.logout()

        # Look up the 4 newly created booking IDs
        conn = create_connection(self.db_path)
        try:
            rows = conn.execute(
                "SELECT id, preferred_date, preferred_mechanic_id FROM bookings WHERE vehicle_id = ? ORDER BY id ASC",
                (ntorq_id,),
            ).fetchall()
            self.assertEqual(len(rows), 4)
            b_busy_id, b_skill_id, b_cat_id, b_unver_id = [r["id"] for r in rows]
            self.assertEqual(rows[0]["preferred_mechanic_id"], rajesh_id)
            self.assertEqual(rows[1]["preferred_mechanic_id"], vikram_id)
            self.assertEqual(rows[2]["preferred_mechanic_id"], anita_id)
            self.assertEqual(rows[3]["preferred_mechanic_id"], unverified_mech_id)
        finally:
            conn.close()

        # Admin approves all 4 and checks exact diagnostics on /admin/bookings
        self.login("admin@vsms.com", "Admin@123")
        for bid in (b_busy_id, b_skill_id, b_cat_id, b_unver_id):
            self._post(f"/admin/bookings/{bid}/approve", form_page="/admin/bookings")

        admin_bookings_res = self.client.get("/admin/bookings")
        self.assertIn(b"Currently Busy", admin_bookings_res.data)
        self.assertIn(b"Missing required skill(s): CVT &amp; Belt", admin_bookings_res.data)
        self.assertIn(b"Does not handle Two Wheeler - Without Gear", admin_bookings_res.data)
        self.assertIn(b"Has not completed OTP verification", admin_bookings_res.data)

        # Assigning any of these unsuitable preferred mechanics must still fail on backend
        self.assertIn(
            b"currently Busy",
            self._post(f"/admin/bookings/{b_busy_id}/assign", {"mechanic_id": str(rajesh_id)}, form_page="/admin/bookings", follow_redirects=True).data,
        )
        self.assertIn(
            b"missing required skill(s): CVT &amp; Belt",
            self._post(f"/admin/bookings/{b_skill_id}/assign", {"mechanic_id": str(vikram_id)}, form_page="/admin/bookings", follow_redirects=True).data,
        )
        self.assertIn(
            b"does not handle this vehicle category",
            self._post(f"/admin/bookings/{b_cat_id}/assign", {"mechanic_id": str(anita_id)}, form_page="/admin/bookings", follow_redirects=True).data,
        )
        self.assertIn(
            b"not completed OTP verification",
            self._post(f"/admin/bookings/{b_unver_id}/assign", {"mechanic_id": str(unverified_mech_id)}, form_page="/admin/bookings", follow_redirects=True).data,
        )
        self.logout()

        # Complete Rajesh's only active job (Booking #3) -> his availability must auto-release from 'Busy' to 'Available'!
        self.login("rajesh.mechanic@vsms.com", "Mech@123")
        self._post(
            f"/mechanic/jobs/{rajesh_active_booking}/update",
            {"status": "Completed", "repair_notes": "All checks done."},
            form_page="/mechanic/jobs",
        )
        self.logout()

        conn = create_connection(self.db_path)
        try:
            rajesh_avail = conn.execute(
                "SELECT availability_status FROM mechanics WHERE id = ?", (rajesh_id,)
            ).fetchone()["availability_status"]
            self.assertEqual(rajesh_avail, "Available")
            b_busy_row = conn.execute(
                """
                SELECT b.*, v.category_id, v.vehicle_type FROM bookings b
                JOIN vehicles v ON b.vehicle_id = v.id WHERE b.id = ?
                """,
                (b_busy_id,),
            ).fetchone()
            ev_now = evaluate_booking_mechanics(conn, b_busy_row)
            self.assertTrue(any(m["id"] == rajesh_id and m["is_preferred"] for m in ev_now["eligible"]))
        finally:
            conn.close()

        # Scenario 1 & 6 & 8: Now Rajesh is Available & eligible; Admin sees him highlighted and assigns preferred mechanic Rajesh!
        self.login("admin@vsms.com", "Admin@123")
        admin_page_now = self.client.get("/admin/bookings")
        self.assertIn(b"Customer Preferred Mechanic:", admin_page_now.data)
        self.assertIn(b"Eligible &amp; Available", admin_page_now.data)

        assign_pref = self._post(
            f"/admin/bookings/{b_busy_id}/assign",
            {"mechanic_id": str(rajesh_id), "notes": "Assigned customer preferred mechanic Rajesh."},
            form_page="/admin/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"Rajesh Sharma assigned", assign_pref.data)

        # Scenario 7: Preferred mechanic was Vikram (missing CVT & Belt), so Admin assigns different eligible mechanic (Rajesh)
        assign_alt = self._post(
            f"/admin/bookings/{b_skill_id}/assign",
            {"mechanic_id": str(rajesh_id), "notes": "Assigned qualified CVT specialist Rajesh instead of Vikram."},
            form_page="/admin/bookings",
            follow_redirects=True,
        )
        self.assertIn(b"Rajesh Sharma assigned", assign_alt.data)
        self.logout()

        # Customer creates one fresh booking (Scenario 1) picking eligible Rajesh -> preference saved cleanly
        self.login("priya@example.com", "Cust@123")
        s1_res = self._post(
            "/customer/book-service",
            {
                "vehicle_id": str(ntorq_id),
                "service_ids": [str(belt_svc_id)],
                "preferred_mechanic_id": str(rajesh_id),
                "preferred_date": slot_alt,
                "issue_description": "Scenario 1 - eligible preferred",
            },
            form_page="/customer/book-service",
            follow_redirects=True,
        )
        self.assertNotIn(b"eligibility issue", s1_res.data)
        # Customer bookings page clearly shows both Preferred Mechanic, Assigned Mechanic, Assignment Status, and notification
        cust_bookings = self.client.get("/customer/bookings")
        self.assertIn(b"Preferred Mechanic", cust_bookings.data)
        self.assertIn(b"Rajesh Sharma", cust_bookings.data)
        self.assertIn(b"Assignment Status: Assigned", cust_bookings.data)
        self.assertIn(b"Assignment Status: Pending", cust_bookings.data)
        self.assertIn(b"Awaiting Admin Assignment", cust_bookings.data)

        notif_res = self.client.get("/customer/notifications")
        self.assertIn(b"Mechanic Assigned", notif_res.data)
        self.assertIn(b"Rajesh Sharma", notif_res.data)


if __name__ == "__main__":
    unittest.main()
