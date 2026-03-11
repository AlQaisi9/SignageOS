import os
from dotenv import load_dotenv
from urllib.parse import urlparse

# Load the .env file
load_dotenv()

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

    @staticmethod
    def r2_origin():
        raw = (Config.R2_PUBLIC_DOMAIN or '').strip()
        if not raw:
            return ''
        parsed = urlparse(raw if '://' in raw else f"https://{raw}")
        if not parsed.scheme or not parsed.netloc:
            return ''
        return f"{parsed.scheme}://{parsed.netloc}"
