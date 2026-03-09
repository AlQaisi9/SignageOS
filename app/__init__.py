from flask import Flask
from flask import request, session
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_socketio import SocketIO
from flask_login import LoginManager
from flask_login import current_user
from werkzeug.security import generate_password_hash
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
    This keeps existing SQLite installs bootable without a manual migration step.
    """
    engine = db.engine
    if engine.dialect.name != 'sqlite':
        return

    # Table may not exist on a fresh DB before create_all.
    table_exists = db.session.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name='moderation_item'")
    ).first()
    if not table_exists:
        return

    cols = db.session.execute(text("PRAGMA table_info(moderation_item)")).fetchall()
    col_names = {row[1] for row in cols}

    if 'payload_json' not in col_names:
        db.session.execute(text("ALTER TABLE moderation_item ADD COLUMN payload_json JSON"))
        db.session.commit()

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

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

    @app.context_processor
    def inject_csrf_token():
        def csrf_token():
            token = session.get('_csrf_token')
            if not token:
                token = token_urlsafe(32)
                session['_csrf_token'] = token
            return token
        return {'csrf_token': csrf_token}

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
