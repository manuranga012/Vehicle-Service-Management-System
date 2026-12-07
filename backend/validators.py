"""Validation helpers and domain constants for VSMS."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


WORKFLOW_STAGES = [
    "Booking Requested",
    "Booking Approved",
    "Mechanic Assigned",
    "In Progress",
    "Completed",
    "Bill Generated",
]

SERVICE_TYPES = [
    "Engine Oil Change",
    "Brake Service",
    "AC Service",
    "Wheel Alignment",
    "Battery Health Diagnostics",
    "Chain Cleaning and Lubrication",
    "General Service",
]

VEHICLE_TYPES = [
    "Two Wheeler",
    "Four Wheeler",
    "Electric Vehicle (EV)",
]

FUEL_TYPES = [
    "Petrol",
    "Diesel",
    "CNG",
    "Electric",
    "Hybrid",
]

SKILL_TAGS = [
    "Engine Oil",
    "Chain & Gearbox",
    "Clutch Inspection",
    "CVT & Belt",
    "Brake Service",
    "Tyre Inspection",
    "Wheel Alignment & Balancing",
    "Battery & Electrical",
    "AC Service",
    "General Service",
    "EV Battery",
    "EV Motor & Controller",
    "Charging System",
]

AVAILABILITY_STATUSES = ["Available", "Busy", "On Leave"]

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_REGEX = re.compile(r"^[0-9]{10}$")
REG_NO_REGEX = re.compile(r"^[A-Z0-9-]{5,15}$")


def clean_text(value):
    """Strip surrounding whitespace safely."""
    return (value or "").strip()


def validate_email(email):
    """Return normalized lowercase email or None if invalid."""
    normalized = clean_text(email).lower()
    if EMAIL_REGEX.match(normalized):
        return normalized
    return None


def validate_phone(phone):
    """Return phone number only if it consists of exactly 10 digits (0-9), else None."""
    if phone is None:
        return None
    raw = str(phone)
    if PHONE_REGEX.match(raw):
        return raw
    return None


def validate_password(password):
    """Check minimum password requirements (at least 6 chars)."""
    if not password or len(password) < 6:
        return "Password must be at least 6 characters long."
    return None


def normalize_registration_number(reg_no):
    """Normalize vehicle registration number (uppercase, no spaces) and validate."""
    cleaned = re.sub(r"\s+", "", clean_text(reg_no).upper())
    if (
        REG_NO_REGEX.match(cleaned)
        and any(c.isalpha() for c in cleaned)
        and any(c.isdigit() for c in cleaned)
    ):
        return cleaned
    return None


def validate_vehicle_year(year_str):
    """Validate optional/required vehicle manufacturing year."""
    cleaned = clean_text(year_str)
    if not cleaned:
        return None, None
    try:
        year = int(cleaned)
    except ValueError:
        return None, "Manufacturing year must be a valid number."
    current_year = date.today().year + 1
    if year < 1980 or year > current_year:
        return None, f"Manufacturing year must be between 1980 and {current_year}."
    return year, None


def validate_future_or_today_date(date_str):
    """Validate YYYY-MM-DD date string is today or in the future."""
    cleaned = clean_text(date_str)
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError:
        return None, "Please enter a valid appointment date."
    if parsed < date.today():
        return None, "Preferred appointment date cannot be in the past."
    return parsed.isoformat(), None


def parse_non_negative_decimal(value, field_label, max_value=None):
    """Parse a non-negative monetary amount using exact Decimal arithmetic (2 decimals)."""
    cleaned = clean_text(value)
    if cleaned == "":
        return Decimal("0.00"), None
    try:
        amount = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None, f"{field_label} must be a valid number."
    if not amount.is_finite() or amount < Decimal("0"):
        return None, f"{field_label} cannot be negative."
    if max_value is not None and amount > Decimal(str(max_value)):
        return None, f"{field_label} cannot exceed {max_value}."
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), None


def parse_non_negative_float(value, field_label):
    """Parse a non-negative monetary amount rounded to 2 decimal places."""
    dec_val, err = parse_non_negative_decimal(value, field_label)
    if err:
        return None, err
    return float(dec_val), None


def parse_rating_1_to_5(value, field_label):
    """Validate an integer rating between 1 and 5."""
    try:
        rating = int(value)
    except (TypeError, ValueError):
        return None, f"{field_label} must be a rating between 1 and 5."
    if rating < 1 or rating > 5:
        return None, f"{field_label} must be between 1 and 5."
    return rating, None
