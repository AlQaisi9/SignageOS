import os
from dotenv import load_dotenv
from urllib.parse import urlparse

# In production, never let .env override platform env vars (Render/Supabase/etc).
# In local dev, .env can override shell vars for convenience.
_runtime_env = (os.environ.get('FLASK_ENV') or os.environ.get('ENV') or '').strip().lower()
load_dotenv(override=(_runtime_env != 'production'))

def _env_str(key, default=''):
    value = os.environ.get(key)
    if value is None:
        return default
    return value.strip()


def _env_bool(key, default=False):
    value = os.environ.get(key)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def _env_int(key, default=0):
    value = os.environ.get(key)
    if value is None or not str(value).strip():
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _env_csv(key, default=None):
    value = _env_str(key, '')
    if not value:
        return list(default or [])
    return [item.strip() for item in value.split(',') if item.strip()]


def _env_set(key, default=None):
    return {item.lower() for item in _env_csv(key, default or [])}


class Config:
    BASE_DIR = os.path.abspath(os.path.dirname(__file__))
    ENV = _env_str('FLASK_ENV', 'production')

    # Core / DB
    SECRET_KEY = _env_str('SECRET_KEY', 'dev-only-change-me')
    SQLALCHEMY_DATABASE_URI = _env_str('DATABASE_URL', 'sqlite:///' + os.path.join(BASE_DIR, 'signage.db'))
    SQLALCHEMY_TRACK_MODIFICATIONS = _env_bool('SQLALCHEMY_TRACK_MODIFICATIONS', False)
    PREFERRED_URL_SCHEME = _env_str('PREFERRED_URL_SCHEME', 'https' if ENV == 'production' else 'http')

    # Session hardening
    SESSION_COOKIE_HTTPONLY = _env_bool('SESSION_COOKIE_HTTPONLY', True)
    SESSION_COOKIE_SAMESITE = _env_str('SESSION_COOKIE_SAMESITE', 'Lax')
    SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', ENV == 'production')
    REMEMBER_COOKIE_HTTPONLY = _env_bool('REMEMBER_COOKIE_HTTPONLY', True)
    REMEMBER_COOKIE_SAMESITE = _env_str('REMEMBER_COOKIE_SAMESITE', 'Lax')
    REMEMBER_COOKIE_SECURE = _env_bool('REMEMBER_COOKIE_SECURE', ENV == 'production')
    LOGIN_SESSION_PROTECTION = _env_str('LOGIN_SESSION_PROTECTION', 'basic')

    # Reverse proxy headers
    TRUST_PROXY_HEADERS = _env_bool('TRUST_PROXY_HEADERS', ENV == 'production')
    PROXY_FIX_X_FOR = _env_int('PROXY_FIX_X_FOR', 1 if TRUST_PROXY_HEADERS else 0)
    PROXY_FIX_X_PROTO = _env_int('PROXY_FIX_X_PROTO', 1 if TRUST_PROXY_HEADERS else 0)
    PROXY_FIX_X_HOST = _env_int('PROXY_FIX_X_HOST', 1 if TRUST_PROXY_HEADERS else 0)
    PROXY_FIX_X_PORT = _env_int('PROXY_FIX_X_PORT', 1 if TRUST_PROXY_HEADERS else 0)
    PROXY_FIX_X_PREFIX = _env_int('PROXY_FIX_X_PREFIX', 0)

    # Security headers
    SECURITY_HEADERS_ENABLED = _env_bool('SECURITY_HEADERS_ENABLED', ENV == 'production')
    REFERRER_POLICY = _env_str('REFERRER_POLICY', 'strict-origin-when-cross-origin')
    HSTS_SECONDS = _env_int('HSTS_SECONDS', 31536000 if ENV == 'production' else 0)

    # CSP
    STRICT_CSP_ENABLED = _env_bool('STRICT_CSP_ENABLED', ENV == 'production')
    STRICT_CSP_ALLOW_ATTR_INLINE = _env_bool('STRICT_CSP_ALLOW_ATTR_INLINE', False)
    STRICT_CSP_REPORT_ONLY = _env_bool('STRICT_CSP_REPORT_ONLY', False)
    CSP_REPORT_URI = _env_str('CSP_REPORT_URI', '')
    ALLOW_ALL_WEB_VIDEO_SOURCES = _env_bool('ALLOW_ALL_WEB_VIDEO_SOURCES', True)

    # Login CAPTCHA (Google reCAPTCHA v2)
    RECAPTCHA_SITE_KEY = _env_str('RECAPTCHA_SITE_KEY', '')
    RECAPTCHA_SECRET_KEY = _env_str('RECAPTCHA_SECRET_KEY', '')
    RECAPTCHA_ENABLED = _env_bool(
        'RECAPTCHA_ENABLED',
        bool(RECAPTCHA_SITE_KEY and RECAPTCHA_SECRET_KEY)
    )
    OTP_ENABLED = _env_bool('OTP_ENABLED', True)
    OTP_CODE_TTL_MINUTES = _env_int('OTP_CODE_TTL_MINUTES', 10)
    OTP_MAX_ATTEMPTS = _env_int('OTP_MAX_ATTEMPTS', 5)
    BACKUP_CODE_COUNT = _env_int('BACKUP_CODE_COUNT', 10)
    OTP_VERIFY_WINDOW_SECONDS = _env_int('OTP_VERIFY_WINDOW_SECONDS', 600)
    OTP_VERIFY_MAX_ATTEMPTS_IP = _env_int('OTP_VERIFY_MAX_ATTEMPTS_IP', 30)
    OTP_VERIFY_MAX_ATTEMPTS_USER = _env_int('OTP_VERIFY_MAX_ATTEMPTS_USER', 10)
    OTP_VERIFY_MAX_ATTEMPTS_IP_USER = _env_int('OTP_VERIFY_MAX_ATTEMPTS_IP_USER', 8)
    OTP_RESEND_WINDOW_SECONDS = _env_int('OTP_RESEND_WINDOW_SECONDS', 300)
    OTP_RESEND_MAX_ATTEMPTS_IP = _env_int('OTP_RESEND_MAX_ATTEMPTS_IP', 8)
    OTP_RESEND_MAX_ATTEMPTS_USER = _env_int('OTP_RESEND_MAX_ATTEMPTS_USER', 4)
    OTP_RESEND_MAX_ATTEMPTS_IP_USER = _env_int('OTP_RESEND_MAX_ATTEMPTS_IP_USER', 3)
    LOGIN_SUPPORT_EMAIL = _env_str('LOGIN_SUPPORT_EMAIL', 'info.signageos@gmail.com')

    # OAuth sign-in providers
    GOOGLE_OAUTH_CLIENT_ID = _env_str('GOOGLE_OAUTH_CLIENT_ID', '')
    GOOGLE_OAUTH_CLIENT_SECRET = _env_str('GOOGLE_OAUTH_CLIENT_SECRET', '')
    GOOGLE_OAUTH_ENABLED = _env_bool(
        'GOOGLE_OAUTH_ENABLED',
        bool(GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET)
    )

    MICROSOFT_OAUTH_CLIENT_ID = _env_str('MICROSOFT_OAUTH_CLIENT_ID', '')
    MICROSOFT_OAUTH_CLIENT_SECRET = _env_str('MICROSOFT_OAUTH_CLIENT_SECRET', '')
    MICROSOFT_OAUTH_TENANT = _env_str('MICROSOFT_OAUTH_TENANT', 'common')
    MICROSOFT_OAUTH_ENABLED = _env_bool(
        'MICROSOFT_OAUTH_ENABLED',
        bool(MICROSOFT_OAUTH_CLIENT_ID and MICROSOFT_OAUTH_CLIENT_SECRET)
    )

    # Uploads
    UPLOAD_FOLDER = _env_str('UPLOAD_FOLDER', os.path.join(BASE_DIR, 'app', 'static', 'uploads'))
    MAX_CONTENT_LENGTH = _env_int('MAX_CONTENT_LENGTH', 500 * 1024 * 1024)
    ALLOWED_EXTENSIONS = _env_set('ALLOWED_EXTENSIONS', [
        'png', 'jpg', 'jpeg', 'gif',
        'mp4', 'mov', 'webm', 'mp3', 'wav', 'pdf',
        'ttf', 'otf', 'woff', 'woff2', 'x-font-ttf', 'x-font-opentype'
    ])

    # Cloudflare R2
    R2_ACCOUNT_ID = _env_str('R2_ACCOUNT_ID', '')
    R2_BUCKET_NAME = _env_str('R2_BUCKET_NAME', '')
    R2_ACCESS_KEY = _env_str('R2_ACCESS_KEY', '')
    R2_SECRET_KEY = _env_str('R2_SECRET_KEY', '')
    R2_ENDPOINT = _env_str('R2_ENDPOINT', '')
    R2_PUBLIC_DOMAIN = _env_str('R2_PUBLIC_DOMAIN', '')

    # Socket.IO
    SOCKETIO_CORS_ALLOWED_ORIGINS = _env_csv('SOCKETIO_CORS_ALLOWED_ORIGINS', [])
    SOCKETIO_PING_INTERVAL = _env_int('SOCKETIO_PING_INTERVAL', 5)
    SOCKETIO_PING_TIMEOUT = _env_int('SOCKETIO_PING_TIMEOUT', 10)

    # SMTP / Email delivery
    SMTP_HOST = _env_str('SMTP_HOST', '')
    SMTP_PORT = _env_int('SMTP_PORT', 587)
    SMTP_USE_TLS = _env_bool('SMTP_USE_TLS', True)
    SMTP_USE_SSL = _env_bool('SMTP_USE_SSL', False)
    SMTP_USERNAME = _env_str('SMTP_USERNAME', '')
    SMTP_PASSWORD = _env_str('SMTP_PASSWORD', '')
    SMTP_FROM_EMAIL = _env_str('SMTP_FROM_EMAIL', SMTP_USERNAME or '')
    SMTP_FROM_NAME = _env_str('SMTP_FROM_NAME', 'SignageOS')

    # Redis / RQ queue (notification emails)
    REDIS_URL = _env_str('REDIS_URL', '')
    NOTIFICATION_QUEUE_NAME = _env_str('NOTIFICATION_QUEUE_NAME', 'notifications')
    NOTIFICATION_QUEUE_ENABLED = _env_bool('NOTIFICATION_QUEUE_ENABLED', bool(REDIS_URL))
    NOTIFICATION_QUEUE_JOB_TIMEOUT = _env_int('NOTIFICATION_QUEUE_JOB_TIMEOUT', 300)
    NOTIFICATION_QUEUE_RETRY_MAX = _env_int('NOTIFICATION_QUEUE_RETRY_MAX', 3)
    NOTIFICATION_QUEUE_RETRY_INTERVALS = _env_csv('NOTIFICATION_QUEUE_RETRY_INTERVALS', ['30', '120', '300'])

    @staticmethod
    def r2_origin():
        raw = (Config.R2_PUBLIC_DOMAIN or '').strip()
        if not raw:
            return ''
        parsed = urlparse(raw if '://' in raw else f"https://{raw}")
        if not parsed.scheme or not parsed.netloc:
            return ''
        return f"{parsed.scheme}://{parsed.netloc}"
