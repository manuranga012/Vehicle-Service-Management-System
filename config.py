"""Application configuration for the Vehicle Service Management System."""

import os


BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _load_dotenv_file(dotenv_path):
    """Load key=value pairs from a local .env file without overriding existing OS env vars."""
    if not os.path.isfile(dotenv_path):
        return
    with open(dotenv_path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val


_load_dotenv_file(os.path.join(BASE_DIR, ".env"))


def _env_first(*keys, default=""):
    """Return the first non-empty environment variable among `keys`."""
    for key in keys:
        val = os.environ.get(key)
        if val is not None and val.strip() != "":
            return val.strip()
    return default


class Config:
    """Base Flask configuration loaded from environment variables (and optional .env)."""

    APP_ENV = _env_first("VSMS_ENV", "FLASK_ENV", default="development").lower()
    IS_PRODUCTION = APP_ENV == "production"
    DEBUG = (not IS_PRODUCTION) and (_env_first("VSMS_DEBUG", default="false").lower() == "true")

    SECRET_KEY = _env_first("VSMS_SECRET_KEY", "SECRET_KEY", default="vsms-dev-secret-key-change-in-production")
    DATABASE_PATH = _env_first("VSMS_DB_PATH", default=os.path.join(BASE_DIR, "database", "vsms.db"))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_first("VSMS_SESSION_COOKIE_SECURE", default="false").lower() == "true"
    PERMANENT_SESSION_LIFETIME_MINUTES = 120
    CSRF_ENABLED = _env_first("VSMS_CSRF_ENABLED", default="true").lower() == "true"

    # OTP settings
    OTP_EXPIRY_MINUTES = int(_env_first("VSMS_OTP_EXPIRY_MINUTES", default="10"))
    OTP_MAX_ATTEMPTS = int(_env_first("VSMS_OTP_MAX_ATTEMPTS", default="5"))
    OTP_RESEND_COOLDOWN_SECONDS = int(_env_first("VSMS_OTP_RESEND_COOLDOWN", default="60"))
    # Never expose sandbox OTPs in production mode
    OTP_SANDBOX_MODE = (
        "false"
        if IS_PRODUCTION
        else _env_first("VSMS_OTP_SANDBOX", default="auto").lower()
    )

    # SMTP email configuration (never store real passwords in source code)
    SMTP_HOST = _env_first("VSMS_SMTP_HOST", "SMTP_HOST", "MAIL_SERVER", default="")
    SMTP_PORT = int(_env_first("VSMS_SMTP_PORT", "SMTP_PORT", "MAIL_PORT", default="587"))
    SMTP_USER = _env_first("VSMS_SMTP_USER", "SMTP_USER", "MAIL_USERNAME", default="")
    SMTP_PASSWORD = _env_first("VSMS_SMTP_PASSWORD", "SMTP_PASSWORD", "MAIL_PASSWORD", default="")
    SMTP_FROM = _env_first("VSMS_SMTP_FROM", "SMTP_FROM", "MAIL_DEFAULT_SENDER", default="") or SMTP_USER
    SMTP_USE_TLS = _env_first("VSMS_SMTP_USE_TLS", "MAIL_USE_TLS", default="true").lower() == "true"
    SMTP_USE_SSL = _env_first("VSMS_SMTP_USE_SSL", "MAIL_USE_SSL", default="false").lower() == "true"
    SMTP_TIMEOUT = int(_env_first("VSMS_SMTP_TIMEOUT", default="15"))
