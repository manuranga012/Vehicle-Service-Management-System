<<<<<<< HEAD
# Vehicle Service Management System (AutoCare VSMS)

## 1. Project Introduction

The **Vehicle Service Management System (VSMS)** is a full-stack, role-based web application developed for automobile service centers to digitize and streamline workshop operations. It connects **Customers**, **Administrators**, and **Mechanics** through a unified login portal and tracks every vehicle service request across a structured 6-stage workflow using a relational SQLite database.

---

## 2. Project Objectives

- Replace manual service-center registers with a centralized, CSRF-protected web application.
- Enforce **6-digit email OTP verification** for both Customers (self-registration) and Mechanics (created by Admin) before account activation.
- Provide **accurate vehicle categories & subcategories** (Two Wheeler With/Without Gear, Four Wheeler, Electric Two Wheeler, Electric Four Wheeler) with a **dynamic vehicle-compatible service catalogue**.
- Match qualified mechanics automatically based on **vehicle category, technical skills, years of experience, and customer ratings**.
- Deliver **in-app (and optional SMTP email) notifications** for every booking milestone, plus a **Customer Feedback & Rating** module after service completion.

---

## 3. Technology Stack

- **Frontend:** HTML5, CSS3, JavaScript
- **Backend:** Python 3 with Flask (`Flask`, `Werkzeug`), standard-library `smtplib` for SMTP email, session-based CSRF protection
- **Database:** SQLite (`sqlite3` with `PRAGMA foreign_keys = ON`)
- **Recommended Code Editor:** Visual Studio Code
- **Recommended Browser:** Google Chrome (supports Print / Save as PDF billing)

---

## 4. Project Folder Structure

```text
Vehicle-Service-Management-System/
├── app.py                     # Flask application factory, CSRF & notification hooks
├── config.py                  # Environment-driven Flask, OTP, and SMTP configuration
├── requirements.txt           # Required Python packages
├── README.md                  # Setup, SMTP/OTP config, usage, and testing guide
├── PROJECT_HANDOVER.md        # Detailed technical handover document
├── backend/
│   ├── __init__.py
│   ├── auth.py                # Password hashing, session loading, role decorators
│   ├── security.py            # CSRF token validation & hashed 6-digit OTP management
│   ├── email_service.py       # SMTP email sender for OTP & booking notifications
│   ├── services.py            # Notifications, service compatibility, mechanic skill matching
│   ├── validators.py          # Input validators & domain constants
│   └── routes/
│       ├── __init__.py
│       ├── main_routes.py     # Home, login, register+OTP, verify-otp, resend-otp, bills
│       ├── customer_routes.py # Dashboard, vehicles, dynamic booking API, notifications, feedback
│       ├── admin_routes.py    # Admin dashboard, OTP status, catalogue, categories, mechanics, feedback, billing
│       └── mechanic_routes.py # Mechanic dashboard, assigned jobs, status updates, ratings
├── database/
│   ├── __init__.py
│   ├── db.py                  # Per-request SQLite connection with foreign keys ON
│   ├── schema.sql             # 13-table normalized SQLite schema
│   └── init_db.py             # Idempotent schema migration & sample seed data script
├── static/
│   ├── css/                   # style.css, dashboard.css
│   ├── js/                    # main.js, dashboard.js
│   ├── images/                # autocare-logo.png, hero-garage.jpg, login-bg.jpg, service-bay.jpg
│   └── uploads/mechanics/     # Optional uploaded mechanic profile photos
├── templates/
│   ├── base.html              # Public layout
│   ├── dashboard_base.html    # Authenticated sidebar dashboard + Customer notification bell
│   ├── _macros.html           # Reusable status badges & 6-step workflow stepper
│   ├── index.html             # Home page
│   ├── auth/                  # login, register, verify_otp, forgot_password, change_password
│   ├── customer/              # dashboard, profile, vehicles, book_service, bookings, notifications, bill_view
│   ├── admin/                 # dashboard, customers, vehicles, bookings, mechanics, services, categories, feedback, notifications, bills
│   ├── mechanic/              # dashboard, jobs, completed
│   └── errors/                # 403.html, 404.html
└── tests/
    └── test_vsms.py           # End-to-end automated integration test suite
```

---

## 5. Required Python Packages

Listed in `requirements.txt`:

- `Flask>=3.0.0,<4.0.0`
- `Werkzeug>=3.0.0,<4.0.0`

*(Email delivery uses Python's built-in `smtplib` and `email.message.EmailMessage`.)*

---

## 6. Installation & Setup Instructions

1. **Open the project folder** in Visual Studio Code or a terminal:
   ```bash
   cd Vehicle-Service-Management-System
   ```

2. **Create and activate a Python virtual environment**:
   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - **macOS / Linux:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Initialize or safely migrate the SQLite database**:
   ```bash
   python database/init_db.py
   ```
   *(Running without `--reset` safely migrates any existing `database/vsms.db` while preserving all existing records. To wipe and re-seed fresh demo data, run `python database/init_db.py --reset`.)*

---

## 7. SMTP & OTP Environment Configuration

OTP verification emails (and optional booking-status email alerts) use **environment variables**. Never hardcode SMTP passwords or secret keys in source code.

| Variable | Description | Example |
| --- | --- | --- |
| `VSMS_SECRET_KEY` | Flask session & CSRF signing key | `replace-with-random-secret` |
| `VSMS_SMTP_HOST` | SMTP server hostname | `smtp.gmail.com` |
| `VSMS_SMTP_PORT` | SMTP port (`587` TLS or `465` SSL) | `587` |
| `VSMS_SMTP_USER` | SMTP login email / username | `your-email@gmail.com` |
| `VSMS_SMTP_PASSWORD` | SMTP password or App Password | `xxxx-xxxx-xxxx-xxxx` |
| `VSMS_SMTP_FROM` | Optional sender address (defaults to `VSMS_SMTP_USER`) | `your-email@gmail.com` |
| `VSMS_SMTP_USE_TLS` | Enable STARTTLS (`true` / `false`) | `true` |
| `VSMS_SMTP_USE_SSL` | Enable implicit SSL (`true` / `false`) | `false` |
| `VSMS_OTP_EXPIRY_MINUTES` | OTP validity window in minutes (default `10`) | `10` |
| `VSMS_OTP_MAX_ATTEMPTS` | Failed verification attempt limit (default `5`) | `5` |
| `VSMS_OTP_SANDBOX` | `auto` (default: Sandbox OTP when SMTP unset), `true`, or `false` | `auto` |

### Option A: Using a `.env` File (Recommended)

1. Copy `.env.example` to `.env` in the project root:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Edit `.env` and enter your real SMTP credentials (for Gmail, enable 2-Step Verification and generate a 16-character **App Password**).
3. `config.py` automatically loads `.env` when `python app.py` starts. (`.env` is excluded by `.gitignore` and never included in ZIP backups.)

### Option B: Setting Environment Variables in Windows PowerShell

```powershell
$env:VSMS_SECRET_KEY="your-strong-random-secret"
$env:VSMS_SMTP_HOST="smtp.gmail.com"
$env:VSMS_SMTP_PORT="587"
$env:VSMS_SMTP_USER="your-account@gmail.com"
$env:VSMS_SMTP_PASSWORD="your-gmail-app-password"
$env:VSMS_SMTP_USE_TLS="true"
python app.py
```

*(Port `465` automatically enables `SMTP_SSL`, and port `587` uses `STARTTLS`.)*

> **Sandbox vs Live SMTP Behavior:** By default (`VSMS_OTP_SANDBOX=auto`), when SMTP credentials are not configured, registration switches to **Sandbox OTP Verification Mode** and displays the 6-digit demo OTP directly on the `/verify-otp` screen (still hashed in SQLite, with 10-minute expiry and 5-attempt limits). Once SMTP credentials are configured (or if `VSMS_OTP_SANDBOX=false`), OTPs are sent exclusively via email and delivery failures are reported honestly on screen.

---

## 7B. Validation Rules (Phone Numbers & Security)

- **Phone Number Input:** Both frontend JavaScript and Flask backend (`validate_phone`) enforce **digits only (`0–9`)** and **exact 10-digit length** (`maxlength="10"`, `inputmode="numeric"`). Letters, spaces, symbols, and paste overflow beyond 10 digits are blocked.
- **Branding:** Custom transparent **AUTOCARE** automotive emblem (`static/images/autocare-logo.png`) used across the public navbar, auth pages, all three dashboards, invoices, and browser favicon.

---

## 8. Database Information

The SQLite database (`database/vsms.db`) enforces `PRAGMA foreign_keys = ON` and contains **13 related tables**:

1. `users` — Customer, Admin, and Mechanic accounts with `is_active` and `is_verified` (OTP status).
2. `otp_verifications` — Hashed 6-digit OTPs (`otp_hash`), `purpose`, `expires_at`, `attempts`, `max_attempts`, `is_used`.
3. `vehicle_categories` — Configurable vehicle types (`Two Wheeler`, `Four Wheeler`, `Electric Vehicle (EV)`) and subcategories (`With Gear`, `Without Gear`, `Standard`, `Electric Two Wheeler`, `Electric Four Wheeler`).
4. `vehicles` — Customer vehicles linked to `users` and `vehicle_categories` (`fuel_type`, `subcategory`, `registration_number`).
5. `service_catalogue` — Admin-configurable services with `skill_tag` and `estimated_price`.
6. `service_vehicle_compatibility` — Many-to-many compatibility rules mapping each service to valid vehicle categories.
7. `mechanics` — Mechanic profiles (`specialization`, `experience_years`, `availability_status`, `profile_photo`, `skills`).
8. `mechanic_categories` — Maps each mechanic to the vehicle categories they handle.
9. `bookings` — Service appointments with `preferred_mechanic_id`, `status`, and timestamps.
10. `booking_services` — Selected compatible services for each booking.
11. `assignments`, `service_updates`, `bills` — Mechanic job assignments, chronological repair notes, and itemized invoices.
12. `notifications` — Customer in-app notifications (`title`, `message`, `is_read`, `created_at`).
13. `feedback` — One-per-booking customer ratings (`overall_rating`, `service_quality`, `mechanic_behaviour`, `work_satisfaction`, `comments`).

---

## 9. How to Run the Project

```powershell
.\.venv\Scripts\Activate.ps1
python app.py
```

Open **Google Chrome** and navigate to `http://127.0.0.1:5000`.

---

## 10. Default Administrator & Sample Demo Credentials

### Default Administrator Account

- **Email:** `admin@vsms.com`
- **Initial Password:** `Admin@123`
- **Dashboard Redirect:** Redirects directly to the Admin Dashboard (`/admin/dashboard`). A non-blocking banner prompts updating the default password via `/change-password`.

### Pre-Seeded Verified Demo Accounts

- **Mechanics:**
  - `rajesh.mechanic@vsms.com` / `Mech@123` *(ICE Four Wheeler & Two Wheeler)*
  - `vikram.mechanic@vsms.com` / `Mech@123` *(Brakes, Alignment, Two/Four Wheeler)*
  - `anita.mechanic@vsms.com` / `Mech@123` *(Electric Two/Four Wheeler & AC)*
- **Customers:**
  - `arjun@example.com` / `Cust@123`
  - `priya@example.com` / `Cust@123`
  - `rohan@example.com` / `Cust@123`

### How Admin Creates & Manages Mechanic Accounts

1. Log in as Administrator at `/login` (`admin@vsms.com` / `Admin@123`).
2. Click **Manage Mechanics** in the sidebar (`/admin/mechanics`).
3. Fill in Name, Email, Phone, Password, Experience Years, optional Profile Photo, **Vehicle Categories Handled**, and **Technical Skills**.
4. Submit **Create Mechanic & Send OTP** — the mechanic receives a 6-digit OTP email and starts with `Pending OTP` status (prevented from logging in until verified at `/verify-otp`).
5. Admin can also **Edit** skills/experience/categories, **Resend OTP**, or **Deactivate / Activate** any mechanic.

---

## 11. How to Test Every Feature

### Automated Integration Test Suite

Run the full automated `unittest` suite (tests OTP hashing/expiry/attempts, SMTP failure honesty, CSRF protection, vehicle categories, compatible service filtering & backend rejection of incompatible combinations, mechanic skill matching, notifications, feedback & duplicate prevention, and role access):

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Manual Walkthrough Checklist

1. **OTP Registration:** Configure `VSMS_SMTP_*` env vars, register at `/register`, verify the 6-digit OTP at `/verify-otp`, and log in.
2. **Vehicle Categories & Dynamic Services:** Add a *Two Wheeler - Without Gear* and an *Electric Two Wheeler* under **My Vehicles**, then open **Book Service** and switch vehicles — verify only compatible services and skill-matched mechanics appear.
3. **Notifications & Workflow:** Submit a booking → Approve (Admin) → Assign Mechanic (Admin) → Start & Complete Service (Mechanic) → Generate Bill (Admin). Check the **Notification Bell** on the Customer topbar at each step and mark notifications as read.
4. **Feedback & Ratings:** On a `Completed` or `Bill Generated` booking, click **Rate & Review Service** on the Customer Bookings page, submit 1–5 star ratings and comments, then view the ratings and updated mechanic averages on **Admin → Feedback & Ratings**.
=======
# Vehicle-Service-Management-System
A web-based vehicle service management system using HTML, CSS, JavaScript, Python Flask and SQLite.
>>>>>>> 085cccd52adc8348d89c1a60f5013a68500159e7
