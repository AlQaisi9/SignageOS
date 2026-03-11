from app import db
from flask_login import UserMixin
from datetime import datetime

# ==========================================
# 1. AUTHENTICATION & HIERARCHY
# ==========================================

class Department(db.Model):
    """Departments allow isolating content (e.g., HR can't touch Engineering screens)."""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), unique=True, nullable=False)
    # Relationships
    users = db.relationship('User', backref='department', lazy=True)
    screens = db.relationship('Screen', backref='department', lazy=True)
    groups = db.relationship('ScreenGroup', backref='department', lazy=True)

class User(UserMixin, db.Model):
    """
    Roles:
    - 'super_admin': Full access.
    - 'dept_admin': Access only to own dept.
    - 'uploader': Contributor role (can upload, requires approval).
    """
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=True, index=True)
    first_name = db.Column(db.String(100), nullable=True)
    last_name = db.Column(db.String(100), nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    account_active = db.Column(db.Boolean, default=True, nullable=False, index=True)
    two_factor_enabled = db.Column(db.Boolean, default=True, nullable=False)
    session_version = db.Column(db.Integer, default=1, nullable=False)
    role = db.Column(db.String(20), default='uploader') 
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'), nullable=True)

    @property
    def is_active(self):
        return bool(self.account_active)

# ==========================================
# 2. SCREEN MANAGEMENT
# ==========================================

class ScreenGroup(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'))
    
    # Legacy Single Playlist (Keep for fallback)
    playlist_id = db.Column(db.Integer, db.ForeignKey('playlist.id'), nullable=True)

    # --- NEW: MULTI-ZONE FOR GROUPS ---
    layout_config = db.Column(db.JSON, nullable=True) 
    zone_map = db.Column(db.JSON, nullable=True) 
    # ----------------------------------

    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    creator = db.relationship('User', backref='created_groups', lazy=True)

    screens = db.relationship('Screen', backref='group', lazy=True)
    resolution = db.Column(db.String(20), default="1920x1080")
    volume = db.Column(db.Integer, default=100)
    volume_override = db.Column(db.Boolean, default=False)
    music_sequence_id = db.Column(db.Integer, db.ForeignKey('music_sequence.id'), nullable=True)
    music_sequence = db.relationship('MusicSequence', backref='groups', lazy=True, foreign_keys=[music_sequence_id])
    
class Screen(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(50), unique=True, nullable=False, index=True)
    name = db.Column(db.String(50), nullable=False)
    status = db.Column(db.String(20), default='offline')
    last_seen = db.Column(db.DateTime, default=datetime.utcnow)
    
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'))
    group_id = db.Column(db.Integer, db.ForeignKey('screen_group.id'), nullable=True)
    
    # --- CONTENT MAPPING ---
    # Legacy fallback
    playlist_id = db.Column(db.Integer, db.ForeignKey('playlist.id'), nullable=True) 
    
    # Stores: {"zone_1": playlist_id, "zone_2": playlist_id}
    zone_map = db.Column(db.JSON, nullable=True) 
    
    # --- VISUAL CONFIGURATION ---
    # Stores: [{"id": "zone_1", "top": 0, "left": 0, "width": 100, "height": 100, "z_index": 1}]
    layout_config = db.Column(db.JSON, nullable=True) 

    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    creator = db.relationship('User', backref='created_screens', lazy=True)
    resolution = db.Column(db.String(20), default="1920x1080")
    volume = db.Column(db.Integer, default=100)
    volume_override = db.Column(db.Boolean, default=False)
    music_sequence_id = db.Column(db.Integer, db.ForeignKey('music_sequence.id'), nullable=True)
    music_sequence = db.relationship('MusicSequence', backref='screens', lazy=True, foreign_keys=[music_sequence_id])

# ==========================================
# 3. CONTENT MANAGEMENT
# ==========================================

class Playlist(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'), nullable=True)
    
    # TRACK CREATOR
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    creator = db.relationship('User', backref='playlists', lazy=True)

    items = db.relationship('PlaylistItem', backref='playlist', cascade="all, delete-orphan", lazy=True)

    # RELATIONSHIPS TO TRACK USAGE
    screens = db.relationship('Screen', backref='playlist', lazy=True)
    groups = db.relationship('ScreenGroup', backref='assigned_playlist', lazy=True)

class MusicSequence(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    loop_enabled = db.Column(db.Boolean, default=True)

    creator = db.relationship('User', backref='music_sequences', lazy=True)
    items = db.relationship('MusicSequenceItem', backref='music_sequence', cascade="all, delete-orphan", lazy=True)

class MediaFolder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Hierarchy (Optional: simpler to just have 1 level for now, but this supports nesting)
    parent_id = db.Column(db.Integer, db.ForeignKey('media_folder.id'), nullable=True)
    subfolders = db.relationship('MediaFolder', 
                               backref=db.backref('parent', remote_side=[id]), 
                               lazy=True)
    # Items in this folder
    media_items = db.relationship('Media', backref='folder', lazy=True)

    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'), nullable=True)
    creator = db.relationship('User', backref='folders', lazy=True)
    
class Media(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    
    # We now track the "Display Name" separately from the actual disk filename
    filename = db.Column(db.String(255), nullable=False) # Actual file on disk (e.g. "image_1.jpg")
    name = db.Column(db.String(255), nullable=False)     # User visible name (e.g. "Summer Promo")
    
    file_type = db.Column(db.String(20))
    size = db.Column(db.Integer)
    status = db.Column(db.String(20), default='approved')
    uploaded_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Folder Association
    folder_id = db.Column(db.Integer, db.ForeignKey('media_folder.id'), nullable=True)

    # ENSURE RELATIONSHIP EXISTS ---
    uploaded_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    uploader = db.relationship('User', backref='media', lazy=True)

class MusicSequenceItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    music_sequence_id = db.Column(db.Integer, db.ForeignKey('music_sequence.id'), nullable=False)
    media_id = db.Column(db.Integer, db.ForeignKey('media.id'), nullable=False)
    item_order = db.Column(db.Integer, nullable=False)
    start_offset_sec = db.Column(db.Float, default=0.0)
    end_offset_sec = db.Column(db.Float, nullable=True)
    fade_in_sec = db.Column(db.Float, default=0.0)
    fade_out_sec = db.Column(db.Float, default=0.0)

    media = db.relationship('Media', backref='music_sequence_items')

class PlaylistItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    playlist_id = db.Column(db.Integer, db.ForeignKey('playlist.id'), nullable=False)
    
    # Allow linking to Media OR Survey
    media_id = db.Column(db.Integer, db.ForeignKey('media.id'), nullable=True)
    survey_id = db.Column(db.Integer, db.ForeignKey('survey.id'), nullable=True) # <--- NEW
    
    item_order = db.Column(db.Integer, nullable=False)
    duration = db.Column(db.Integer, default=10)

    # SCHEDULING FIELDS
    # If these are Null, the item plays 24/7 (Always On)
    start_date = db.Column(db.Date, nullable=True)      # e.g., 2023-12-01
    end_date = db.Column(db.Date, nullable=True)        # e.g., 2023-12-31
    start_time = db.Column(db.Time, nullable=True)      # e.g., 09:00:00
    end_time = db.Column(db.Time, nullable=True)        # e.g., 17:00:00
    days_of_week = db.Column(db.String(20), default="0,1,2,3,4,5,6") # 0=Sun, 1=Mon...

    # Relationships
    media = db.relationship('Media', backref='playlist_items')
    survey = db.relationship('Survey', backref='playlist_items') # <--- NEW
    
class Survey(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Store questions as a JSON list 
    # Example: [{'id': 1, 'text': 'Rate us', 'type': 'rating'}, {'id': 2, 'text': 'Email', 'type': 'email'}]
    questions = db.Column(db.JSON, nullable=False)

    # TRACK CREATOR
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    creator = db.relationship('User', backref='surveys', lazy=True)

    responses = db.relationship('SurveyResponse', backref='survey', lazy=True, cascade="all, delete-orphan")

class SurveyResponse(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    survey_id = db.Column(db.Integer, db.ForeignKey('survey.id'), nullable=False)
    respondent_name = db.Column(db.String(100))
    respondent_email = db.Column(db.String(100))
    
    # Store answers as JSON 
    # Example: {'1': '5 Stars', '2': 'comments'}
    answers = db.Column(db.JSON, nullable=False)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow)

# ==========================================
# 4. UTILITIES
# ==========================================

class Ticker(db.Model):
    """Scrolling news text at bottom"""
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=False)

# ==========================================
# 5. TEMPLATE DESIGNER
# ==========================================
class Template(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    width = db.Column(db.Integer, default=1920)
    height = db.Column(db.Integer, default=1080)
    
    # JSON array of layer objects (type, x, y, width, height, content, color, etc.)
    layout_json = db.Column(db.JSON, nullable=True) 
    
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    creator = db.relationship('User', backref='designed_templates', lazy=True)

# ==========================================
# 6. MODERATION QUEUE
# ==========================================
class ModerationItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    entity_type = db.Column(db.String(20), nullable=False)  # playlist | survey | template
    entity_id = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default='pending', nullable=False)  # pending | approved | rejected
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    payload_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    reviewed_at = db.Column(db.DateTime, nullable=True)

    creator = db.relationship('User', foreign_keys=[created_by], backref='created_moderation_items', lazy=True)
    reviewer = db.relationship('User', foreign_keys=[reviewed_by], backref='reviewed_moderation_items', lazy=True)

    __table_args__ = (
        db.UniqueConstraint('entity_type', 'entity_id', name='uq_moderation_entity'),
    )

# ==========================================
# 7. ACTIVITY LOGS
# ==========================================
class ActivityLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    username = db.Column(db.String(100), nullable=True)
    role = db.Column(db.String(30), nullable=True)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'), nullable=True, index=True)

    action = db.Column(db.String(120), nullable=False, default='request')
    method = db.Column(db.String(10), nullable=False)
    endpoint = db.Column(db.String(150), nullable=True, index=True)
    path = db.Column(db.String(300), nullable=False, index=True)
    status_code = db.Column(db.Integer, nullable=True, index=True)

    ip_address = db.Column(db.String(64), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)
    details_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', backref='activity_logs', lazy=True)
    department = db.relationship('Department', backref='activity_logs', lazy=True)


class LoginAttempt(db.Model):
    """Durable login-throttle tracker shared across workers/processes."""
    id = db.Column(db.Integer, primary_key=True)
    ip_address = db.Column(db.String(64), nullable=False, index=True)
    username_norm = db.Column(db.String(100), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class OtpChallenge(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    purpose = db.Column(db.String(40), nullable=False, index=True)  # login | password_change
    code_hash = db.Column(db.String(255), nullable=False)
    payload_json = db.Column(db.JSON, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    attempts_remaining = db.Column(db.Integer, default=5, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    consumed_at = db.Column(db.DateTime, nullable=True, index=True)

    user = db.relationship('User', backref='otp_challenges', lazy=True)


class BackupCode(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    code_hash = db.Column(db.String(255), nullable=False)
    batch_id = db.Column(db.String(64), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    used_at = db.Column(db.DateTime, nullable=True, index=True)

    user = db.relationship('User', backref='backup_codes', lazy=True)


class OtpAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ip_address = db.Column(db.String(64), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    purpose = db.Column(db.String(64), nullable=False, index=True)
    success = db.Column(db.Boolean, default=False, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', backref='otp_attempts', lazy=True)


class EmailTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(80), unique=True, nullable=False, index=True)
    subject_template = db.Column(db.String(255), nullable=False)
    html_template = db.Column(db.Text, nullable=True)
    text_template = db.Column(db.Text, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False, index=True)
    updated_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    updater = db.relationship('User', backref='updated_email_templates', lazy=True)


class AppSetting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(120), unique=True, nullable=False, index=True)
    value_json = db.Column(db.JSON, nullable=True)
    updated_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    updater = db.relationship('User', backref='updated_app_settings', lazy=True)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    category = db.Column(db.String(64), nullable=False, index=True)
    event_key = db.Column(db.String(80), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    message = db.Column(db.Text, nullable=False)
    action_url = db.Column(db.String(255), nullable=True)
    payload_json = db.Column(db.JSON, nullable=True)
    read_at = db.Column(db.DateTime, nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    recipient = db.relationship('User', foreign_keys=[recipient_id], backref='notifications', lazy=True)
    actor = db.relationship('User', foreign_keys=[actor_id], backref='triggered_notifications', lazy=True)


class NotificationPreference(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    category = db.Column(db.String(64), nullable=False, index=True)
    channel = db.Column(db.String(16), nullable=False, default='both')
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = db.relationship('User', backref='notification_preferences', lazy=True)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'category', name='uq_notification_pref_user_category'),
    )
