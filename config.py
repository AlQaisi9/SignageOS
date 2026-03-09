import os
from dotenv import load_dotenv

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

    # Session hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.environ.get('SESSION_COOKIE_SAMESITE', 'Lax')
    SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', '1' if ENV == 'production' else '0') == '1'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = os.environ.get('REMEMBER_COOKIE_SAMESITE', 'Lax')
    REMEMBER_COOKIE_SECURE = os.environ.get('REMEMBER_COOKIE_SECURE', '1' if ENV == 'production' else '0') == '1'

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
                          'mp4', 'mov', 'webm', 'pdf',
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
