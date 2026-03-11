import re
import secrets
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage

from flask import current_app
from werkzeug.security import generate_password_hash, check_password_hash

from app import db
from app.models import OtpChallenge, BackupCode, OtpAttempt, EmailTemplate, AppSetting


EMAIL_RE = re.compile(r"^[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}$", re.IGNORECASE)

EMAIL_TEMPLATE_DEFAULTS = {
    'otp_login': {
        'subject': '{app_name} Login OTP',
        'text': (
            'Hello {username},\n\n'
            'Your {app_name} login code is: {otp_code}\n'
            'This code expires in {ttl_minutes} minutes.\n\n'
            '{footer_text}'
        ),
        'html': (
            '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:auto;'
            'border:1px solid #e9ecef;border-radius:12px;overflow:hidden;">'
            '<div style="padding:16px 20px;background:{primary_color};color:#fff;">'
            '<h2 style="margin:0;">{app_name}</h2></div>'
            '<div style="padding:20px;">'
            '<p style="margin-top:0;">Hello <strong>{username}</strong>,</p>'
            '<p>Your login verification code is:</p>'
            '<p style="font-size:30px;letter-spacing:4px;font-weight:700;margin:14px 0 10px;">{otp_code}</p>'
            '<p style="color:#6c757d;">Expires in {ttl_minutes} minutes.</p>'
            '<hr style="border:none;border-top:1px solid #eceff1;margin:18px 0;">'
            '<p style="margin:0;color:#6c757d;font-size:13px;">{footer_text}</p>'
            '</div></div>'
        ),
    },
    'otp_password_change': {
        'subject': '{app_name} Password Change OTP',
        'text': (
            'Hello {username},\n\n'
            'Your {app_name} password change code is: {otp_code}\n'
            'This code expires in {ttl_minutes} minutes.\n\n'
            '{footer_text}'
        ),
        'html': (
            '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:auto;'
            'border:1px solid #e9ecef;border-radius:12px;overflow:hidden;">'
            '<div style="padding:16px 20px;background:{primary_color};color:#fff;">'
            '<h2 style="margin:0;">{app_name}</h2></div>'
            '<div style="padding:20px;">'
            '<p style="margin-top:0;">Hello <strong>{username}</strong>,</p>'
            '<p>Your password-change verification code is:</p>'
            '<p style="font-size:30px;letter-spacing:4px;font-weight:700;margin:14px 0 10px;">{otp_code}</p>'
            '<p style="color:#6c757d;">Expires in {ttl_minutes} minutes.</p>'
            '<hr style="border:none;border-top:1px solid #eceff1;margin:18px 0;">'
            '<p style="margin:0;color:#6c757d;font-size:13px;">{footer_text}</p>'
            '</div></div>'
        ),
    },
    'app_notification': {
        'subject': '{app_name} Notification: {title}',
        'text': (
            'Hello {username},\n\n'
            '{message}\n\n'
            '{action_url}\n\n'
            '{footer_text}'
        ),
        'html': (
            '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:auto;'
            'border:1px solid #e9ecef;border-radius:12px;overflow:hidden;">'
            '<div style="padding:16px 20px;background:{primary_color};color:#fff;">'
            '<h2 style="margin:0;">{app_name}</h2></div>'
            '<div style="padding:20px;">'
            '<p style="margin-top:0;">Hello <strong>{username}</strong>,</p>'
            '<p style="font-size:18px;font-weight:700;margin:4px 0 10px;">{title}</p>'
            '<p style="line-height:1.6;color:#212529;">{message}</p>'
            '<p style="margin:18px 0;">'
            '<a href="{action_url}" style="display:inline-block;background:{primary_color};color:#fff;'
            'text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:600;">View Details</a>'
            '</p>'
            '<hr style="border:none;border-top:1px solid #eceff1;margin:18px 0;">'
            '<p style="margin:0;color:#6c757d;font-size:13px;">{footer_text}</p>'
            '</div></div>'
        ),
    },
}

EMAIL_BRANDING_DEFAULTS = {
    'app_name': 'SignageOS',
    'logo_url': '',
    'primary_color': '#0d6efd',
    'footer_text': 'This is an automated message from SignageOS.',
    'support_email': '',
}


class _SafeDict(dict):
    def __missing__(self, key):
        return ''


def normalize_email(value):
    return (value or '').strip().lower()


def is_valid_email(value):
    return bool(EMAIL_RE.match(normalize_email(value)))


def _smtp_config():
    host = (current_app.config.get('SMTP_HOST') or '').strip()
    port = int(current_app.config.get('SMTP_PORT', 587) or 587)
    use_tls = bool(current_app.config.get('SMTP_USE_TLS', True))
    use_ssl = bool(current_app.config.get('SMTP_USE_SSL', False))
    username = (current_app.config.get('SMTP_USERNAME') or '').strip()
    password = current_app.config.get('SMTP_PASSWORD') or ''
    from_email = (current_app.config.get('SMTP_FROM_EMAIL') or username or '').strip()
    from_name = (current_app.config.get('SMTP_FROM_NAME') or 'SignageOS').strip()
    return host, port, use_tls, use_ssl, username, password, from_email, from_name


def send_email(to_email, subject, body_text, body_html=None):
    host, port, use_tls, use_ssl, username, password, from_email, from_name = _smtp_config()

    if not host:
        current_app.logger.warning('SMTP_HOST missing; email skipped for %s', to_email)
        return False
    if not from_email:
        current_app.logger.warning('SMTP_FROM_EMAIL missing; email skipped for %s', to_email)
        return False

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f'{from_name} <{from_email}>'
    msg['To'] = to_email
    msg.set_content(body_text or '')
    if body_html:
        msg.add_alternative(body_html, subtype='html')

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=10) as smtp:
                if username:
                    smtp.login(username, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=10) as smtp:
                smtp.ehlo()
                if use_tls:
                    smtp.starttls()
                    smtp.ehlo()
                if username:
                    smtp.login(username, password)
                smtp.send_message(msg)
        return True
    except Exception:
        current_app.logger.exception('Failed to send email to %s', to_email)
        return False


def _cleanup_otp_challenges():
    now = datetime.utcnow()
    OtpChallenge.query.filter(
        db.or_(
            OtpChallenge.expires_at < now - timedelta(hours=1),
            OtpChallenge.attempts_remaining <= 0
        )
    ).delete(synchronize_session=False)
    db.session.commit()


def issue_otp_challenge(user_id, purpose, payload_json=None):
    code = f"{secrets.randbelow(1000000):06d}"
    ttl_minutes = int(current_app.config.get('OTP_CODE_TTL_MINUTES', 10) or 10)
    max_attempts = int(current_app.config.get('OTP_MAX_ATTEMPTS', 5) or 5)
    expires_at = datetime.utcnow() + timedelta(minutes=ttl_minutes)

    OtpChallenge.query.filter_by(
        user_id=user_id,
        purpose=purpose,
        consumed_at=None
    ).delete(synchronize_session=False)

    challenge = OtpChallenge(
        user_id=user_id,
        purpose=purpose,
        code_hash=generate_password_hash(code, method='scrypt'),
        payload_json=payload_json,
        expires_at=expires_at,
        attempts_remaining=max_attempts
    )
    db.session.add(challenge)
    db.session.commit()
    try:
        _cleanup_otp_challenges()
    except Exception:
        db.session.rollback()
    return code, expires_at


def verify_otp_challenge(user_id, purpose, code):
    now = datetime.utcnow()
    challenge = OtpChallenge.query.filter_by(
        user_id=user_id,
        purpose=purpose,
        consumed_at=None
    ).order_by(OtpChallenge.created_at.desc()).first()

    if not challenge:
        return False, 'No pending OTP found.', None
    if challenge.expires_at and challenge.expires_at < now:
        return False, 'OTP expired. Please request a new code.', None
    if challenge.attempts_remaining <= 0:
        return False, 'OTP attempts exceeded. Request a new code.', None

    if not check_password_hash(challenge.code_hash, str(code or '').strip()):
        challenge.attempts_remaining = max(0, int(challenge.attempts_remaining or 0) - 1)
        db.session.commit()
        if challenge.attempts_remaining <= 0:
            return False, 'OTP attempts exceeded. Request a new code.', None
        return False, 'Invalid OTP code.', None

    challenge.consumed_at = now
    db.session.commit()
    return True, 'OTP verified.', challenge


def _normalize_backup_code(code):
    return ''.join(ch for ch in str(code or '').upper() if ch.isalnum())


def generate_backup_codes_for_user(user_id, regenerate=False, count=None):
    total_count = int(count or current_app.config.get('BACKUP_CODE_COUNT', 10) or 10)
    now = datetime.utcnow()

    if regenerate:
        BackupCode.query.filter_by(user_id=user_id, used_at=None).update(
            {'used_at': now},
            synchronize_session=False
        )
        db.session.commit()

    batch_id = secrets.token_hex(16)
    plaintext_codes = []
    rows = []
    for _ in range(total_count):
        raw = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        normalized = _normalize_backup_code(raw)
        plaintext_codes.append(raw)
        rows.append(
            BackupCode(
                user_id=user_id,
                code_hash=generate_password_hash(normalized, method='scrypt'),
                batch_id=batch_id,
            )
        )
    db.session.add_all(rows)
    db.session.commit()
    return plaintext_codes, batch_id


def verify_backup_code(user_id, code):
    normalized = _normalize_backup_code(code)
    if not normalized:
        return False
    candidates = BackupCode.query.filter_by(user_id=user_id, used_at=None).order_by(BackupCode.created_at.desc()).all()
    for candidate in candidates:
        if check_password_hash(candidate.code_hash, normalized):
            candidate.used_at = datetime.utcnow()
            db.session.commit()
            return True
    return False


def get_backup_code_summary(user_id):
    remaining = BackupCode.query.filter_by(user_id=user_id, used_at=None).count()
    last_batch = BackupCode.query.filter_by(user_id=user_id).order_by(BackupCode.created_at.desc()).first()
    last_generated_at = last_batch.created_at if last_batch else None
    return {
        'remaining': remaining,
        'last_generated_at': last_generated_at,
    }


def _otp_attempt_window_delta(window_key, default_seconds):
    seconds = int(current_app.config.get(window_key, default_seconds) or default_seconds)
    return timedelta(seconds=max(seconds, 1))


def _cleanup_otp_attempts():
    # Keep around roughly one day max.
    cutoff = datetime.utcnow() - timedelta(hours=24)
    OtpAttempt.query.filter(OtpAttempt.created_at < cutoff).delete(synchronize_session=False)
    db.session.commit()


def _otp_attempt_count(ip_address=None, user_id=None, purpose=None, since=None, success=None):
    query = OtpAttempt.query
    if since is not None:
        query = query.filter(OtpAttempt.created_at >= since)
    if ip_address is not None:
        query = query.filter(OtpAttempt.ip_address == ip_address)
    if user_id is not None:
        query = query.filter(OtpAttempt.user_id == user_id)
    if purpose is not None:
        query = query.filter(OtpAttempt.purpose == purpose)
    if success is not None:
        query = query.filter(OtpAttempt.success == bool(success))
    try:
        return query.count()
    except Exception:
        db.session.rollback()
        return 0


def record_otp_attempt(ip_address, user_id, purpose, success=False):
    try:
        db.session.add(OtpAttempt(
            ip_address=(ip_address or 'unknown').strip() or 'unknown',
            user_id=user_id,
            purpose=(purpose or 'otp').strip(),
            success=bool(success),
        ))
        db.session.commit()
        _cleanup_otp_attempts()
    except Exception:
        db.session.rollback()


def check_otp_verify_rate_limit(ip_address, user_id, purpose='otp_verify'):
    ip = (ip_address or 'unknown').strip() or 'unknown'
    since = datetime.utcnow() - _otp_attempt_window_delta('OTP_VERIFY_WINDOW_SECONDS', 600)

    max_ip = int(current_app.config.get('OTP_VERIFY_MAX_ATTEMPTS_IP', 30) or 30)
    max_user = int(current_app.config.get('OTP_VERIFY_MAX_ATTEMPTS_USER', 10) or 10)
    max_combo = int(current_app.config.get('OTP_VERIFY_MAX_ATTEMPTS_IP_USER', 8) or 8)

    failed_ip = _otp_attempt_count(ip_address=ip, purpose=purpose, since=since, success=False)
    failed_user = _otp_attempt_count(user_id=user_id, purpose=purpose, since=since, success=False) if user_id else 0
    failed_combo = _otp_attempt_count(ip_address=ip, user_id=user_id, purpose=purpose, since=since, success=False) if user_id else 0

    if failed_ip >= max_ip or failed_user >= max_user or failed_combo >= max_combo:
        return False, 'Too many OTP attempts. Please wait a few minutes and try again.'
    return True, ''


def check_otp_resend_rate_limit(ip_address, user_id, purpose='otp_resend'):
    ip = (ip_address or 'unknown').strip() or 'unknown'
    since = datetime.utcnow() - _otp_attempt_window_delta('OTP_RESEND_WINDOW_SECONDS', 300)

    max_ip = int(current_app.config.get('OTP_RESEND_MAX_ATTEMPTS_IP', 8) or 8)
    max_user = int(current_app.config.get('OTP_RESEND_MAX_ATTEMPTS_USER', 4) or 4)
    max_combo = int(current_app.config.get('OTP_RESEND_MAX_ATTEMPTS_IP_USER', 3) or 3)

    count_ip = _otp_attempt_count(ip_address=ip, purpose=purpose, since=since)
    count_user = _otp_attempt_count(user_id=user_id, purpose=purpose, since=since) if user_id else 0
    count_combo = _otp_attempt_count(ip_address=ip, user_id=user_id, purpose=purpose, since=since) if user_id else 0

    if count_ip >= max_ip or count_user >= max_user or count_combo >= max_combo:
        return False, 'Resend limit reached. Please wait before requesting another code.'
    return True, ''


def _get_branding():
    defaults = dict(EMAIL_BRANDING_DEFAULTS)
    defaults['support_email'] = defaults['support_email'] or (current_app.config.get('SMTP_FROM_EMAIL') or '')
    row = AppSetting.query.filter_by(key='email_branding').first()
    if row and isinstance(row.value_json, dict):
        defaults.update({k: str(v or '') for k, v in row.value_json.items()})
    return defaults


def get_email_branding():
    return _get_branding()


def update_email_branding(values, updated_by=None):
    allowed = {'app_name', 'logo_url', 'primary_color', 'footer_text', 'support_email'}
    payload = {k: str(values.get(k, '')).strip() for k in allowed}
    row = AppSetting.query.filter_by(key='email_branding').first()
    if not row:
        row = AppSetting(key='email_branding')
        db.session.add(row)
    row.value_json = payload
    row.updated_by = updated_by
    row.updated_at = datetime.utcnow()
    db.session.commit()
    return row


def get_email_template_defaults():
    return EMAIL_TEMPLATE_DEFAULTS


def get_email_template_keys():
    keys = set(EMAIL_TEMPLATE_DEFAULTS.keys())
    db_keys = [row.key for row in EmailTemplate.query.order_by(EmailTemplate.key.asc()).all()]
    keys.update(db_keys)
    return sorted(keys)


def get_email_template_entry(template_key):
    default = EMAIL_TEMPLATE_DEFAULTS.get(template_key, {
        'subject': f'{template_key} subject',
        'text': '',
        'html': '',
    })
    custom = EmailTemplate.query.filter_by(key=template_key).first()
    return {
        'key': template_key,
        'subject_template': custom.subject_template if custom else default['subject'],
        'text_template': custom.text_template if custom else default['text'],
        'html_template': custom.html_template if custom else default['html'],
        'is_active': bool(custom.is_active) if custom else True,
        'is_custom': custom is not None,
        'updated_at': custom.updated_at if custom else None,
        'updated_by': custom.updated_by if custom else None,
    }


def update_email_template(template_key, subject_template, text_template, html_template, is_active, updated_by=None):
    row = EmailTemplate.query.filter_by(key=template_key).first()
    if not row:
        row = EmailTemplate(key=template_key)
        db.session.add(row)
    row.subject_template = (subject_template or '').strip() or f'{template_key} subject'
    row.text_template = (text_template or '').strip()
    row.html_template = (html_template or '').strip()
    row.is_active = bool(is_active)
    row.updated_by = updated_by
    row.updated_at = datetime.utcnow()
    db.session.commit()
    return row


def reset_email_template(template_key):
    row = EmailTemplate.query.filter_by(key=template_key).first()
    if not row:
        return
    db.session.delete(row)
    db.session.commit()


def render_email_template(template_key, context):
    default = EMAIL_TEMPLATE_DEFAULTS.get(template_key, {
        'subject': f'{template_key}',
        'text': '',
        'html': '',
    })
    row = EmailTemplate.query.filter_by(key=template_key).first()
    if row and not row.is_active:
        subject_template = default['subject']
        text_template = default['text']
        html_template = default['html']
    elif row:
        subject_template = row.subject_template or default['subject']
        text_template = row.text_template or default['text']
        html_template = row.html_template if row.html_template is not None else default['html']
    else:
        subject_template = default['subject']
        text_template = default['text']
        html_template = default['html']

    payload = _SafeDict()
    payload.update(_get_branding())
    payload.update({k: '' if v is None else str(v) for k, v in (context or {}).items()})
    subject = subject_template.format_map(payload)
    text_body = text_template.format_map(payload)
    html_body = html_template.format_map(payload) if html_template else ''
    return subject, text_body, html_body


def send_templated_email(to_email, template_key, context, fallback_subject=None, fallback_text=None):
    subject, text_body, html_body = render_email_template(template_key, context)
    subject = (subject or '').strip() or (fallback_subject or '').strip()
    text_body = (text_body or '').strip() or (fallback_text or '').strip()
    if not subject:
        subject = 'SignageOS Notification'
    if not text_body:
        text_body = fallback_text or 'Notification'
    return send_email(to_email, subject, text_body, body_html=(html_body or None))
