from flask import Flask
from flask import request, session, g
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_socketio import SocketIO
from flask_login import LoginManager
from flask_login import current_user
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

    # Existing compatibility: moderation payload column.
    if _table_exists('moderation_item'):
        moderation_cols = _column_names('moderation_item')
        if 'payload_json' not in moderation_cols:
            payload_type = "JSONB" if dialect == 'postgresql' else "JSON"
            db.session.execute(text(f"ALTER TABLE moderation_item ADD COLUMN payload_json {payload_type}"))
            db.session.commit()

    # Additive columns introduced after initial schema bootstrapping.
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
    login_manager.session_protection = 'strong'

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
