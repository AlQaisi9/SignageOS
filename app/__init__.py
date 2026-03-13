from flask import Flask
from flask import request, session, g, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_socketio import SocketIO
from flask_login import LoginManager
from flask_login import current_user
from flask_login import logout_user
from werkzeug.security import generate_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from sqlalchemy import text
from secrets import token_urlsafe
from hmac import compare_digest
from config import Config

# Initialize Extensions
db = SQLAlchemy()
migrate = Migrate()
socketio = SocketIO()
login_manager = LoginManager()


def _ensure_legacy_schema_compat():
    """
    Backfill columns that were added after initial table creation.
    This keeps existing installs bootable without requiring immediate manual migrations
    for additive columns.
    """
    engine = db.engine
    dialect = engine.dialect.name
    if dialect not in {'sqlite', 'postgresql'}:
        return

    def _table_exists(table_name):
        if dialect == 'sqlite':
            return db.session.execute(
                text(f"SELECT name FROM sqlite_master WHERE type='table' AND name='{table_name}'")
            ).first()
        # PostgreSQL
        return db.session.execute(
            text("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = current_schema() AND table_name = :table_name
            """),
            {'table_name': table_name}
        ).first()

    def _column_names(table_name):
        if dialect == 'sqlite':
            cols = db.session.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            return {row[1] for row in cols}
        # PostgreSQL
        cols = db.session.execute(
            text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = :table_name
            """),
            {'table_name': table_name}
        ).fetchall()
        return {row[0] for row in cols}

    def _ensure_table(table_name, create_sql):
        if _table_exists(table_name):
            return
        db.session.execute(text(create_sql))
        db.session.commit()

    # Existing compatibility: moderation payload column.
    if _table_exists('moderation_item'):
        moderation_cols = _column_names('moderation_item')
        if 'payload_json' not in moderation_cols:
            payload_type = "JSONB" if dialect == 'postgresql' else "JSON"
            db.session.execute(text(f"ALTER TABLE moderation_item ADD COLUMN payload_json {payload_type}"))
            db.session.commit()

    # Additive columns introduced after initial schema bootstrapping.
    if _table_exists('user'):
        user_cols = _column_names('user')
        if 'email' not in user_cols:
            db.session.execute(text("ALTER TABLE \"user\" ADD COLUMN email VARCHAR(255)"))
            db.session.commit()
        if 'first_name' not in user_cols:
            db.session.execute(text("ALTER TABLE \"user\" ADD COLUMN first_name VARCHAR(100)"))
            db.session.commit()
        if 'last_name' not in user_cols:
            db.session.execute(text("ALTER TABLE \"user\" ADD COLUMN last_name VARCHAR(100)"))
            db.session.commit()
        if 'account_active' not in user_cols:
            account_active_type = "BOOLEAN" if dialect == 'postgresql' else "INTEGER"
            account_active_true = "TRUE" if dialect == 'postgresql' else "1"
            db.session.execute(
                text(f"ALTER TABLE \"user\" ADD COLUMN account_active {account_active_type} NOT NULL DEFAULT {account_active_true}")
            )
            db.session.commit()
        if 'two_factor_enabled' not in user_cols:
            two_factor_type = "BOOLEAN" if dialect == 'postgresql' else "INTEGER"
            two_factor_true = "TRUE" if dialect == 'postgresql' else "1"
            db.session.execute(
                text(f"ALTER TABLE \"user\" ADD COLUMN two_factor_enabled {two_factor_type} NOT NULL DEFAULT {two_factor_true}")
            )
            db.session.commit()
        if 'session_version' not in user_cols:
            db.session.execute(text("ALTER TABLE \"user\" ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1"))
            db.session.commit()
        try:
            if dialect == 'sqlite':
                db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_user_email ON \"user\"(email)"))
            else:
                db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_user_email ON \"user\"(email)"))
            db.session.commit()
        except Exception:
            db.session.rollback()
        try:
            db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_user_account_active ON \"user\"(account_active)"))
            db.session.commit()
        except Exception:
            db.session.rollback()

    if _table_exists('screen'):
        screen_cols = _column_names('screen')
        if 'music_sequence_id' not in screen_cols:
            db.session.execute(text("ALTER TABLE screen ADD COLUMN music_sequence_id INTEGER"))
            db.session.commit()

    if _table_exists('screen_group'):
        group_cols = _column_names('screen_group')
        if 'music_sequence_id' not in group_cols:
            db.session.execute(text("ALTER TABLE screen_group ADD COLUMN music_sequence_id INTEGER"))
            db.session.commit()

    json_type = "JSONB" if dialect == 'postgresql' else "JSON"
    bool_type = "BOOLEAN" if dialect == 'postgresql' else "INTEGER"
    bool_false = "FALSE" if dialect == 'postgresql' else "0"
    bool_true = "TRUE" if dialect == 'postgresql' else "1"
    ts_default = "NOW()" if dialect == 'postgresql' else "CURRENT_TIMESTAMP"
    fk_user = "REFERENCES \"user\"(id)"
    pk_col = "SERIAL PRIMARY KEY" if dialect == 'postgresql' else "INTEGER PRIMARY KEY AUTOINCREMENT"

    _ensure_table(
        'backup_code',
        f"""
        CREATE TABLE backup_code (
            id {pk_col},
            user_id INTEGER NOT NULL {fk_user},
            code_hash VARCHAR(255) NOT NULL,
            batch_id VARCHAR(64) NOT NULL,
            created_at TIMESTAMP DEFAULT {ts_default},
            used_at TIMESTAMP NULL
        )
        """
    )
    _ensure_table(
        'otp_attempt',
        f"""
        CREATE TABLE otp_attempt (
            id {pk_col},
            ip_address VARCHAR(64) NOT NULL,
            user_id INTEGER NULL {fk_user},
            purpose VARCHAR(64) NOT NULL,
            success {bool_type} NOT NULL DEFAULT {bool_false},
            created_at TIMESTAMP DEFAULT {ts_default}
        )
        """
    )
    _ensure_table(
        'email_template',
        f"""
        CREATE TABLE email_template (
            id {pk_col},
            key VARCHAR(80) NOT NULL UNIQUE,
            subject_template VARCHAR(255) NOT NULL,
            html_template TEXT NULL,
            text_template TEXT NOT NULL,
            is_active {bool_type} NOT NULL DEFAULT {bool_true},
            updated_by INTEGER NULL {fk_user},
            updated_at TIMESTAMP DEFAULT {ts_default}
        )
        """
    )
    _ensure_table(
        'app_setting',
        f"""
        CREATE TABLE app_setting (
            id {pk_col},
            key VARCHAR(120) NOT NULL UNIQUE,
            value_json {json_type} NULL,
            updated_by INTEGER NULL {fk_user},
            updated_at TIMESTAMP DEFAULT {ts_default}
        )
        """
    )
    _ensure_table(
        'notification',
        f"""
        CREATE TABLE notification (
            id {pk_col},
            recipient_id INTEGER NOT NULL {fk_user},
            actor_id INTEGER NULL {fk_user},
            category VARCHAR(64) NOT NULL,
            event_key VARCHAR(80) NOT NULL,
            title VARCHAR(180) NOT NULL,
            message TEXT NOT NULL,
            action_url VARCHAR(255) NULL,
            payload_json {json_type} NULL,
            read_at TIMESTAMP NULL,
            created_at TIMESTAMP DEFAULT {ts_default}
        )
        """
    )
    _ensure_table(
        'notification_preference',
        f"""
        CREATE TABLE notification_preference (
            id {pk_col},
            user_id INTEGER NOT NULL {fk_user},
            category VARCHAR(64) NOT NULL,
            channel VARCHAR(16) NOT NULL DEFAULT 'both',
            updated_at TIMESTAMP DEFAULT {ts_default}
        )
        """
    )

    try:
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_backup_code_user_id ON backup_code(user_id)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_backup_code_batch_id ON backup_code(batch_id)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_backup_code_used_at ON backup_code(used_at)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_otp_attempt_ip_address ON otp_attempt(ip_address)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_otp_attempt_user_id ON otp_attempt(user_id)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_otp_attempt_purpose ON otp_attempt(purpose)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_otp_attempt_created_at ON otp_attempt(created_at)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_otp_attempt_success ON otp_attempt(success)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_email_template_key ON email_template(key)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_email_template_is_active ON email_template(is_active)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_app_setting_key ON app_setting(key)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_recipient_id ON notification(recipient_id)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_actor_id ON notification(actor_id)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_category ON notification(category)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_event_key ON notification(event_key)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_read_at ON notification(read_at)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_created_at ON notification(created_at)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_recipient_created ON notification(recipient_id, created_at)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_recipient_read ON notification(recipient_id, read_at)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_pref_user_id ON notification_preference(user_id)"))
        db.session.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_pref_category ON notification_preference(category)"))
        db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_notification_pref_user_category ON notification_preference(user_id, category)"))
        db.session.commit()
    except Exception:
        db.session.rollback()

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    if app.config.get('TRUST_PROXY_HEADERS'):
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=app.config.get('PROXY_FIX_X_FOR', 1),
            x_proto=app.config.get('PROXY_FIX_X_PROTO', 1),
            x_host=app.config.get('PROXY_FIX_X_HOST', 1),
            x_port=app.config.get('PROXY_FIX_X_PORT', 1),
            x_prefix=app.config.get('PROXY_FIX_X_PREFIX', 0)
        )

    # Init Libs
    db.init_app(app)
    
    # async_mode='eventlet' is critical for performance in production
    socketio.init_app(
        app,
        cors_allowed_origins=app.config.get('SOCKETIO_CORS_ALLOWED_ORIGINS', []),
        async_mode='eventlet',
        ping_interval=app.config.get('SOCKETIO_PING_INTERVAL', 5),
        ping_timeout=app.config.get('SOCKETIO_PING_TIMEOUT', 10)
    )
    login_manager.init_app(app)
    migrate.init_app(app, db)
    login_manager.login_view = 'auth.login'
    # `strong` is too aggressive for modern browsers and device emulation because
    # UA/client hints can shift between navigations and invalidate healthy sessions.
    login_manager.session_protection = app.config.get('LOGIN_SESSION_PROTECTION', 'basic')

    @app.context_processor
    def inject_csrf_token():
        def csrf_token():
            token = session.get('_csrf_token')
            if not token:
                token = token_urlsafe(32)
                session['_csrf_token'] = token
            return token
        def csp_nonce():
            return getattr(g, 'csp_nonce', '')
        return {'csrf_token': csrf_token, 'csp_nonce': csp_nonce}

    @app.before_request
    def assign_csp_nonce():
        g.csp_nonce = token_urlsafe(24)

    @app.before_request
    def csrf_protect():
        if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
            return

        # Keep public form submissions unaffected.
        if request.endpoint in {'main.public_survey'}:
            return

        if not current_user.is_authenticated:
            return

        submitted = request.form.get('_csrf_token') or request.headers.get('X-CSRFToken')
        expected = session.get('_csrf_token')
        if not submitted or not expected or not compare_digest(submitted, expected):
            return ("CSRF validation failed", 400)

    @app.before_request
    def enforce_auth_state():
        if request.endpoint == 'static':
            return
        if not current_user.is_authenticated:
            return
        if request.endpoint == 'auth.logout':
            return

        if not bool(getattr(current_user, 'account_active', True)):
            logout_user()
            session.clear()
            flash('Your account has been deactivated. Please contact an administrator.', 'warning')
            return redirect(url_for('auth.login'))

        expected_version = int(getattr(current_user, 'session_version', 1) or 1)
        seen_version = int(session.get('auth_session_version', expected_version) or expected_version)
        if seen_version != expected_version:
            logout_user()
            session.clear()
            flash('Your session was updated. Please sign in again.', 'info')
            return redirect(url_for('auth.login'))

    @app.after_request
    def add_security_headers(response):
        if not app.config.get('SECURITY_HEADERS_ENABLED'):
            return response

        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        response.headers.setdefault('Referrer-Policy', app.config.get('REFERRER_POLICY', 'strict-origin-when-cross-origin'))
        response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')

        hsts_seconds = int(app.config.get('HSTS_SECONDS', 0) or 0)
        if hsts_seconds > 0 and request.is_secure:
            response.headers.setdefault('Strict-Transport-Security', f'max-age={hsts_seconds}; includeSubDomains')

        if app.config.get('STRICT_CSP_ENABLED'):
            nonce = getattr(g, 'csp_nonce', '')
            script_src = [
                "'self'",
                f"'nonce-{nonce}'",
                "https://cdn.jsdelivr.net",
                "https://cdnjs.cloudflare.com",
                "https://www.google.com",
                "https://www.gstatic.com",
                "https://www.recaptcha.net",
                "https://www.youtube.com",
            ]
            style_src = [
                "'self'",
                "'unsafe-inline'",
                "https://cdn.jsdelivr.net",
                "https://cdnjs.cloudflare.com",
            ]
            frame_src = [
                "'self'",
                "https://www.youtube.com",
                "https://www.youtube-nocookie.com",
                "https://www.google.com",
                "https://www.recaptcha.net",
            ]
            connect_src = [
                "'self'",
                "https://*.supabase.co",
                "wss:",
                "ws:",
            ]
            if app.config.get('ALLOW_ALL_WEB_VIDEO_SOURCES', False):
                # Open mode for direct web videos/embeds from arbitrary sites.
                frame_src.extend(["https:", "http:"])
                connect_src.extend(["https:", "http:"])
            r2_origin = Config.r2_origin()
            if r2_origin:
                connect_src.append(r2_origin)

            directives = {
                "default-src": ["'self'"],
                "base-uri": ["'self'"],
                "object-src": ["'none'"],
                "frame-ancestors": ["'self'"],
                "form-action": ["'self'"],
                "script-src": script_src,
                "style-src": style_src,
                "img-src": ["'self'", "data:", "blob:", "https:"],
                "font-src": ["'self'", "data:", "https://cdn.jsdelivr.net", "https://cdnjs.cloudflare.com"],
                "media-src": ["'self'", "blob:", "https:", "http:"],
                "connect-src": connect_src,
                "frame-src": frame_src,
                "worker-src": ["'self'", "blob:"],
            }
            if app.config.get('STRICT_CSP_ALLOW_ATTR_INLINE', True):
                directives["script-src-attr"] = ["'unsafe-inline'"]
            else:
                directives["script-src-attr"] = ["'none'"]
            if app.config.get('ENV') == 'production':
                directives["upgrade-insecure-requests"] = []
            report_uri = (app.config.get('CSP_REPORT_URI') or '').strip()
            if report_uri:
                directives["report-uri"] = [report_uri]

            csp_value = "; ".join(
                f"{k} {' '.join(v)}".rstrip()
                for k, v in directives.items()
            )
            header_name = "Content-Security-Policy-Report-Only" if app.config.get('STRICT_CSP_REPORT_ONLY') else "Content-Security-Policy"
            response.headers[header_name] = csp_value

        return response

    with app.app_context():
        # Import Models to ensure they are registered with SQLAlchemy
        from app import models
        
        # Import Blueprints
        from app.auth import auth_bp
        from app.main import main_bp
        from app.auth.routes import oauth as auth_oauth

        if auth_oauth is not None:
            auth_oauth.init_app(app)
        
        # Import Socket Events to register handlers
        from app import sockets

        # Register Blueprints
        app.register_blueprint(auth_bp)
        app.register_blueprint(main_bp)

        # Create Tables & Seed Data
        db.create_all()
        _ensure_legacy_schema_compat()
#        seed_data()

    return app

#def seed_data():
#    """Pre-populates DB with Admin, Ticker, and Departments."""
#    from app.models import User, Ticker, Department
#    
#    # 1. Default Ticker
#    if not Ticker.query.get(1):
#        db.session.add(Ticker(id=1, message="Welcome to University of Dubai Signage", is_active=True))
#        
#    # 2. Default Super Admin
#    if not User.query.filter_by(username='admin').first():
#        print("⚡ Creating Default Super Admin (admin/admin)...")
#        admin = User(
#            username='admin',
#            password_hash=generate_password_hash('admin'),
#            role='super_admin'
#        )
#        db.session.add(admin)
#
#    # 3. Seed University Departments
#    dept_list = [
#        # Academic Colleges
#        "Dubai Business School",
#        "College of Engineering & IT",
#        "College of Law",
#        
#        # Administrative
#        "Admissions/Enrollment",
#        "Alumni Relations / Career Development / Internships",
#        "External and International Relations",
#        "Facilities Services",
#        "Finance",
#        "Health Center",
#        "Human Resources",
#        "Information Technology",
#        "Library and Learning Resources",
#        "Marketing Department",
#        "Vice President for Academic Affairs Office",
#        "Procurement and Logistics",
#        "Quality Assurance & Institutional Effectiveness (QAIE)",
#        "Research and Graduate Studies",
#        "Student Services",
#        "University of Dubai Students’ Union (UDSU)"
#    ]
#
#    print("⚡ Seeding Departments...")
#    for name in dept_list:
#        if not Department.query.filter_by(name=name).first():
#            db.session.add(Department(name=name))
#    
#    db.session.commit()
#    print("✅ Seeding Complete.")
#    
#    db.session.commit()
