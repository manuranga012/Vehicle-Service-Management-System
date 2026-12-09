# Vehicle Service Management System (AutoCare VSMS)

## 1. Project Introduction

The **Vehicle Service Management System (VSMS)** is a full-stack, role-based web application developed for automobile service centers using **Python Flask, SQLite, HTML5, CSS3, and JavaScript**. It connects **Customers**, **Administrators**, and **Mechanics** through a unified login portal and manages every service request across a structured 6-stage workflow.

---

## 2. Key Features

- **Unified Role-Based Authentication & Security:**
  - Single login page (`/login`) routing Customers, Administrators, and Mechanics to their respective dashboards.
  - PBKDF2/scrypt password hashing (`Werkzeug`), HTTP-only `SameSite=Lax` sessions, and cryptographic CSRF protection on all `POST` forms.
  - Strict `@login_required` and `@role_required` access guards.
- **OTP Verification & OTP Password Recovery:**
  - 6-digit hashed OTP verification for both Customer self-registration (`/register`) and Admin-created Mechanics (`/admin/mechanics`).
  - OTP expiration (`VSMS_OTP_EXPIRY_MINUTES`, default 10 min), failed-attempt limits (`VSMS_OTP_MAX_ATTEMPTS`, default 5), single-use enforcement, and resend cooldown (`VSMS_OTP_RESEND_COOLDOWN`, default 60 sec).
  - Secure 2-step OTP-based password recovery (`/forgot-password` → `/reset-password`).
  - Safe **Sandbox OTP Mode** in local development when SMTP is unconfigured (automatically disabled when `VSMS_ENV=production`).
- **Accurate Vehicle Categories & Compatible Service Catalogue:**
  - Supports **Two Wheeler** (*With Gear*, *Without Gear*), **Four Wheeler**, and **Electric Vehicle (EV)** (*Electric Two Wheeler*, *Electric Four Wheeler*) with fuel types.
  - Dynamic frontend filtering and strict backend validation preventing incompatible vehicle-service bookings.
- **Strict Mechanic Skill Matching, Preference Handling & Conflict-Free Assignment:**
  - Matches mechanics only when they are active, OTP-verified, `Available` (not `Busy` or `On Leave`), handle the vehicle's category, possess **ALL** normalized required skill tags for all selected services, and have no conflicting active job on the same preferred date.
  - Preserves customer-selected `preferred_mechanic_id`, clearly displays Preferred Mechanic vs. Assigned Mechanic and `Pending`/`Assigned` status, highlights eligible preferred mechanics in the Admin panel, explains exact ineligibility reasons (Busy/On Leave, missing skills, incompatible vehicle category, pending OTP, or schedule conflict), and auto-releases `Busy` mechanics back to `Available` when their last active job completes.
- **Customer Notifications, Decimal Billing & Feedback:**
  - Deduplicated in-app SQLite notifications (plus optional SMTP email alerts) for every workflow event, with automatic read-on-open bell dropdown and `/customer/notifications` panel syncing.
  - Exact `Decimal` billing (`ROUND_HALF_UP`) supporting service charges, labour charges, additional/parts charges, and optional tax percentage, with Print / Save as PDF invoices.
  - Post-completion 1–5 star ratings and comments per booking (preventing pre-completion or duplicate feedback).

---

## 3. Technologies Used

- **Frontend:** HTML5, CSS3, Vanilla JavaScript
- **Backend:** Python 3 with Flask (`Flask`, `Werkzeug`), standard-library `smtplib`, `decimal.Decimal`
- **Database:** SQLite (`sqlite3` with `PRAGMA foreign_keys = ON`)
- **Recommended Code Editor:** Visual Studio Code
- **Recommended Browser:** Google Chrome

---

## 4. Project Folder Structure

```text
Vehicle-Service-Management-System/
├── app.py                     # Flask app factory, security headers, CSRF & notification hooks
├── config.py                  # Environment & .env configuration (prod/dev, OTP, SMTP)
├── .env.example               # Template environment configuration (no real secrets)
├── requirements.txt           # Required Python packages
├── README.md                  # Setup, configuration, running, and testing guide
├── PROJECT_HANDOVER.md        # Detailed technical handover document
├── backend/
│   ├── __init__.py
│   ├── auth.py                # Password hashing, session loading, role decorators
│   ├── security.py            # CSRF protection, hashed 6-digit OTPs, resend cooldown
│   ├── email_service.py       # SMTP email sender (TLS/SSL) + dev Sandbox OTP handler
│   ├── services.py            # Deduplicated notifications, compatibility, strict mechanic matching
│   ├── validators.py          # 10-digit phone, Decimal currency, date & input validators
│   └── routes/
│       ├── __init__.py
│       ├── main_routes.py     # Home, login, register+OTP, verify-otp, OTP password reset, bills
│       ├── customer_routes.py # Dashboard, vehicles, dynamic booking API, notifications, feedback
│       ├── admin_routes.py    # Admin dashboard, catalogue, categories, mechanics, assignment, billing
│       └── mechanic_routes.py # Mechanic dashboard, assigned jobs, progress updates, ratings
├── database/
│   ├── __init__.py
│   ├── db.py                  # Per-request SQLite connection with foreign keys ON
│   ├── schema.sql             # 13-table normalized SQLite schema
│   └── init_db.py             # Safe non-destructive schema migration & sample data seeder
├── static/
│   ├── css/                   # style.css, dashboard.css
│   ├── js/                    # main.js (10-digit phone + loading state), dashboard.js
│   ├── images/                # autocare-logo.png, hero-garage.jpg, login-bg.jpg, service-bay.jpg
│   └── uploads/mechanics/     # Validated uploaded mechanic profile photos
├── templates/
│   ├── base.html              # Public layout
│   ├── dashboard_base.html    # Authenticated sidebar dashboard + notification bell
│   ├── _macros.html           # Reusable status badges & 6-step workflow stepper
│   ├── index.html             # Home page
│   ├── auth/                  # login, register, verify_otp, forgot_password, reset_password, change_password
│   ├── customer/              # dashboard, profile, vehicles, book_service, bookings, notifications, bill_view
│   ├── admin/                 # dashboard, customers, vehicles, bookings, mechanics, services, categories, feedback, notifications, bills
│   ├── mechanic/              # dashboard, jobs, completed
│   └── errors/                # 403.html, 404.html
└── tests/
    └── test_vsms.py           # Comprehensive automated integration test suite
```

---

## 5. Installation & Virtual Environment Setup (Windows)

1. **Open PowerShell in the project directory:**
   ```powershell
   cd Vehicle-Service-Management-System
   ```

2. **Create and activate a virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. **Install dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```
   (`Flask>=3.0.0,<4.0.0`, `Werkzeug>=3.0.0,<4.0.0`)

4. **Initialize or safely migrate the SQLite database:**
   ```powershell
   python database/init_db.py
   ```
   *(Running without `--reset` safely upgrades any existing `database/vsms.db` while preserving all existing records. To wipe and re-seed fresh demo data, run `python database/init_db.py --reset`.)*

---

## 6. Environment & SMTP Configuration

1. Copy `.env.example` to `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Configure variables in `.env` (or OS environment variables):

| Variable | Description | Default / Example |
| --- | --- | --- |
| `VSMS_ENV` | `development` or `production` (disables debug & sandbox OTP in prod) | `development` |
| `VSMS_DEBUG` | Enable Flask debug reloader in development | `false` |
| `VSMS_SECRET_KEY` | Strong random Flask session & CSRF secret (required in production) | `replace-with-random-secret` |
| `VSMS_SMTP_HOST` | SMTP hostname | `smtp.gmail.com` |
| `VSMS_SMTP_PORT` | `587` (STARTTLS) or `465` (auto `SMTP_SSL`) | `587` |
| `VSMS_SMTP_USER` | SMTP login email | `your-email@gmail.com` |
| `VSMS_SMTP_PASSWORD` | SMTP password or 16-char Gmail App Password | `xxxx-xxxx-xxxx-xxxx` |
| `VSMS_SMTP_FROM` | Optional sender email (defaults to `VSMS_SMTP_USER`) | `your-email@gmail.com` |
| `VSMS_OTP_EXPIRY_MINUTES` | OTP validity window (minutes) | `10` |
| `VSMS_OTP_MAX_ATTEMPTS` | Failed OTP attempt limit | `5` |
| `VSMS_OTP_RESEND_COOLDOWN` | Minimum seconds between OTP resend requests | `60` |
| `VSMS_OTP_SANDBOX` | `auto` (Sandbox OTP when SMTP unset in dev), `true`, or `false` | `auto` |

> **Note:** In development (`VSMS_OTP_SANDBOX=auto`), if SMTP credentials are not set, registration and password recovery show a **Sandbox OTP Verification Mode** box on screen. Once real SMTP credentials are set (or `VSMS_ENV=production`), OTPs are sent strictly via email and delivery failures are reported explicitly without faking success.

---

## 7. Running the Application

```powershell
.\.venv\Scripts\Activate.ps1
python app.py
```

Open **Google Chrome** at **http://127.0.0.1:5000**.

---

## 8. Default Administrator & Demo Credentials

- **Administrator:** `admin@vsms.com` / `Admin@123` *(redirects to `/admin/dashboard`; change via `/change-password`)*
- **Verified Mechanics:**
  - `rajesh.mechanic@vsms.com` / `Mech@123`
  - `vikram.mechanic@vsms.com` / `Mech@123`
  - `anita.mechanic@vsms.com` / `Mech@123`
- **Verified Customers:**
  - `arjun@example.com` / `Cust@123`
  - `priya@example.com` / `Cust@123`
  - `rohan@example.com` / `Cust@123`

---

## 9. Running Automated Tests

Tests always use an isolated temporary SQLite database (`tempfile.TemporaryDirectory`) and never modify `database/vsms.db`:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

To verify Python syntax compilation and SQL schema integrity:

```powershell
.\.venv\Scripts\python.exe -m compileall app.py config.py backend database tests
```

---

## 10. Troubleshooting

- **OTP email fails with `SMTPAuthenticationError`:** For Gmail, enable 2-Step Verification and generate a 16-character **App Password** for `VSMS_SMTP_PASSWORD` instead of your regular account password.
- **`Please wait X second(s) before requesting another OTP`:** Expected cooldown protection (`VSMS_OTP_RESEND_COOLDOWN=60`) preventing OTP spam.
- **No eligible mechanic shown during booking assignment:** Ensure at least one active, OTP-verified mechanic has `availability_status = 'Available'`, handles that vehicle's category, possesses **all** required service skill tags, and has no conflicting active job on the same `preferred_date`.
- **CSRF `400 Bad Request`:** Refresh the page so a fresh session `csrf_token` is loaded in the form.
