"""SMTP email delivery helpers using environment-configured credentials."""

import smtplib
from email.message import EmailMessage
from flask import current_app


def is_smtp_configured():
    """Return True only when required SMTP credentials are configured."""
    cfg = current_app.config
    return bool(cfg.get("SMTP_HOST") and cfg.get("SMTP_USER") and cfg.get("SMTP_PASSWORD"))


def send_email(to_email, subject, body_text, body_html=None):
    """Send an email via configured SMTP or injected test backend.

    Returns (success: bool, detail_message: str). Never pretends an email was sent
    if SMTP is unconfigured or delivery fails.
    """
    custom_sender = current_app.config.get("MAIL_SENDER")
    if callable(custom_sender):
        try:
            return custom_sender(to_email=to_email, subject=subject, body_text=body_text)
        except Exception as exc:
            return False, f"Email backend error: {exc}"

    if not is_smtp_configured():
        return (
            False,
            "SMTP email is not configured. Create a .env file (see .env.example) or set VSMS_SMTP_HOST, VSMS_SMTP_PORT, VSMS_SMTP_USER, and VSMS_SMTP_PASSWORD environment variables.",
        )

    cfg = current_app.config
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.get("SMTP_FROM") or cfg["SMTP_USER"]
    msg["To"] = to_email
    msg.set_content(body_text)
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    host = str(cfg["SMTP_HOST"]).strip()
    port = int(cfg.get("SMTP_PORT", 587))
    timeout = int(cfg.get("SMTP_TIMEOUT", 15))
    use_ssl = bool(cfg.get("SMTP_USE_SSL", False)) or (port == 465)
    use_tls = bool(cfg.get("SMTP_USE_TLS", True)) and not use_ssl

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=timeout) as server:
                server.ehlo()
                server.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                if use_tls:
                    server.starttls()
                    server.ehlo()
                server.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                server.send_message(msg)
        return True, "Email sent successfully."
    except smtplib.SMTPAuthenticationError:
        return (
            False,
            "SMTP authentication failed. Check VSMS_SMTP_USER and VSMS_SMTP_PASSWORD (for Gmail, use a 16-character App Password).",
        )
    except smtplib.SMTPRecipientsRefused:
        return False, f"Recipient email address '{to_email}' was rejected by the SMTP server."
    except smtplib.SMTPConnectError as exc:
        return False, f"Could not connect to SMTP server {host}:{port} ({exc})."
    except TimeoutError:
        return False, f"Connection to SMTP server {host}:{port} timed out."
    except Exception as exc:
        return False, f"SMTP delivery failed: {exc}"


def send_otp_email(to_email, full_name, otp_code, purpose, expiry_minutes=10):
    """Compose and deliver a 6-digit OTP verification email."""
    if purpose == "password_reset":
        subject = "AutoCare VSMS - Password Reset OTP"
        intro_text = "Your 6-digit OTP to reset your AutoCare VSMS account password is:"
        intro_html = "Use the following 6-digit OTP to reset your <strong>AutoCare VSMS</strong> account password:"
    else:
        role_label = "Mechanic" if purpose == "mechanic_registration" else "Customer"
        subject = "AutoCare VSMS - Email Verification OTP"
        intro_text = f"Your 6-digit verification OTP for your AutoCare VSMS {role_label} account is:"
        intro_html = f"Use the following 6-digit OTP to verify your AutoCare VSMS <strong>{role_label}</strong> account:"

    body_text = (
        f"Hello {full_name},\n\n"
        f"{intro_text}\n\n"
        f"    {otp_code}\n\n"
        f"This OTP expires in {expiry_minutes} minutes and can only be used once.\n"
        f"If you did not request this OTP, please ignore this message.\n\n"
        f"Regards,\nAutoCare VSMS Team"
    )
    body_html = f"""
    <div style="font-family:Segoe UI,Arial,sans-serif;max-width:520px;margin:0 auto;padding:24px;border:1px solid #e2e8f0;border-radius:10px;">
      <h2 style="color:#0b192c;margin-top:0;">AutoCare VSMS Verification</h2>
      <p>Hello <strong>{full_name}</strong>,</p>
      <p>{intro_html}</p>
      <div style="background:#0b192c;color:#ffffff;font-size:28px;font-weight:800;letter-spacing:8px;text-align:center;padding:16px;border-radius:8px;margin:18px 0;">
        {otp_code}
      </div>
      <p style="color:#475569;font-size:14px;">This OTP expires in <strong>{expiry_minutes} minutes</strong> and can only be used once.</p>
      <p style="color:#64748b;font-size:12px;margin-bottom:0;">If you did not request this verification, please ignore this email.</p>
    </div>
    """
    return send_email(to_email, subject, body_text, body_html=body_html)


def deliver_otp(to_email, full_name, otp_code, purpose, expiry_minutes=10):
    """Deliver an OTP via configured SMTP, or return sandbox mode when enabled in non-production.

    Returns (ok: bool, mode: 'smtp'|'sandbox'|'error', detail: str).
    """
    is_prod = bool(current_app.config.get("IS_PRODUCTION", False))
    sandbox_mode = "false" if is_prod else str(current_app.config.get("OTP_SANDBOX_MODE", "auto")).lower()
    has_mail_backend = is_smtp_configured() or callable(current_app.config.get("MAIL_SENDER"))

    if sandbox_mode == "true" or (sandbox_mode == "auto" and not has_mail_backend):
        return True, "sandbox", "Sandbox OTP Mode active (SMTP not configured)."

    sent_ok, detail = send_otp_email(
        to_email,
        full_name,
        otp_code,
        purpose,
        expiry_minutes=expiry_minutes,
    )
    if sent_ok:
        return True, "smtp", detail
    return False, "error", detail


def send_notification_email(to_email, full_name, title, message):
    """Best-effort booking status email notification when SMTP is configured."""
    if not is_smtp_configured() and not callable(current_app.config.get("MAIL_SENDER")):
        return False, "SMTP not configured."
    subject = f"AutoCare VSMS Update: {title}"
    body_text = (
        f"Hello {full_name},\n\n"
        f"{message}\n\n"
        f"Log in to your Customer Dashboard to view full service status and details.\n\n"
        f"Regards,\nAutoCare VSMS Team"
    )
    return send_email(to_email, subject, body_text)
