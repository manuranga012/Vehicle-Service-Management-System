# PROJECT HANDOVER — Vehicle Service Management System

## 1. What the Project Is

**Vehicle Service Management System (AutoCare VSMS)** is a full-stack Flask + SQLite web application for automobile service centers. It supports Customers, Administrators, and Mechanics through a unified login system, OTP-verified onboarding, vehicle-compatible service booking, skill-matched mechanic assignment, real-time notifications, billing with PDF printing, and customer feedback & ratings.

---

## 2. What Has Been Developed So Far (v2.0 Upgrade)

All core v1.0 modules plus the complete v2.0 upgrade have been implemented, safely migrated on the existing SQLite database (preserving all pre-existing user, vehicle, booking, and billing records), and verified end-to-end:

- **OTP Verification (Customer & Mechanic):** Secure 6-digit OTP generation, Werkzeug password-hash storage (`otp_verifications`), expiration window, attempt limits, resend OTP, and environment-variable SMTP delivery (`backend/email_service.py`). Unverified accounts cannot log in, and SMTP failures are reported honestly without faking delivery.
- **Customer Notifications:** In-app SQLite notifications (`notifications`) + optional SMTP email alerts triggered on booking submission, approval/rejection, mechanic assignment, work start, completion, and bill generation, complete with a topbar notification bell, unread counter, and mark-as-read controls.
- **Customer Feedback & Ratings:** 1–5 star ratings (overall, service quality, mechanic behaviour, work completion satisfaction) and comments available only for a customer's own completed bookings, with duplicate-submission protection and automatic mechanic average rating aggregation.
- **Accurate Vehicle Categories & Dynamic Service Catalogue:** Normalized `vehicle_categories`, `service_catalogue`, and `service_vehicle_compatibility` tables enforcing strict compatibility rules (e.g., no ICE services for EVs, no gear/chain services for gearless two-wheelers) in both dynamic JS UI and Flask backend validation.
- **Mechanic Experience & Skill Matching:** Mechanics store optional profile photos, years of experience, vehicle categories handled (`mechanic_categories`), technical skills, completed job counts, and average ratings. Suitable mechanics are matched and sorted by availability, skill match, experience, and rating; unsuitable mechanics are excluded.
- **Admin Management Extensions:** Admin sections for Customer & Mechanic OTP verification status, Service Catalogue CRUD & compatibility rules, Vehicle Category management, Customer Feedback & Mechanic Performance ratings, and Notifications Log.
- **CSRF Protection:** Session-backed cryptographic CSRF token verification (`backend/security.py`) applied to all state-changing `POST` forms across all templates.

---

## 3. Technologies Used

- **Frontend:** HTML5, CSS3, Vanilla JavaScript
- **Backend:** Python 3.13, Flask (`3.x`), Werkzeug, Python `smtplib`
- **Database:** SQLite (`sqlite3` with `PRAGMA foreign_keys = ON`)

---

## 4. Project Folder Structure

- `app.py` — Flask app factory, CSRF `before_request`, notification & CSRF context processor, error handlers.
- `config.py` — Environment-variable configuration for Flask secret key, SQLite path, OTP limits, and SMTP credentials.
- `backend/security.py` — CSRF token generation/validation and secure hashed OTP creation/verification.
- `backend/email_service.py` — SMTP email delivery for OTPs and optional booking-status notifications.
- `backend/services.py` — In-app notification creation, vehicle-service compatibility checks, and mechanic skill matching.
- `backend/auth.py` — Password hashing, session loading, `@login_required`, `@role_required`.
- `backend/validators.py` — Input validation and domain constants.
- `backend/routes/` — `main_routes.py`, `customer_routes.py`, `admin_routes.py`, `mechanic_routes.py`.
- `database/` — `schema.sql`, `db.py`, `init_db.py` (idempotent safe migration & seeding).
- `templates/` & `static/` — Responsive UI templates, stylesheets, JS, local images, and `static/uploads/mechanics/`.
- `tests/test_vsms.py` — Automated integration test suite.

---

## 5. Database Tables and Relationships

1. **`users`** — Accounts (`id`, `full_name`, `email`, `phone`, `address`, `password_hash`, `role`, `is_active`, `is_verified`, `must_change_password`).
2. **`otp_verifications`** — Hashed OTPs (`user_id` FK &rarr; `users.id`, `purpose`, `otp_hash`, `expires_at`, `attempts`, `max_attempts`, `is_used`).
3. **`vehicle_categories`** — `vehicle_type`, `subcategory`, `display_name`, `is_active`.
4. **`vehicles`** — `user_id` FK &rarr; `users.id`, `category_id` FK &rarr; `vehicle_categories.id`, `fuel_type`, `registration_number`, `brand`, `model`, `year`.
5. **`service_catalogue`** — `name`, `description`, `skill_tag`, `estimated_price`, `is_active`.
6. **`service_vehicle_compatibility`** — `(service_id, category_id)` composite PK.
7. **`mechanics`** — `user_id` FK &rarr; `users.id`, `specialization`, `experience_years`, `availability_status`, `profile_photo`, `skills`.
8. **`mechanic_categories`** — `(mechanic_id, category_id)` composite PK.
9. **`bookings`** — `customer_id`, `vehicle_id`, `preferred_mechanic_id`, `service_type`, `preferred_date`, `status`.
10. **`booking_services`** — `(booking_id, service_id)` composite PK.
11. **`assignments`**, **`service_updates`**, **`bills`** — Mechanic assignments, repair note logs, and invoices.
12. **`notifications`** — `user_id` FK &rarr; `users.id`, `booking_id` FK &rarr; `bookings.id`, `title`, `message`, `is_read`, `created_at`.
13. **`feedback`** — `booking_id` UNIQUE FK &rarr; `bookings.id`, `customer_id`, `mechanic_id`, `overall_rating`, `service_quality`, `mechanic_behaviour`, `work_satisfaction`, `comments`.

---

## 6. Completed Modules

- Common Authentication, Role Routing & CSRF Protection
- Customer & Mechanic 6-Digit Email OTP Verification
- Customer Module (Profile, Categorized Vehicles, Dynamic Compatible Booking, Skill-Matched Mechanic Preview, Notifications Bell, Feedback & Ratings, Printable PDF Bills)
- Admin Module (Dashboard, Bookings & Qualified Assignment, Manage Mechanics + Skills + OTP, Service Catalogue, Vehicle Categories, Customer Management, Feedback & Mechanic Performance, Notifications Log, Billing)
- Mechanic Module (Dashboard with Ratings & Skills, Assigned Jobs Workbench, Status Updates + Customer Notifications, Completed History)

---

## 7. Features Still Pending (Future Scope)

- Online payment gateway integration (UPI / Card checkout).
- Automated SMS gateway alerts (e.g., Twilio / MSG91) alongside email.
- Spare-parts inventory stock management and part-level billing deduction.
- Vehicle pickup and drop-off scheduling.

---

## 8. How to Run the Application

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python database/init_db.py
# Configure SMTP env vars if testing live OTP emails (see README.md)
python app.py
```

Open `http://127.0.0.1:5000` in Google Chrome.

---

## 9. Default Login Credentials

| Role | Email | Password | Notes |
| --- | --- | --- | --- |
| **Administrator** | `admin@vsms.com` | `Admin@123` | Redirects to `/admin/dashboard` |
| **Mechanic 1** | `rajesh.mechanic@vsms.com` | `Mech@123` | Verified; ICE Four/Two Wheeler |
| **Mechanic 2** | `vikram.mechanic@vsms.com` | `Mech@123` | Verified; Brakes/Alignment |
| **Mechanic 3** | `anita.mechanic@vsms.com` | `Mech@123` | Verified; EV & AC Specialist |
| **Customer 1** | `arjun@example.com` | `Cust@123` | Verified sample customer |
| **Customer 2** | `priya@example.com` | `Cust@123` | Verified sample customer |
| **Customer 3** | `rohan@example.com` | `Cust@123` | Verified sample customer |

---

## 10. Known Errors or Limitations

1. **OTP Delivery Modes (Sandbox + Live SMTP):** By default (`VSMS_OTP_SANDBOX=auto`), when SMTP credentials are not configured in `.env` / OS environment variables, registration uses **Sandbox OTP Verification Mode** (displaying the 6-digit demo OTP on `/verify-otp` while still enforcing hashed storage, expiry, and attempt limits). When `VSMS_SMTP_HOST`, `VSMS_SMTP_USER`, and `VSMS_SMTP_PASSWORD` are configured (or `VSMS_OTP_SANDBOX=false`), OTPs are sent via SMTP and failures are reported explicitly without faking delivery.
2. **Strict 10-Digit Phone Validation:** Customer and Mechanic forms enforce exact 10-digit (`0-9`) phone numbers on both frontend JS (`static/js/main.js`) and backend (`backend/validators.py`).
3. **AUTOCARE Branding:** Replaced the placeholder `VS` badge across all pages, dashboards, invoices, and favicon with transparent `static/images/autocare-logo.png`.
4. **Development Server:** `app.py` uses Flask's built-in development server (`debug=True`). For production deployment, run with a WSGI server (Waitress/Gunicorn) and set `VSMS_SECRET_KEY`.
5. **Forgot Password Flow:** `/forgot-password` currently verifies registered email and phone number locally rather than sending an email OTP.

---

## 11. Exact Next Steps to Continue Development

1. Set up a Gmail App Password or Mailtrap SMTP account in `VSMS_SMTP_*` environment variables for live OTP email testing.
2. Extend `/forgot-password` to reuse `create_otp_record` and `send_otp_email` when SMTP is configured.
3. Add spare-parts inventory management and online payment integration if moving beyond college mini-project scope.
