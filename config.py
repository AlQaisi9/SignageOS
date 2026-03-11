import os
from dotenv import load_dotenv
from urllib.parse import urlparse

# Load the .env file
load_dotenv()

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'HAMMOUDI_ENTERPRISE_KEY_2026'
    BASE_DIR = os.path.abspath(os.path.dirname(__file__))
    ENV = os.environ.get('FLASK_ENV', 'production')
    
    # Database Config
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL') or \
        'sqlite:///' + os.path.join(BASE_DIR, 'signage.db')
    
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    PREFERRED_URL_SCHEME = os.environ.get('PREFERRED_URL_SCHEME', 'https' if ENV == 'production' else 'http')

    # Session hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.environ.get('SESSION_COOKIE_SAMESITE', 'Lax')
    SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', '1' if ENV == 'production' else '0') == '1'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = os.environ.get('REMEMBER_COOKIE_SAMESITE', 'Lax')
    REMEMBER_COOKIE_SECURE = os.environ.get('REMEMBER_COOKIE_SECURE', '1' if ENV == 'production' else '0') == '1'

    # Trust reverse-proxy headers in production (Render) for accurate scheme/IP.
    TRUST_PROXY_HEADERS = os.environ.get('TRUST_PROXY_HEADERS', '1' if ENV == 'production' else '0') == '1'
    PROXY_FIX_X_FOR = int(os.environ.get('PROXY_FIX_X_FOR', '1' if TRUST_PROXY_HEADERS else '0'))
    PROXY_FIX_X_PROTO = int(os.environ.get('PROXY_FIX_X_PROTO', '1' if TRUST_PROXY_HEADERS else '0'))
    PROXY_FIX_X_HOST = int(os.environ.get('PROXY_FIX_X_HOST', '1' if TRUST_PROXY_HEADERS else '0'))
    PROXY_FIX_X_PORT = int(os.environ.get('PROXY_FIX_X_PORT', '1' if TRUST_PROXY_HEADERS else '0'))
    PROXY_FIX_X_PREFIX = int(os.environ.get('PROXY_FIX_X_PREFIX', '0'))

    # Response security headers.
    SECURITY_HEADERS_ENABLED = os.environ.get('SECURITY_HEADERS_ENABLED', '1' if ENV == 'production' else '0') == '1'
    REFERRER_POLICY = os.environ.get('REFERRER_POLICY', 'strict-origin-when-cross-origin')
    HSTS_SECONDS = int(os.environ.get('HSTS_SECONDS', '31536000' if ENV == 'production' else '0'))

    # CSP hardening
    STRICT_CSP_ENABLED = os.environ.get('STRICT_CSP_ENABLED', '1' if ENV == 'production' else '0') == '1'
    # Keep this disabled only during migration off inline event attributes.
    STRICT_CSP_ALLOW_ATTR_INLINE = os.environ.get('STRICT_CSP_ALLOW_ATTR_INLINE', '0') == '1'
    STRICT_CSP_REPORT_ONLY = os.environ.get('STRICT_CSP_REPORT_ONLY', '0') == '1'
    # Optional: absolute report endpoint URL.
    CSP_REPORT_URI = os.environ.get('CSP_REPORT_URI', '').strip()
    # Allow direct web-hosted videos/embeds from any source (less strict).
    ALLOW_ALL_WEB_VIDEO_SOURCES = os.environ.get('ALLOW_ALL_WEB_VIDEO_SOURCES', '1') == '1'

    # Login CAPTCHA (Google reCAPTCHA v2)
    RECAPTCHA_SITE_KEY = os.environ.get('RECAPTCHA_SITE_KEY', '')
    RECAPTCHA_SECRET_KEY = os.environ.get('RECAPTCHA_SECRET_KEY', '')
    RECAPTCHA_ENABLED = os.environ.get(
        'RECAPTCHA_ENABLED',
        '1' if RECAPTCHA_SITE_KEY and RECAPTCHA_SECRET_KEY else '0'
    ) == '1'
    
    # Uploads
    UPLOAD_FOLDER = os.path.join(BASE_DIR, 'app', 'static', 'uploads')
    MAX_CONTENT_LENGTH = 500 * 1024 * 1024 
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif',
                          'mp4', 'mov', 'webm', 'mp3', 'wav', 'pdf',
                          'ttf', 'otf', 'woff', 'woff2', 'x-font-ttf', 'x-font-opentype'}

    # --- CLOUDFLARE R2 CONFIGURATION ---
    # Using .get() with a fallback empty string "" prevents 'NoneType' errors
    R2_ACCOUNT_ID = os.environ.get('R2_ACCOUNT_ID', "")
    R2_BUCKET_NAME = os.environ.get('R2_BUCKET_NAME', "")
    R2_ACCESS_KEY = os.environ.get('R2_ACCESS_KEY', "")
    R2_SECRET_KEY = os.environ.get('R2_SECRET_KEY', "")
    R2_ENDPOINT = os.environ.get('R2_ENDPOINT', "")
    R2_PUBLIC_DOMAIN = os.environ.get('R2_PUBLIC_DOMAIN', "")

    # Comma-separated origins. Empty means same-origin only.
    _socketio_origins_raw = os.environ.get('SOCKETIO_CORS_ALLOWED_ORIGINS', '').strip()
    SOCKETIO_CORS_ALLOWED_ORIGINS = [o.strip() for o in _socketio_origins_raw.split(',') if o.strip()] if _socketio_origins_raw else []
    SOCKETIO_PING_INTERVAL = int(os.environ.get('SOCKETIO_PING_INTERVAL', '5'))
    SOCKETIO_PING_TIMEOUT = int(os.environ.get('SOCKETIO_PING_TIMEOUT', '10'))

    @staticmethod
    def r2_origin():
        raw = (Config.R2_PUBLIC_DOMAIN or '').strip()
        if not raw:
            return ''
        parsed = urlparse(raw if '://' in raw else f"https://{raw}")
        if not parsed.scheme or not parsed.netloc:
            return ''
        return f"{parsed.scheme}://{parsed.netloc}"
