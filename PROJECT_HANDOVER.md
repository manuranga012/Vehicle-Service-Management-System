# PROJECT HANDOVER — Vehicle Service Management System

## 1. What the Project Is

**Vehicle Service Management System (AutoCare VSMS)** is a full-stack Python Flask + SQLite web application for automobile service centers supporting Customers, Administrators, and Mechanics across registration, OTP verification, vehicle management, compatible service booking, skill-matched mechanic assignment, live notifications, itemized Decimal billing, and customer feedback.

---

## 2. What Has Been Developed So Far (v3.0 Audit & Hardening)

All core modules plus the v2.0 features and v3.0 security/integrity hardening have been implemented and verified while preserving all pre-existing data in `database/vsms.db`:

- **Strict Mechanic Assignment, Preference Tracking & Auto-Release (`backend/services.py`, `backend/routes/admin_routes.py`, `backend/routes/customer_routes.py`, `backend/routes/mechanic_routes.py`):**
  - Enforces normalized skill/whitespace comparison, active status, OTP verification, `Available` availability (rejects `Busy` and `On Leave`), vehicle category compatibility (distinguishing *With Gear* vs *Without Gear*), **100% skill coverage across all selected services**, and **same-date conflict prevention**.
  - Preserves `preferred_mechanic_id` on bookings, displays exact per-mechanic eligibility diagnostics (or highlights eligible preferred mechanics) for Admin assignment, clearly separates `Preferred Mechanic` vs `Assigned Mechanic` (`Awaiting Admin Assignment`, `Pending`/`Assigned` badge) on Customer & Admin views, and automatically resets `Busy` mechanics to `Available` when they complete their last active job (plus startup reconciliation in `database/init_db.py`).
- **OTP Verification & Resend Cooldown (`backend/security.py`, `backend/email_service.py`):**
  - Secure 6-digit hashed OTPs (`otp_verifications`), 10-minute expiration, 5-attempt limit, single-use enforcement, and 60-second resend cooldown (`check_resend_cooldown`).
  - Supports environment-configured SMTP (`STARTTLS` / `SMTP_SSL`) and a dev-only Sandbox OTP mode automatically disabled in `production`.
- **OTP-Based Password Recovery (`backend/routes/main_routes.py`, `templates/auth/forgot_password.html`, `templates/auth/reset_password.html`):**
  - Replaced email+phone recovery with a 2-step 6-digit email OTP recovery flow (`/forgot-password` → `/reset-password`) enforcing expiry, attempt limits, and cooldowns.
- **Exact Decimal Billing & Tax Support (`backend/validators.py`, `backend/routes/admin_routes.py`):**
  - Uses `decimal.Decimal` (`ROUND_HALF_UP`) for `service_charges`, `labour_charges`, `additional_charges`, `tax_rate`, `tax_amount`, and `total_amount`, displaying itemized selected services on invoices.
- **Deduplicated Customer Notifications (`backend/services.py`):**
  - Records in-app SQLite notifications for Booking Requested, Approved, Rejected, Mechanic Assigned, Service Started, Progress Updated, Completed, and Bill Generated, preventing duplicate notifications within short windows.
- **Security Hardening (`app.py`, `config.py`, `backend/routes/admin_routes.py`):**
  - Session CSRF tokens on all `POST` forms, binary image magic-byte + 2 MB upload validation for mechanic photos, HTTP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), strict 10-digit (`0–9`) phone validation on frontend JS and backend, and `DEBUG=False` in production.
- **Documentation Clean-up:** Resolved Git merge conflict markers in `README.md`.

---

## 3. Technologies Used

- **Frontend:** HTML5, CSS3, Vanilla JavaScript
- **Backend:** Python 3.13, Flask (`3.x`), Werkzeug, `smtplib`, `decimal.Decimal`
- **Database:** SQLite (`sqlite3` with `PRAGMA foreign_keys = ON`)

---

## 4. Database Tables and Relationships

1. **`users`** — `id`, `full_name`, `email` UNIQUE, `phone`, `address`, `password_hash`, `role`, `is_active`, `is_verified`, `must_change_password`.
2. **`otp_verifications`** — `user_id` FK → `users.id`, `purpose` IN (`customer_registration`, `mechanic_registration`, `password_reset`), `otp_hash`, `expires_at`, `attempts`, `max_attempts`, `is_used`.
3. **`vehicle_categories`**, **`vehicles`** — Categorized customer vehicles (`Two Wheeler - With Gear`, `Two Wheeler - Without Gear`, `Four Wheeler`, `Electric Two Wheeler`, `Electric Four Wheeler`).
4. **`service_catalogue`**, **`service_vehicle_compatibility`** — Admin-configurable services mapped to compatible vehicle categories.
5. **`mechanics`**, **`mechanic_categories`** — Mechanic experience, validated profile photo, availability (`Available`, `Busy`, `On Leave`), skills, and handled categories.
6. **`bookings`**, **`booking_services`**, **`assignments`**, **`service_updates`** — Workflow state, multi-service selections, mechanic assignment, and repair log.
7. **`bills`** — Itemized `service_charges`, `labour_charges`, `additional_charges`, `tax_rate`, `tax_amount`, `total_amount`.
8. **`notifications`**, **`feedback`** — Customer alerts and 1–5 star ratings (`UNIQUE(booking_id)`).

---

## 5. How to Run & Test on Windows

```powershell
.\.venv\Scripts\Activate.ps1
python database/init_db.py
python app.py
```

Run automated tests (isolated temporary DB):
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 6. Default Login Credentials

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

## 7. Known Limitations / Future Scope

- External SMTP delivery requires setting real `VSMS_SMTP_*` credentials in `.env`.
- Online payment gateway checkout, SMS/WhatsApp integration, spare-parts inventory deduction, and pickup/drop-off scheduling remain future enhancements outside current scope.
