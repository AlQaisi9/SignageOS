import os
import re
import uuid
import hashlib
import shutil
import io
import requests
import pandas as pd
from flask import send_file
import subprocess  # nosec B404
import imageio_ffmpeg
import json
from urllib.parse import quote_plus, urlparse
from datetime import datetime
from flask import render_template, request, redirect, url_for, flash, jsonify, current_app, abort, session
from flask_login import login_required, current_user
from app import db, socketio
from app.main import main_bp
from werkzeug.utils import secure_filename
from app.models import (Screen, ScreenGroup, Playlist,
                        PlaylistItem, Media, Ticker, User,
                        Department, MediaFolder, Survey,
                        SurveyResponse, Template, ModerationItem, ActivityLog,
                        MusicSequence, MusicSequenceItem, BackupCode, EmailTemplate, AppSetting,
                        Notification)
from app.utils import (
    process_upload,
    extract_youtube_id,
    build_screen_access_token,
    is_valid_screen_access_token,
    build_template_access_token,
    is_valid_template_access_token,
)
from app.activity import log_activity
from werkzeug.security import generate_password_hash, check_password_hash
from collections import Counter
from sqlalchemy.orm.attributes import flag_modified
import boto3
from botocore.exceptions import NoCredentialsError
from config import Config
from app.security import (
    normalize_email,
    is_valid_email,
    issue_otp_challenge,
    verify_otp_challenge,
    send_templated_email,
    check_otp_verify_rate_limit,
    check_otp_resend_rate_limit,
    record_otp_attempt,
    generate_backup_codes_for_user,
    get_backup_code_summary,
    get_email_template_keys,
    get_email_template_entry,
    update_email_template,
    reset_email_template,
    render_email_template,
    get_email_branding,
    update_email_branding,
)
from app.notifications import (
    NOTIFICATION_CATEGORIES,
    dispatch_notifications,
    get_notification_settings_for_user,
    update_notification_settings,
)

try:
    import magic
except Exception:  # pragma: no cover
    magic = None

TEMPLATE_MEDIA_PREFIX = "__TEMPLATE__:"
DEFAULT_PAGE_SIZE = 12
ALLOWED_USER_ROLES = {'uploader', 'dept_admin', 'super_admin'}


def _otp_enabled():
    return bool(current_app.config.get('OTP_ENABLED', True))


def _clear_profile_otp_state():
    session.pop('profile_password_otp_pending', None)
    session.pop('profile_backup_codes_otp_pending', None)
    session.pop('profile_2fa_disable_otp_pending', None)


def hash_password_secure(password: str) -> str:
    return generate_password_hash(password, method='scrypt')


def validate_password_strength(password: str):
    value = (password or '').strip()
    if len(value) < 10:
        return "Password must be at least 10 characters."
    if not re.search(r'[A-Z]', value):
        return "Password must include at least one uppercase letter."
    if not re.search(r'[a-z]', value):
        return "Password must include at least one lowercase letter."
    if not re.search(r'\d', value):
        return "Password must include at least one number."
    if not re.search(r'[^A-Za-z0-9]', value):
        return "Password must include at least one symbol."
    return None

def secure_filename_arabic(filename):
    # 1. Replace spaces and multiple underscores with a single underscore
    name = re.sub(r'\s+', '_', filename)
    
    # 2. Allow Alphanumeric, Arabic characters (\u0600-\u06FF), dots, dashes, and underscores
    # Everything else is stripped
    name = re.sub(r'[^\u0600-\u06FFa-zA-Z0-9._-]', '', name)
    
    # 3. Strip leading/trailing dots or underscores for security
    return name.strip('._')

# ========================================================
#  HELPERS: R2 / CLOUDFLARE STORAGE
# ========================================================

def get_r2_client():
    return boto3.client(
        's3',
        endpoint_url=Config.R2_ENDPOINT,
        aws_access_key_id=Config.R2_ACCESS_KEY,
        aws_secret_access_key=Config.R2_SECRET_KEY
    )

def upload_file_to_r2(file_obj, filename, content_type=None):
    try:
        s3 = get_r2_client()
        
        # Determine Content-Type
        if content_type is None:
            # If not provided, try to get it from the file object (Flask style)
            if hasattr(file_obj, 'content_type'):
                content_type = file_obj.content_type
            else:
                # Fallback generic type
                content_type = 'application/octet-stream'

        # Reset file pointer just in case
        file_obj.seek(0)
        
        s3.upload_fileobj(
            file_obj, 
            Config.R2_BUCKET_NAME, 
            filename,
            ExtraArgs={'ContentType': content_type}
        )
        return f"{Config.R2_PUBLIC_DOMAIN}/{filename}"
    except Exception as e:
        print(f"R2 Upload Error: {e}")
        return None

def delete_file_from_r2(filename):
    try:
        s3 = get_r2_client()
        s3.delete_object(Bucket=Config.R2_BUCKET_NAME, Key=filename)
    except Exception as e:
        print(f"R2 Delete Error: {e}")

def get_file_type(filename):
    ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else ''
    if ext in ['jpg', 'jpeg', 'png', 'gif', 'webp']: return 'image'
    if ext in ['mp4', 'mov', 'webm']: return 'video'
    if ext in ['mp3', 'wav']: return 'audio'
    if ext in ['pdf']: return 'pdf'
    if ext in ['ttf', 'otf', 'woff', 'woff2']: return 'font'
    return 'unknown'

@main_bp.context_processor
def inject_config():
    return dict(
        r2_domain=Config.R2_PUBLIC_DOMAIN,
        player_url_for_screen=player_url_for_screen,
    )

# ========================================================
#  HELPERS: PERMISSION & SCOPE CHECKERS
# ========================================================

def can_manage_infrastructure():
    """Returns True if user is Super Admin or Dept Admin."""
    return current_user.role in ['super_admin', 'dept_admin']


def can_view_activity_logs():
    return current_user.role == 'super_admin'


def audit_action(action, details=None, status_code=200):
    log_activity(action=action, details=details, status_code=status_code)


def display_name(user):
    if not user:
        return 'Someone'
    full = f"{(user.first_name or '').strip()} {(user.last_name or '').strip()}".strip()
    return full or user.username or 'Someone'


def get_moderation_recipients_for_user(source_user):
    admins = User.query.filter(User.role.in_(['super_admin', 'dept_admin'])).all()
    recipients = []
    for admin in admins:
        if admin.role == 'super_admin':
            recipients.append(admin.id)
            continue
        if source_user.department_id is None:
            if admin.department_id is None:
                recipients.append(admin.id)
            continue
        if admin.department_id in {None, source_user.department_id}:
            recipients.append(admin.id)
    return sorted(set(recipients))

def create_moderation_item(entity_type, entity_id, force_for_admin=False, payload_json=None):
    """Create/reset pending moderation item. Reopens old records if they exist."""
    if current_user.role in ['super_admin', 'dept_admin'] and not force_for_admin:
        return
    existing = ModerationItem.query.filter_by(entity_type=entity_type, entity_id=entity_id).first()
    if existing:
        existing.status = 'pending'
        existing.created_by = current_user.id
        existing.reviewed_by = None
        existing.reviewed_at = None
        existing.payload_json = payload_json
        existing.created_at = datetime.utcnow()
        return
    db.session.add(ModerationItem(
        entity_type=entity_type,
        entity_id=entity_id,
        status='pending',
        created_by=current_user.id,
        payload_json=payload_json
    ))

def get_pending_entity_ids(entity_type):
    query = ModerationItem.query.filter_by(entity_type=entity_type, status='pending').join(
        User, ModerationItem.created_by == User.id
    )
    if current_user.role == 'dept_admin' and current_user.department_id:
        query = query.filter(User.department_id == current_user.department_id)
    return [row.entity_id for row in query.all()]

def get_entity_moderation_map(entity_type):
    rows = ModerationItem.query.filter_by(entity_type=entity_type).all()
    return {row.entity_id: row for row in rows}

def is_entity_pending(entity_type, entity_id):
    return ModerationItem.query.filter_by(
        entity_type=entity_type,
        entity_id=entity_id,
        status='pending'
    ).first() is not None

def apply_moderation_visibility(query, ModelClass, entity_type):
    """Hide pending items globally, but allow creator to see own pending."""
    if current_user.role in ['super_admin', 'dept_admin']:
        return query

    pending_ids = get_pending_entity_ids(entity_type)
    if not pending_ids:
        return query

    if hasattr(ModelClass, 'created_by'):
        return query.filter(
            db.or_(
                ~ModelClass.id.in_(pending_ids),
                ModelClass.created_by == current_user.id
            )
        )
    return query.filter(~ModelClass.id.in_(pending_ids))

def apply_pending_entity_exclusion(query, ModelClass, entity_type):
    pending_subquery = db.session.query(ModerationItem.entity_id).filter_by(
        entity_type=entity_type,
        status='pending'
    )
    return query.filter(~ModelClass.id.in_(pending_subquery))

def get_authorized_templates():
    query = Template.query
    if current_user.role == 'dept_admin' and current_user.department_id:
        query = query.filter_by(department_id=current_user.department_id)
    elif current_user.role not in ['super_admin', 'dept_admin']:
        query = query.filter_by(created_by=current_user.id)
    return apply_moderation_visibility(query, Template, 'template')

def get_authorized_surveys():
    query = Survey.query
    if current_user.role == 'super_admin' or (current_user.role == 'dept_admin' and current_user.department_id is None):
        return apply_moderation_visibility(query, Survey, 'survey')
    if current_user.role == 'dept_admin' and current_user.department_id:
        query = query.join(User, Survey.created_by == User.id).filter(User.department_id == current_user.department_id)
        return apply_moderation_visibility(query, Survey, 'survey')
    query = query.filter_by(created_by=current_user.id)
    return apply_moderation_visibility(query, Survey, 'survey')

def get_assignable_playlists():
    return apply_pending_entity_exclusion(get_authorized_query(Playlist), Playlist, 'playlist')

def get_assignable_groups():
    return apply_pending_entity_exclusion(get_authorized_query(ScreenGroup), ScreenGroup, 'screen_group')

def get_selectable_templates():
    return apply_pending_entity_exclusion(get_authorized_templates(), Template, 'template')

def get_selectable_surveys(active_only=False):
    query = apply_pending_entity_exclusion(get_authorized_surveys(), Survey, 'survey')
    if active_only:
        query = query.filter(Survey.active.is_(True))
    return query

def get_authorized_music_sequences():
    return apply_moderation_visibility(get_authorized_query(MusicSequence), MusicSequence, 'music_sequence')

def get_assignable_music_sequences():
    return apply_pending_entity_exclusion(get_authorized_music_sequences(), MusicSequence, 'music_sequence')

def get_authorized_audio_media():
    return get_authorized_media().filter(Media.file_type == 'audio')

def normalize_external_web_url(raw_url):
    value = (raw_url or '').strip()
    if not value or len(value) > 2048:
        return None
    if any(ch in value for ch in ['\r', '\n', '\t']):
        return None
    parsed = urlparse(value)
    if parsed.scheme not in ['http', 'https']:
        return None
    if not parsed.netloc:
        return None
    return parsed.geturl()

def build_template_public_url(template_obj, rev=None, external=True):
    params = {
        'id': template_obj.id,
        'token': build_template_access_token(template_obj),
        '_external': external
    }
    if rev is not None:
        params['rev'] = rev
    return url_for('main.render_template_public', **params)

def resolve_screen_by_identifier(screen_identifier):
    screen = Screen.query.filter_by(slug=screen_identifier).first()
    if not screen and str(screen_identifier).isdigit():
        screen = Screen.query.get(int(screen_identifier))
    return screen


def user_can_access_screen(screen):
    if not screen or not current_user.is_authenticated:
        return False
    return get_authorized_query(Screen).filter_by(id=screen.id).first() is not None


def user_can_access_template(template):
    if not template or not current_user.is_authenticated:
        return False
    return get_authorized_templates().filter_by(id=template.id).first() is not None


def initial_media_status_for_user():
    return 'approved' if current_user.role in ['super_admin', 'dept_admin'] else 'pending'

def player_url_for_screen(screen, external=False):
    if not screen:
        return "#"
    return url_for(
        'main.player',
        screen_identifier=screen.slug,
        token=build_screen_access_token(screen),
        _external=external
    )

def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

def sanitize_zone_map_assignments(zone_map):
    if not isinstance(zone_map, dict):
        return zone_map, None

    allowed_playlist_ids = {row.id for row in get_assignable_playlists().all()}
    cleaned = {}
    for key, raw_value in zone_map.items():
        parsed = _safe_int(raw_value)
        cleaned[key] = parsed if parsed and parsed in allowed_playlist_ids else ""

    return cleaned, _safe_int(cleaned.get("zone_1"))

def sanitize_music_sequence_assignment(raw_value):
    parsed = _safe_int(raw_value)
    if not parsed:
        return None
    return parsed if get_assignable_music_sequences().filter_by(id=parsed).first() else None

def check_survey_permission(survey):
    if current_user.role == 'super_admin':
        return True
    if survey.created_by == current_user.id:
        return True
    if current_user.role == 'dept_admin' and current_user.department_id is None:
        return True
    if current_user.department_id:
        creator = User.query.get(survey.created_by)
        if creator and creator.department_id == current_user.department_id:
            return True
    return False

def is_template_media_name(name):
    return bool(name) and name.startswith(TEMPLATE_MEDIA_PREFIX)

def build_template_media_name(template_obj):
    return f"{TEMPLATE_MEDIA_PREFIX}{template_obj.id}:{template_obj.name}"

def extract_template_id_from_media_name(name):
    if not is_template_media_name(name):
        return None
    try:
        body = name[len(TEMPLATE_MEDIA_PREFIX):]
        return int(body.split(':', 1)[0])
    except (ValueError, TypeError):
        return None

def template_layout_revision(layout_json):
    payload = json.dumps(layout_json or {}, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:12]

def get_authorized_query(ModelClass):
    """
    Generic filter for Infrastructure (Screens, Groups, Playlists).
    Logic:
    1. Super Admin -> See All.
    2. Dept Admin (Dept=None) -> See All (Global Admin).
    3. Dept Admin (Dept=X) -> See only items with department_id=X.
    """
    query = ModelClass.query
    
    # Super Admins see everything
    if current_user.role == 'super_admin':
        pass
    elif current_user.role == 'dept_admin':
        # If they are assigned to a specific department, filter by it
        if current_user.department_id:
            query = query.filter_by(department_id=current_user.department_id)
    else:
        # Uploaders/Others -> See only items they created (if model supports created_by)
        if hasattr(ModelClass, 'created_by'):
            query = query.filter(ModelClass.created_by == current_user.id)
        else:
            query = query.filter(db.false())

    if ModelClass == Playlist:
        query = apply_moderation_visibility(query, Playlist, 'playlist')
    elif ModelClass == Screen:
        query = apply_moderation_visibility(query, Screen, 'screen')
    elif ModelClass == ScreenGroup:
        query = apply_moderation_visibility(query, ScreenGroup, 'screen_group')

    return query

def get_authorized_media():
    """Returns a Query for Media filtered by Role & Department."""
    base_query = Media.query.filter_by(status='approved').filter(
        ~Media.name.like(f"{TEMPLATE_MEDIA_PREFIX}%"),
        ~Media.name.like("[Design]%")
    )
    
    if current_user.role == 'super_admin' or (current_user.role == 'dept_admin' and current_user.department_id is None):
        return base_query.order_by(Media.created_at.desc())
    
    if current_user.department_id:
        # See all media from own department
        return base_query.join(User).filter(User.department_id == current_user.department_id).order_by(Media.created_at.desc())
    
    # Uploaders with no dept see only their own
    return base_query.filter_by(uploaded_by=current_user.id).order_by(Media.created_at.desc())

def check_media_permission(media):
    """Returns True if current user is allowed to Edit/Delete this specific media."""
    if current_user.role == 'super_admin': return True
    if media.uploaded_by == current_user.id: return True
    if current_user.department_id:
        uploader = User.query.get(media.uploaded_by)
        if uploader and uploader.department_id == current_user.department_id:
            return True
    return False

# =======================
# DASHBOARD
# =======================

@main_bp.route('/')
def index():
    # If already logged in, you might want to show a "Go to Dashboard" button 
    # instead of a login form on the landing page.
    return render_template('landing.html')

@main_bp.route('/control')
@login_required
def dashboard():
    # 1. Fetch authorized screens only
    screens = get_authorized_query(Screen).all()
    
    total_screens = len(screens)
    online_count = 0
    now = datetime.utcnow()
    
    for s in screens:
        is_online = False
        if s.last_seen:
            if (now - s.last_seen).total_seconds() < 60:
                is_online = True
                online_count += 1
        s.is_online = is_online 

    # 2. Stats (Filtered)
    # Note: Storage is hard to filter by dept efficiently in SQL without complex joins, 
    # so keeping global storage is usually fine, or filter media query.
    storage_bytes = db.session.query(db.func.sum(Media.size)).scalar() or 0
    storage_mb = round(storage_bytes / (1024 * 1024), 2)
    
    groups_count = get_authorized_query(ScreenGroup).count()
    playlists_count = get_authorized_query(Playlist).count()
    
    # 3. Recent Media
    recent_media = get_authorized_media().limit(5).all()
    
    ticker = Ticker.query.get(1)
    
    return render_template('dashboard/index.html', 
                           screens=screens,
                           ticker=ticker,
                           recent_media=recent_media,
                           stats={
                               'total_screens': total_screens,
                               'online': online_count,
                               'offline': total_screens - online_count,
                               'storage_mb': storage_mb,
                               'groups': groups_count,
                               'playlists': playlists_count
                           })

@main_bp.route('/screen/identify/all', methods=['POST'])
@login_required
def identify_all_screens():
    # 1. Fetch all screens (respecting permissions)
    screens = get_authorized_query(Screen).all()
    
    count = 0
    for screen in screens:
        # 2. Emit the event to each screen's specific room
        # We use the existing 'identify_screen' event so the player code doesn't need changing
        socketio.emit('identify_screen', {'name': screen.name}, room=f"screen_{screen.id}")
        count += 1
        
    return jsonify({'status': 'success', 'message': f'Signal sent to {count} screens'})

# =======================
# MEDIA & UPLOADS
# =======================
def _sniff_mime_fallback(header):
    if not header:
        return ''

    if header.startswith(b'\xFF\xD8\xFF'):
        return 'image/jpeg'
    if header.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if header.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if header.startswith(b'RIFF') and len(header) >= 12 and header[8:12] == b'WEBP':
        return 'image/webp'
    if header.startswith(b'%PDF'):
        return 'application/pdf'
    if header.startswith(b'RIFF') and len(header) >= 12 and header[8:12] == b'WAVE':
        return 'audio/wav'
    if header.startswith(b'ID3') or (len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0):
        return 'audio/mpeg'
    if len(header) >= 12 and header[4:8] == b'ftyp':
        brand = header[8:12].lower()
        if brand.startswith(b'qt'):
            return 'video/quicktime'
        return 'video/mp4'
    if header.startswith(b'\x1A\x45\xDF\xA3'):
        return 'video/webm'
    if header.startswith(b'\x00\x01\x00\x00'):
        return 'font/ttf'
    if header.startswith(b'OTTO'):
        return 'font/otf'
    if header.startswith(b'wOFF'):
        return 'font/woff'
    if header.startswith(b'wOF2'):
        return 'font/woff2'
    return ''


def _sniff_mime(header):
    if magic is not None:
        try:
            detected = magic.from_buffer(header, mime=True)
            if detected:
                return detected.lower()
        except Exception:
            pass
    return _sniff_mime_fallback(header) or 'application/octet-stream'


def allowed_file(file_obj, original_filename):
    """
    Combines extension checking and binary MIME type sniffing.
    """
    allowed_extensions = current_app.config.get('ALLOWED_EXTENSIONS', set())
    
    # 1. Basic extension check
    if '.' not in original_filename:
        return False
    ext = original_filename.rsplit('.', 1)[1].lower()
    if ext not in allowed_extensions:
        return False

    # 2. Binary MIME sniffing (Magic Bytes)
    # We read the first 2048 bytes to determine the true file type
    header = file_obj.read(2048)
    file_obj.seek(0) # IMPORTANT: Reset pointer after reading
    if not header:
        return False

    actual_mime = _sniff_mime(header)
    
    # Mapping extensions to expected MIME types
    mime_map = {
        'jpg': ['image/jpeg', 'image/pjpeg'],
        'jpeg': ['image/jpeg', 'image/pjpeg'],
        'png': ['image/png'],
        'gif': ['image/gif'],
        'webp': ['image/webp'],
        'mp4': ['video/mp4'],
        'mov': ['video/quicktime'],
        'webm': ['video/webm'],
        'mp3': ['audio/mpeg', 'audio/mp3', 'audio/mpeg3', 'audio/x-mpeg-3'],
        'wav': ['audio/wav', 'audio/x-wav', 'audio/wave', 'audio/vnd.wave'],
        'pdf': ['application/pdf']
    }

    # Verify if the sniffed MIME type matches our allowed list for that extension
    if ext in mime_map and actual_mime not in mime_map[ext]:
        print(f"❌ Security Block: {original_filename} has extension .{ext} but actual content is {actual_mime}")
        return False

    return True

def allowed_font_file(file_obj, original_filename):
    if '.' not in original_filename:
        return False

    ext = original_filename.rsplit('.', 1)[1].lower()
    if ext not in {'ttf', 'otf', 'woff', 'woff2'}:
        return False

    header = file_obj.read(4096)
    file_obj.seek(0)
    if not header:
        return False

    # Signature checks first (most reliable for font formats).
    if ext == 'ttf' and not header.startswith(b'\x00\x01\x00\x00'):
        return False
    if ext == 'otf' and not header.startswith(b'OTTO'):
        return False
    if ext == 'woff' and not header.startswith(b'wOFF'):
        return False
    if ext == 'woff2' and not header.startswith(b'wOF2'):
        return False

    # MIME sniffing as additional defense (tolerate generic octet-stream for some environments).
    actual_mime = _sniff_mime(header)

    mime_map = {
        'ttf': {'font/ttf', 'application/x-font-ttf', 'application/octet-stream'},
        'otf': {'font/otf', 'application/x-font-opentype', 'application/octet-stream'},
        'woff': {'font/woff', 'application/font-woff', 'application/octet-stream'},
        'woff2': {'font/woff2', 'application/font-woff2', 'application/octet-stream'},
    }
    return actual_mime in mime_map.get(ext, set())

@main_bp.route('/upload', methods=['POST'])
@login_required
def upload():
    folder_id = request.form.get('folder_id')
    folder_id = int(folder_id) if folder_id else None
    is_ajax_upload = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    redirect_url = url_for('main.library', folder_id=folder_id)
    
    # 1. Determine Moderation Status based on Role
    initial_status = initial_media_status_for_user()
    if initial_status == 'approved':
        success_msg = "Content is now live in the library."
    else:
        success_msg = "Content was sent to moderation for admin approval."

    processed_count = 0
    upload_type = None
    uploaded_names = []

    # --- PATH A: PHYSICAL FILES (Images/Videos/PDFs) ---
    if 'file' in request.files:
        upload_type = "Files"
        files = request.files.getlist('file')
        
        # Check if user clicked upload without selecting anything
        if not files or files[0].filename == '':
            msg = "No files selected. Please choose a file to upload."
            flash(msg, "warning")
            if is_ajax_upload:
                return jsonify({'status': 'warning', 'message': msg, 'redirect': redirect_url}), 400
            return redirect(redirect_url)

        temp_dir = os.path.join(current_app.config['BASE_DIR'], 'temp_processing')
        os.makedirs(temp_dir, exist_ok=True)

        for file_obj in files:
            # Security Layer: Extension + Binary MIME Sniffing
            if not allowed_file(file_obj, file_obj.filename):
                flash(f"Security Block: '{file_obj.filename}' is an unsupported or dangerous file type.", "danger")
                continue

            try:
                # Sanitize and setup unique names
                original_filename = secure_filename_arabic(file_obj.filename)
                file_type = get_file_type(original_filename)
                original_content_type = file_obj.content_type
                
                ext = os.path.splitext(original_filename)[1].lower()
                unique_filename = f"{uuid.uuid4().hex}{ext}"
                
                raw_path = os.path.join(temp_dir, f"raw_{unique_filename}")
                optimized_path = os.path.join(temp_dir, f"opt_{unique_filename}")
                
                file_obj.save(raw_path)
                final_upload_path = raw_path
                final_filename = unique_filename

                # Video Optimization (FFmpeg)
                if file_type == 'video':
                    try:
                        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
                        subprocess.run([  # nosec B603
                            ffmpeg_exe, '-i', raw_path, '-f', 'mp4',
                            '-c:v', 'libx264', '-preset', 'fast', '-crf', '23', # Reasonable compression
                            '-c:a', 'aac', '-b:a', '128k',
                            '-movflags', '+faststart', '-y', optimized_path
                        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        final_upload_path = optimized_path
                    except Exception as e:
                        current_app.logger.error(f"FFmpeg failed for {original_filename}: {e}")
                        # If optimization fails, we still attempt to upload the raw file

                # Cloudflare R2 Upload
                with open(final_upload_path, 'rb') as f:
                    # Get final file size after potential optimization
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(0)
                    
                    public_url = upload_file_to_r2(f, final_filename, content_type=original_content_type)
                
                if public_url:
                    new_media = Media(
                        filename=final_filename,
                        name=original_filename,
                        file_type=file_type,
                        size=size,
                        uploaded_by=current_user.id,
                        folder_id=folder_id,
                        status=initial_status
                    )
                    db.session.add(new_media)
                    processed_count += 1
                    uploaded_names.append(original_filename)
                else:
                    flash(f"Cloud Storage Error: Failed to upload '{original_filename}'.", "danger")

            except Exception as e:
                current_app.logger.error(f"Processing Error: {e}")
                flash(f"System Error: Could not process '{file_obj.filename}'.", "danger")
            
            finally:
                # Local Cleanup
                if os.path.exists(raw_path): os.remove(raw_path)
                if os.path.exists(optimized_path): os.remove(optimized_path)

        db.session.commit()

    # --- PATH B: YOUTUBE URL ---
    elif 'youtube_url' in request.form:
        upload_type = "YouTube Video"
        url = request.form.get('youtube_url')
        name = secure_filename_arabic(request.form.get('youtube_name', 'YouTube Video') or '')
        if not name:
            name = 'YouTube_Video'
        video_id = extract_youtube_id(url)
        
        if video_id:
            new_media = Media(
                filename=video_id, 
                name=name, 
                file_type='youtube', 
                size=0,
                uploaded_by=current_user.id, 
                folder_id=folder_id, 
                status=initial_status
            )
            db.session.add(new_media)
            db.session.commit()
            processed_count = 1
            uploaded_names.append(name)
        else:
            flash("Invalid YouTube URL. Please provide a standard link or short URL.", "danger")

    # --- PATH C: EXTERNAL WEBSITE ---
    elif 'url' in request.form:
        upload_type = "Website"
        web_url = request.form.get('url')
        name = secure_filename_arabic(request.form.get('url_name', 'Website Link') or '')
        if not name:
            name = 'Website_Link'

        sanitized_url = normalize_external_web_url(web_url)
        if sanitized_url:
            new_media = Media(
                filename=sanitized_url,
                name=name,
                file_type='web', 
                size=0, 
                uploaded_by=current_user.id,
                folder_id=folder_id, 
                status=initial_status
            )
            db.session.add(new_media)
            db.session.commit()
            processed_count = 1
            uploaded_names.append(name)
        elif web_url:
            flash("Invalid website URL. Only full http/https links are allowed.", "danger")
        else:
            flash("Website URL cannot be empty.", "danger")

    # --- PATH D: QR CODE ---
    elif 'qr_data' in request.form:
        upload_type = "QR Code"
        qr_data = request.form.get('qr_data')
        name = secure_filename_arabic(request.form.get('qr_name', 'QR Code') or '')
        if not name:
            name = 'QR_Code'

        if qr_data:
            new_media = Media(
                filename=qr_data,
                name=name,
                file_type='qr',
                size=0,
                uploaded_by=current_user.id,
                folder_id=folder_id,
                status=initial_status
            )
            db.session.add(new_media)
            db.session.commit()
            processed_count = 1
            uploaded_names.append(name)
        else:
            flash("QR content cannot be empty.", "danger")

    # --- FINAL NOTIFICATIONS ---
    if processed_count > 0:
        success_flash = f"Success! {processed_count} {upload_type} added. {success_msg}"
        audit_action('media.upload', details={
            'upload_type': upload_type,
            'count': processed_count,
            'folder_id': folder_id,
            'status': initial_status,
            'file_names': uploaded_names[:10]
        })
        if initial_status != 'approved':
            recipient_ids = get_moderation_recipients_for_user(current_user)
            if recipient_ids:
                dispatch_notifications(
                    recipient_ids=recipient_ids,
                    category='moderation_queue',
                    event_key='media.upload.pending',
                    title='New Upload Awaiting Approval',
                    message=f'{display_name(current_user)} uploaded {processed_count} item(s) that require moderation approval.',
                    actor_id=current_user.id,
                    action_url=url_for('main.moderation', _external=True),
                    payload_json={
                        'upload_type': upload_type,
                        'count': processed_count,
                        'folder_id': folder_id,
                        'file_names': uploaded_names[:10],
                    },
                )
                socketio.emit('update_notifications')
        # Trigger real-time UI updates for admins
        socketio.emit('update_moderation_count')
        flash(success_flash, "success")
        if is_ajax_upload:
            return jsonify({'status': 'success', 'message': success_flash, 'redirect': redirect_url})
    elif upload_type == "Files" and processed_count == 0:
        # This triggers if files were sent but all were blocked by security filters
        warning_flash = "No items were added to the library due to security or processing errors."
        flash(warning_flash, "warning")
        if is_ajax_upload:
            return jsonify({'status': 'warning', 'message': warning_flash, 'redirect': redirect_url}), 400

    return redirect(redirect_url)

def get_authorized_folders():
    """Returns a Query for Folders filtered by Role & Department."""
    base_query = MediaFolder.query
    
    # Super Admins & Global Dept Admins see ALL folders
    if current_user.role == 'super_admin' or (current_user.role == 'dept_admin' and current_user.department_id is None):
        return base_query
    
    # Dept Admins see all folders in their department
    if current_user.department_id:
        return base_query.filter_by(department_id=current_user.department_id)
    
    # Uploaders see only their own folders
    return base_query.filter_by(created_by=current_user.id)
    
@main_bp.route('/folders/create', methods=['POST'])
@login_required
def create_folder():
    name = request.form.get('name')
    parent_id = request.form.get('parent_id') or None
    
    if name:
        dept_id = current_user.department_id if current_user.role != 'super_admin' else None
        
        # --- PREVENT DUPLICATE FOLDER NAMES ---
        base_name = secure_filename_arabic(name)
        if not base_name:
            flash("Invalid folder name.", "warning")
            return redirect(url_for('main.library', folder_id=parent_id))
        final_name = base_name
        counter = 1
        while MediaFolder.query.filter_by(parent_id=parent_id, name=final_name).first():
            final_name = f"{base_name}_{counter}"
            counter += 1
        # --------------------------------------

        new_folder = MediaFolder(
            name=final_name, 
            parent_id=parent_id,
            created_by=current_user.id,
            department_id=dept_id
        )
        db.session.add(new_folder)
        db.session.commit()
        audit_action('media.folder.create', details={'folder_id': new_folder.id, 'name': final_name, 'parent_id': parent_id})
        flash(f"Folder '{final_name}' created.", "success")
        
    return redirect(url_for('main.library', folder_id=parent_id))

@main_bp.route('/media/rename/<int:id>', methods=['POST'])
@login_required
def rename_media(id):
    media = Media.query.get_or_404(id)
    old_name = media.name
    old_filename = media.filename
    if not check_media_permission(media):
        flash("Permission Denied.", "danger")
        return redirect(url_for('main.library'))

    new_name = request.form.get('name')
    if new_name:
        # --- ARABIC-FRIENDLY DUPLICATE CHECK FOR RENAME ---
        base_name = secure_filename_arabic(new_name) # Ensure new name is safe
        name_part, ext_part = os.path.splitext(base_name)
        final_name = base_name
        counter = 1
        
        while Media.query.filter(
            Media.folder_id == media.folder_id,
            Media.name.ilike(final_name),
            Media.id != media.id # Don't check against itself
        ).first():
            final_name = f"{name_part}_{counter}{ext_part}"
            counter += 1
        
        media.name = final_name
        # --------------------------------------------------
    
    # Handle URL updates for Web/YouTube/QR
    new_url = request.form.get('url')
    if new_url and media.file_type in ['web', 'youtube', 'qr']:
        if media.file_type == 'youtube':
            vid_id = extract_youtube_id(new_url)
            if vid_id:
                media.filename = vid_id
            else:
                flash("Invalid YouTube URL.", "danger")
                return redirect(url_for('main.library', folder_id=media.folder_id))
        elif media.file_type == 'web':
            normalized = normalize_external_web_url(new_url)
            if not normalized:
                flash("Invalid website URL. Only full http/https links are allowed.", "danger")
                return redirect(url_for('main.library', folder_id=media.folder_id))
            media.filename = normalized
        else:
            media.filename = new_url

    db.session.commit()
    audit_action('media.rename', details={
        'media_id': media.id,
        'old_name': old_name,
        'new_name': media.name,
        'old_value': old_filename,
        'new_value': media.filename
    })
    flash("Media item renamed successfully.", "success")
    return redirect(url_for('main.library', folder_id=media.folder_id))

@main_bp.route('/media/move', methods=['POST'])
@login_required
def move_media():
    ids = request.form.getlist('media_ids')
    target_folder_id = request.form.get('target_folder_id')
    target_folder_id = int(target_folder_id) if target_folder_id else None
    
    moved_count = 0
    for media_id in ids:
        media = Media.query.get(media_id)
        if media and check_media_permission(media):
            
            # --- ARABIC-FRIENDLY DUPLICATE CHECK ---
            # We use os.path.splitext to safely separate extension
            base_name = media.name
            name_part, ext_part = os.path.splitext(base_name)
            new_name = base_name
            counter = 1
            
            # Use .ilike() for case-insensitive matching.
            # This correctly handles Arabic characters and standardized underscores.
            while Media.query.filter(
                Media.folder_id == target_folder_id,
                Media.name.ilike(new_name),
                Media.id != media.id  # Don't conflict with itself
            ).first():
                # Format matches library.js: filename_1.mp4, filename_2.mp4
                new_name = f"{name_part}_{counter}{ext_part}"
                counter += 1
            
            # Update the record
            if new_name != media.name:
                media.name = new_name
            # ----------------------------------------

            media.folder_id = target_folder_id
            moved_count += 1
            
    db.session.commit()
    audit_action('media.move_bulk', details={'count': moved_count, 'target_folder_id': target_folder_id})
    
    # Notify screens to refresh if items they are playing moved
    socketio.emit('playlist_update')
    
    flash(f"Successfully moved {moved_count} items.", "success")
    return redirect(request.referrer or url_for('main.library', folder_id=target_folder_id))


@main_bp.route('/media/bulk_delete', methods=['POST'])
@login_required
def bulk_delete_media():
    ids = request.form.getlist('media_ids')
    count = 0
    target_folder_id = None # Track where to redirect
    
    for media_id in ids:
        media = Media.query.get(media_id)
        if media and check_media_permission(media):
            # Capture the folder ID from the first valid item
            if target_folder_id is None:
                target_folder_id = media.folder_id
                
            PlaylistItem.query.filter_by(media_id=media.id).delete()
            MusicSequenceItem.query.filter_by(media_id=media.id).delete()
            
            if media.file_type not in ['web', 'youtube']:
                delete_file_from_r2(media.filename)
            
            db.session.delete(media)
            count += 1
            
    db.session.commit()
    audit_action('media.delete_bulk', details={'count': count, 'folder_id': target_folder_id})
    socketio.emit('playlist_update')
    flash(f"Deleted {count} items.", "success")
    
    return redirect(url_for('main.library', folder_id=target_folder_id))

@main_bp.route('/media/delete/<int:id>', methods=['POST'])
@login_required
def delete_media(id):
    media = Media.query.get_or_404(id)
    media_name = media.name
    media_file_type = media.file_type
    if not check_media_permission(media):
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'error': 'Permission denied'}), 403
        flash("You don't have permission to perform this action.", "danger")
        return redirect(url_for('main.library'))

    # --- Store the folder_id before deleting the record ---
    target_folder_id = media.folder_id

    PlaylistItem.query.filter_by(media_id=media.id).delete()
    MusicSequenceItem.query.filter_by(media_id=media.id).delete()

    if media.file_type not in ['web', 'youtube']:
        delete_file_from_r2(media.filename)

    db.session.delete(media)
    db.session.commit()
    audit_action('media.delete', details={'media_id': id, 'name': media_name, 'file_type': media_file_type, 'folder_id': target_folder_id})
    socketio.emit('playlist_update')

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({'status': 'success', 'message': 'Media item deleted.'})

    flash("Media item deleted.", "success")

    return redirect(url_for('main.library', folder_id=target_folder_id))

@main_bp.route('/library')
@login_required
def library():
    folder_id = request.args.get('folder_id', type=int)
    search_query = request.args.get('q', '').strip()
    
    # --- MEDIA FILTERING ---
    query = get_authorized_media()
    
    if search_query:
        # Search inside real filenames OR display names
        query = query.filter(
            (Media.name.ilike(f'%{search_query}%')) | 
            (Media.filename.ilike(f'%{search_query}%'))
        )
        if folder_id:
            tree_ids = get_folder_tree_ids(folder_id)
            query = query.filter(Media.folder_id.in_(tree_ids))
    elif folder_id:
        query = query.filter(Media.folder_id == folder_id)
    else:
        query = query.filter(Media.folder_id == None)
        
    media_items = query.order_by(Media.created_at.desc()).all()
    
    # --- FOLDER FILTERING (NEW) ---
    folder_query = get_authorized_folders() # <--- Use the new helper
    
    if search_query:
        folders = [] # Hide folders during deep search to keep UI clean
        current_folder = folder_query.filter_by(id=folder_id).first() if folder_id else None
        parent_id = current_folder.parent_id if current_folder else None
    elif folder_id:
        current_folder = folder_query.filter_by(id=folder_id).first_or_404()
        # Show subfolders of current folder that user is allowed to see
        folders = folder_query.filter_by(parent_id=folder_id).order_by(MediaFolder.name.asc()).all()
        parent_id = current_folder.parent_id
    else:
        current_folder = None
        # Show root folders user is allowed to see
        folders = folder_query.filter_by(parent_id=None).order_by(MediaFolder.name.asc()).all()
        parent_id = None

    storage_bytes = sum((m.size or 0) for m in media_items)
    storage_mb = round(storage_bytes / (1024 * 1024), 2)
    move_folders = get_authorized_folders().order_by(MediaFolder.name.asc()).all()
    
    return render_template('dashboard/library.html', media=media_items, folders=folders, 
                           current_folder=current_folder, parent_id=parent_id, 
                           search_query=search_query, stats={'storage': storage_mb},
                           move_folders=move_folders)

def get_folder_tree_ids(folder_id):
    ids = [folder_id]
    children = MediaFolder.query.filter_by(parent_id=folder_id).all()
    for child in children: ids.extend(get_folder_tree_ids(child.id))
    return ids

@main_bp.route('/api/folder/<int:folder_id>/files')
@login_required
def get_folder_files(folder_id):
    """Returns a list of filenames in a specific folder to check for duplicates."""
    # Security check
    folder = MediaFolder.query.get_or_404(folder_id)
    # Reuse your existing permission helper if possible, or check manually
    if not (current_user.role == 'super_admin' or 
            (current_user.role == 'dept_admin' and current_user.department_id == folder.department_id) or
            folder.created_by == current_user.id):
        return jsonify([])

    files = Media.query.filter_by(folder_id=folder_id).filter(
        ~Media.name.like(f"{TEMPLATE_MEDIA_PREFIX}%"),
        ~Media.name.like("[Design]%")
    ).with_entities(Media.id, Media.name).all()
    return jsonify([{'id': f.id, 'name': f.name} for f in files])

@main_bp.route('/api/folder/root/files')
@login_required
def get_root_files():
    """Returns files in the root directory."""
    query = Media.query.filter_by(folder_id=None).filter(
        ~Media.name.like(f"{TEMPLATE_MEDIA_PREFIX}%"),
        ~Media.name.like("[Design]%")
    )
    # Apply standard permissions
    if current_user.role == 'dept_admin' and current_user.department_id:
        query = query.join(User).filter(User.department_id == current_user.department_id)
    elif current_user.role not in ['super_admin', 'dept_admin']:
        query = query.filter_by(uploaded_by=current_user.id)
        
    files = query.with_entities(Media.id, Media.name).all()
    return jsonify([{'id': f.id, 'name': f.name} for f in files])

@main_bp.route('/api/media_library/browser')
@login_required
def api_media_library_browser():
    folder_id = request.args.get('folder_id', type=int)
    search_query = (request.args.get('q') or '').strip()
    images_only = request.args.get('images_only') in ['1', 'true', 'True']

    media_query = get_authorized_media()
    folder_query = get_authorized_folders()

    if images_only:
        media_query = media_query.filter(Media.file_type == 'image')

    if search_query:
        media_query = media_query.filter(
            db.or_(
                Media.name.ilike(f'%{search_query}%'),
                Media.filename.ilike(f'%{search_query}%')
            )
        )
        if folder_id:
            media_query = media_query.filter(Media.folder_id.in_(get_folder_tree_ids(folder_id)))
        folders = []
        current_folder = folder_query.filter_by(id=folder_id).first() if folder_id else None
    elif folder_id:
        current_folder = folder_query.filter_by(id=folder_id).first_or_404()
        media_query = media_query.filter(Media.folder_id == folder_id)
        folders = folder_query.filter_by(parent_id=folder_id).order_by(MediaFolder.name.asc()).all()
    else:
        current_folder = None
        media_query = media_query.filter(Media.folder_id == None)
        folders = folder_query.filter_by(parent_id=None).order_by(MediaFolder.name.asc()).all()

    media_items = media_query.order_by(Media.created_at.desc()).all()

    return jsonify({
        'status': 'success',
        'parent_id': current_folder.parent_id if current_folder else None,
        'current_folder_name': current_folder.name if current_folder else 'Root',
        'folders': [{'id': f.id, 'name': f.name} for f in folders],
        'media': [{
            'id': m.id,
            'name': m.name,
            'type': m.file_type,
            'url': f"{Config.R2_PUBLIC_DOMAIN}/{m.filename}" if not m.filename.startswith('http') else m.filename,
            'date': m.created_at.strftime('%Y-%m-%d'),
            'user': m.uploader.username if m.uploader else 'System'
        } for m in media_items]
    })

@main_bp.route('/api/media_library/upload', methods=['POST'])
@login_required
def api_media_library_upload():
    folder_id = request.form.get('folder_id', type=int)
    images_only = request.form.get('images_only') in ['1', 'true', 'True']
    file_obj = request.files.get('file')
    initial_status = initial_media_status_for_user()

    if not file_obj:
        return jsonify({'status': 'error', 'message': 'No file provided'}), 400

    if not allowed_file(file_obj, file_obj.filename or ''):
        return jsonify({'status': 'error', 'message': 'Unsupported or invalid file format'}), 400

    if folder_id:
        get_authorized_folders().filter_by(id=folder_id).first_or_404()

    file_type = get_file_type(file_obj.filename or '')
    if file_type == 'unknown':
        return jsonify({'status': 'error', 'message': 'Unsupported file format'}), 400
    if images_only and file_type != 'image':
        return jsonify({'status': 'error', 'message': 'Only image files are allowed here'}), 400

    temp_dir = os.path.join(current_app.config['BASE_DIR'], 'temp_processing')
    os.makedirs(temp_dir, exist_ok=True)

    ext = os.path.splitext(file_obj.filename)[1].lower()
    unique_name = f"{uuid.uuid4().hex}{ext}"
    safe_name = secure_filename_arabic(file_obj.filename or 'file')
    temp_path = os.path.join(temp_dir, unique_name)

    try:
        file_obj.save(temp_path)
        file_size = os.path.getsize(temp_path)
        with open(temp_path, 'rb') as f:
            public_url = upload_file_to_r2(f, unique_name, content_type=file_obj.content_type)

        if not public_url:
            return jsonify({'status': 'error', 'message': 'Failed to upload to storage'}), 500

        new_media = Media(
            filename=unique_name,
            name=safe_name,
            file_type=file_type,
            folder_id=folder_id,
            uploaded_by=current_user.id,
            status=initial_status,
            size=file_size
        )
        db.session.add(new_media)
        db.session.commit()
        audit_action('media.upload.modal', details={'media_id': new_media.id, 'folder_id': folder_id, 'file_type': file_type})
        if initial_status != 'approved':
            recipient_ids = get_moderation_recipients_for_user(current_user)
            if recipient_ids:
                dispatch_notifications(
                    recipient_ids=recipient_ids,
                    category='moderation_queue',
                    event_key='media.upload.pending',
                    title='New Upload Awaiting Approval',
                    message=f'{display_name(current_user)} uploaded "{new_media.name}" and it is waiting for approval.',
                    actor_id=current_user.id,
                    action_url=url_for('main.moderation', _external=True),
                    payload_json={'media_id': new_media.id, 'name': new_media.name},
                )
                socketio.emit('update_notifications')
            socketio.emit('update_moderation_count')

        return jsonify({
            'status': 'success',
            'pending_moderation': initial_status != 'approved',
            'media': {
                'id': new_media.id,
                'name': new_media.name,
                'type': new_media.file_type,
                'url': public_url,
                'date': new_media.created_at.strftime('%Y-%m-%d'),
                'user': current_user.username
            }
        })
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Global media library upload failed")
        return jsonify({'status': 'error', 'message': 'Upload failed due to server error.'}), 500
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

@main_bp.route('/api/media_library/folders', methods=['POST'])
@login_required
def api_media_library_create_folder():
    parent_id = request.form.get('parent_id', type=int)
    raw_name = (request.form.get('name') or '').strip()
    if not raw_name:
        return jsonify({'status': 'error', 'message': 'Folder name is required'}), 400

    parent_folder = None
    if parent_id:
        parent_folder = get_authorized_folders().filter_by(id=parent_id).first_or_404()

    base_name = secure_filename_arabic(raw_name)
    if not base_name:
        return jsonify({'status': 'error', 'message': 'Invalid folder name'}), 400

    final_name = base_name
    counter = 1
    while MediaFolder.query.filter_by(parent_id=parent_id, name=final_name).first():
        final_name = f"{base_name}_{counter}"
        counter += 1

    dept_id = None
    if parent_folder:
        dept_id = parent_folder.department_id
    elif current_user.role != 'super_admin':
        dept_id = current_user.department_id

    new_folder = MediaFolder(
        name=final_name,
        parent_id=parent_id,
        created_by=current_user.id,
        department_id=dept_id
    )
    db.session.add(new_folder)
    db.session.commit()
    audit_action('media.folder.create.modal', details={'folder_id': new_folder.id, 'name': final_name, 'parent_id': parent_id})

    return jsonify({'status': 'success', 'folder': {'id': new_folder.id, 'name': new_folder.name}})

@main_bp.route('/folders/rename/<int:id>', methods=['POST'])
@login_required
def rename_folder(id):
    folder = MediaFolder.query.get_or_404(id)
    
    # Permission Check
    if not (current_user.role == 'super_admin' or 
            (current_user.role == 'dept_admin' and current_user.department_id == folder.department_id) or
            folder.created_by == current_user.id):
        flash("Permission Denied.", "danger")
        return redirect(url_for('main.library', folder_id=folder.parent_id))
    
    new_name = secure_filename_arabic(request.form.get('name') or '')
    if new_name:
        old_name = folder.name
        folder.name = new_name
        db.session.commit()
        audit_action('media.folder.rename', details={'folder_id': folder.id, 'old_name': old_name, 'new_name': folder.name})
        flash("Folder renamed.", "success")
    else:
        flash("Invalid folder name.", "warning")
    
    return redirect(url_for('main.library', folder_id=folder.parent_id))

# --- HELPER: Recursive Delete ---
def delete_folder_contents(folder):
    """
    Recursively deletes all subfolders and media items inside a folder.
    This ensures R2 files are deleted and Database integrity is kept.
    """
    # 1. Recursively handle Subfolders
    subfolders = MediaFolder.query.filter_by(parent_id=folder.id).all()
    for sub in subfolders:
        delete_folder_contents(sub) # <--- Recursion
        db.session.delete(sub)

    # 2. Delete Media in THIS folder
    media_items = Media.query.filter_by(folder_id=folder.id).all()
    for m in media_items:
        # Delete physical file from R2
        if m.file_type not in ['web', 'youtube']:
            delete_file_from_r2(m.filename)
            
        # Clean up Playlist references
        PlaylistItem.query.filter_by(media_id=m.id).delete()
        MusicSequenceItem.query.filter_by(media_id=m.id).delete()
        
        # Delete the Media record
        db.session.delete(m)

@main_bp.route('/folders/delete/<int:id>', methods=['POST'])
@login_required
def delete_folder(id):
    folder = MediaFolder.query.get_or_404(id)
    folder_name = folder.name
    
    # Permission Check
    if not (current_user.role == 'super_admin' or 
            (current_user.role == 'dept_admin' and current_user.department_id == folder.department_id) or
            folder.created_by == current_user.id):
        flash("Permission Denied.", "danger")
        return redirect(url_for('main.library', folder_id=folder.parent_id))

    try:
        # Perform the recursive clean
        delete_folder_contents(folder)
        
        # Finally, delete the folder itself
        parent_id = folder.parent_id
        db.session.delete(folder)
        db.session.commit()
        audit_action('media.folder.delete', details={'folder_id': id, 'name': folder_name, 'parent_id': parent_id})
        
        # Notify screens
        socketio.emit('playlist_update')
        
        flash(f"Folder '{folder.name}' and all its contents were deleted.", "success")
        return redirect(url_for('main.library', folder_id=parent_id))
        
    except Exception as e:
        db.session.rollback()
        print(f"Delete Error: {e}")
        flash("An error occurred while deleting the folder.", "danger")
        return redirect(url_for('main.library', folder_id=folder.parent_id))
    
# =======================
# PLAYLIST LOGIC (SECURED)
# =======================
@main_bp.route('/create_playlist', methods=['POST'])
@login_required
def create_playlist():
    name = request.form.get('name')
    if name:
        dept_id = current_user.department_id if current_user.role != 'super_admin' else None
        
        # SAVE CREATOR
        new_playlist = Playlist(
            name=name, 
            department_id=dept_id,
            created_by=current_user.id 
        )
        
        db.session.add(new_playlist)
        db.session.commit()
        audit_action('playlist.create', details={'playlist_id': new_playlist.id, 'name': new_playlist.name})
        create_moderation_item('playlist', new_playlist.id)
        db.session.commit()
        if current_user.role in ['super_admin', 'dept_admin']:
            flash(f"Playlist '{name}' created.", "success")
        else:
            flash(f"Playlist '{name}' submitted for moderation.", "info")
        socketio.emit('update_moderation_count')
        return redirect(url_for('main.manage_playlist', id=new_playlist.id))
    
    return redirect(url_for('main.playlists_view'))

@main_bp.route('/playlists')
@login_required
def playlists_view():
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip()
    # Only show playlists belonging to user's department
    query = get_authorized_query(Playlist)
    if search_query:
        query = query.filter(Playlist.name.ilike(f"%{search_query}%"))
    playlists_pagination = query.order_by(Playlist.id.desc()).paginate(
        page=page,
        per_page=DEFAULT_PAGE_SIZE,
        error_out=False
    )
    playlists = playlists_pagination.items
    playlists_total = playlists_pagination.total

    template_ids = set()
    item_template_map = {}
    for pl in playlists:
        for item in pl.items:
            if item.media and is_template_media_name(item.media.name):
                t_id = extract_template_id_from_media_name(item.media.name)
                if t_id:
                    template_ids.add(t_id)
                    item_template_map[item.id] = t_id

    template_lookup = {t.id: t for t in Template.query.filter(Template.id.in_(template_ids)).all()} if template_ids else {}
    item_templates = {item_id: template_lookup.get(t_id) for item_id, t_id in item_template_map.items()}

    playlist_moderation = get_entity_moderation_map('playlist')
    return render_template(
        'dashboard/playlists.html',
        playlists=playlists,
        playlists_total=playlists_total,
        playlists_pagination=playlists_pagination,
        search_query=search_query,
        item_templates=item_templates,
        playlist_moderation=playlist_moderation
    )

@main_bp.route('/manage_playlist/<int:id>', methods=['GET'])
@login_required
def manage_playlist(id):
    playlist = get_authorized_query(Playlist).filter_by(id=id).first_or_404()

    library_media = get_authorized_media().filter(Media.file_type != 'audio').order_by(Media.created_at.desc()).all()
    surveys = get_selectable_surveys(active_only=True).order_by(Survey.created_at.desc()).all()
    templates = get_selectable_templates().order_by(Template.created_at.desc()).all()

    template_ids = set()
    item_template_map = {}
    for item in playlist.items:
        if item.media and is_template_media_name(item.media.name):
            t_id = extract_template_id_from_media_name(item.media.name)
            if t_id:
                template_ids.add(t_id)
                item_template_map[item.id] = t_id

    template_lookup = {t.id: t for t in Template.query.filter(Template.id.in_(template_ids)).all()} if template_ids else {}
    item_templates = {item_id: template_lookup.get(t_id) for item_id, t_id in item_template_map.items()}
    
    return render_template(
        'dashboard/playlist_manage.html',
        playlist=playlist,
        media=library_media,
        surveys=surveys,
        templates=templates,
        item_templates=item_templates
    )

@main_bp.route('/playlist/save/<int:id>', methods=['POST'])
@login_required
def save_playlist(id):
    playlist = get_authorized_query(Playlist).filter_by(id=id).first_or_404()
    payload = request.get_json(silent=True) or {}
    items = payload.get('items', [])

    if not isinstance(items, list):
        return jsonify({'status': 'error', 'message': 'Invalid items payload.'}), 400

    def parse_date(v):
        if not v:
            return None
        try:
            return datetime.strptime(v, '%Y-%m-%d').date()
        except ValueError:
            return None

    def parse_time(v):
        if not v:
            return None
        try:
            return datetime.strptime(v, '%H:%M').time()
        except ValueError:
            return None

    validated = []
    for raw in items:
        if not isinstance(raw, dict):
            continue

        media_id = raw.get('media_id')
        survey_id = raw.get('survey_id')
        template_id = raw.get('template_id')

        try:
            duration = int(raw.get('duration', 10))
        except (TypeError, ValueError):
            duration = 10

        if duration < -1:
            duration = 10

        days = raw.get('days_of_week') or "0,1,2,3,4,5,6"

        if template_id:
            template_obj = get_selectable_templates().filter_by(id=template_id).first()
            if not template_obj:
                continue

            template_url = build_template_public_url(template_obj, external=True)
            template_media = Media.query.filter(
                Media.name.like(f"{TEMPLATE_MEDIA_PREFIX}{template_obj.id}:%")
            ).first()

            if not template_media:
                template_media = Media(
                    filename=template_url,
                    name=build_template_media_name(template_obj),
                    file_type='web',
                    size=0,
                    uploaded_by=current_user.id,
                    folder_id=None,
                    status='approved'
                )
                db.session.add(template_media)
                db.session.flush()
            else:
                template_media.filename = template_url
                template_media.name = build_template_media_name(template_obj)

            media_id = template_media.id
            survey_id = None

        elif survey_id:
            survey = get_selectable_surveys(active_only=True).filter_by(id=survey_id).first()
            if not survey:
                continue
            media_id = None

        elif media_id:
            media_obj = get_authorized_media().filter_by(id=media_id).first()
            if not media_obj:
                continue
            survey_id = None

        else:
            continue

        validated.append({
            'media_id': media_id if media_id else None,
            'survey_id': survey_id if survey_id else None,
            'duration': duration,
            'start_date': parse_date(raw.get('start_date')),
            'end_date': parse_date(raw.get('end_date')),
            'start_time': parse_time(raw.get('start_time')),
            'end_time': parse_time(raw.get('end_time')),
            'days_of_week': days
        })

    PlaylistItem.query.filter_by(playlist_id=playlist.id).delete()
    for idx, item in enumerate(validated, start=1):
        db.session.add(PlaylistItem(
            playlist_id=playlist.id,
            media_id=item['media_id'],
            survey_id=item['survey_id'],
            duration=item['duration'],
            item_order=idx,
            start_date=item['start_date'],
            end_date=item['end_date'],
            start_time=item['start_time'],
            end_time=item['end_time'],
            days_of_week=item['days_of_week']
        ))

    db.session.commit()
    audit_action('playlist.save_sequence', details={'playlist_id': playlist.id, 'items_count': len(validated)})
    socketio.emit('playlist_update')
    flash("Playlist changes saved.", "success")
    return jsonify({'status': 'success', 'message': 'Playlist changes saved.'})

@main_bp.route('/playlist/reorder', methods=['POST'])
@login_required
def reorder_playlist():
    order_data = request.json.get('order', [])
    playlist_id = None
    for index, item_id in enumerate(order_data):
        item = PlaylistItem.query.get(item_id)
        # Add a check here if strictly needed, but manage_playlist handles the main gatekeeping
        if item:
            item.item_order = index + 1
            if playlist_id is None:
                playlist_id = item.playlist_id
    db.session.commit()
    audit_action('playlist.reorder', details={'playlist_id': playlist_id, 'items_count': len(order_data)})
    socketio.emit('playlist_update')
    return jsonify({'status': 'success'})

@main_bp.route('/delete_playlist_item/<int:id>', methods=['POST'])
@login_required
def delete_playlist_item(id):
    item = PlaylistItem.query.get_or_404(id)
    playlist_id = item.playlist_id
    # We should verify the user owns the playlist this item belongs to
    playlist = get_authorized_query(Playlist).filter_by(id=playlist_id).first_or_404()
    
    db.session.delete(item)
    db.session.commit()
    audit_action('playlist.delete_item', details={'playlist_id': playlist_id, 'item_id': id})
    socketio.emit('playlist_update')
    return redirect(url_for('main.manage_playlist', id=playlist_id))

@main_bp.route('/playlist/delete/<int:id>', methods=['POST'])
@login_required
def delete_playlist(id):
    # 1. Permission Check
    if not can_manage_infrastructure():
        flash("Access Denied.", "danger")
        return redirect(url_for('main.playlists_view'))

    # 2. Fetch Playlist
    playlist = get_authorized_query(Playlist).filter_by(id=id).first_or_404()
    
    # --- CLEANUP START: Remove references to this playlist ---
    
    # 3. Clean Direct Assignments (Legacy/Single Zone)
    # Reset playlist_id to None for any screen or group using this playlist directly
    Screen.query.filter_by(playlist_id=id).update(dict(playlist_id=None))
    ScreenGroup.query.filter_by(playlist_id=id).update(dict(playlist_id=None))
    
    # 4. Clean Zone Assignments (Screens - JSON Field)
    # Iterate through screens that have a zone_map to check for this playlist ID
    screens_with_zones = Screen.query.filter(Screen.zone_map.isnot(None)).all()
    for screen in screens_with_zones:
        changed = False
        if not screen.zone_map: continue
        
        # Iterate over copy of items to allow modification
        for zone_key, assigned_id in list(screen.zone_map.items()):
            # Compare as strings to ensure integer/string IDs match
            if str(assigned_id) == str(id):
                screen.zone_map[zone_key] = "" # Clear assignment
                changed = True
        
        if changed:
            # Tell SQLAlchemy the JSON field was modified so it saves
            flag_modified(screen, "zone_map")

    # 5. Clean Zone Assignments (Groups - JSON Field)
    groups_with_zones = ScreenGroup.query.filter(ScreenGroup.zone_map.isnot(None)).all()
    for group in groups_with_zones:
        changed = False
        if not group.zone_map: continue

        for zone_key, assigned_id in list(group.zone_map.items()):
            if str(assigned_id) == str(id):
                group.zone_map[zone_key] = ""
                changed = True
        
        if changed:
            flag_modified(group, "zone_map")

    # --- CLEANUP END ---
        
    # 6. Delete & Commit
    playlist_name = playlist.name
    db.session.delete(playlist)
    db.session.commit()
    audit_action('playlist.delete', details={'playlist_id': id, 'name': playlist_name})
    
    # 7. Notify all screens to refresh immediately
    socketio.emit('playlist_update')
    
    flash(f"Playlist '{playlist.name}' deleted and unassigned from all zones.", "success")
    return redirect(url_for('main.playlists_view'))

@main_bp.route('/playlist/update/<int:id>', methods=['POST'])
@login_required
def update_playlist_details(id):
    playlist = get_authorized_query(Playlist).filter_by(id=id).first_or_404()
    new_name = request.form.get('name')
    if new_name:
        old_name = playlist.name
        playlist.name = new_name
        db.session.commit()
        audit_action('playlist.rename', details={'playlist_id': playlist.id, 'old_name': old_name, 'new_name': playlist.name})
        flash("Playlist renamed.", "success")
    return redirect(url_for('main.playlists_view'))

@main_bp.route('/api/playlist/thumbnail/<int:playlist_id>')
@login_required
def get_playlist_thumbnail(playlist_id):
    pl = get_authorized_query(Playlist).filter_by(id=playlist_id).first_or_404()
    if not pl.items: return jsonify({'url': None, 'type': 'none'})
    
    item = sorted(pl.items, key=lambda x: x.item_order)[0]
    
    if item.media:
        if item.media.file_type == 'image':
            # --- Use R2 Public Domain ---
            return jsonify({'url': f"{Config.R2_PUBLIC_DOMAIN}/{item.media.filename}", 'type': 'image'})
        elif item.media.file_type == 'video':
            return jsonify({'url': None, 'type': 'video'}) 
        elif item.media.file_type == 'youtube':
            return jsonify({'url': f"https://img.youtube.com/vi/{item.media.filename}/mqdefault.jpg", 'type': 'youtube'})
            
    return jsonify({'url': None, 'type': 'unknown'})

# =======================
# MUSIC SEQUENCE LOGIC (BACKGROUND AUDIO)
# =======================
@main_bp.route('/create_music_sequence', methods=['POST'])
@login_required
def create_music_sequence():
    name = (request.form.get('name') or '').strip()
    if not name:
        return redirect(url_for('main.music_sequences_view'))

    dept_id = current_user.department_id if current_user.role != 'super_admin' else None
    sequence = MusicSequence(
        name=name,
        department_id=dept_id,
        created_by=current_user.id,
        loop_enabled=True
    )
    db.session.add(sequence)
    db.session.commit()
    create_moderation_item('music_sequence', sequence.id)
    db.session.commit()
    audit_action('music_sequence.create', details={'music_sequence_id': sequence.id, 'name': sequence.name})
    if current_user.role in ['super_admin', 'dept_admin']:
        flash(f"Music sequence '{name}' created.", "success")
    else:
        socketio.emit('update_moderation_count')
        flash(f"Music sequence '{name}' submitted for moderation.", "info")
    return redirect(url_for('main.manage_music_sequence', id=sequence.id))

@main_bp.route('/music-sequences')
@login_required
def music_sequences_view():
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip()

    query = get_authorized_music_sequences()
    if search_query:
        query = query.filter(MusicSequence.name.ilike(f"%{search_query}%"))

    pagination = query.order_by(MusicSequence.id.desc()).paginate(
        page=page,
        per_page=DEFAULT_PAGE_SIZE,
        error_out=False
    )
    sequences = pagination.items

    return render_template(
        'dashboard/music_sequences.html',
        sequences=sequences,
        sequences_total=pagination.total,
        sequences_pagination=pagination,
        search_query=search_query
    )

@main_bp.route('/manage_music_sequence/<int:id>', methods=['GET'])
@login_required
def manage_music_sequence(id):
    sequence = get_authorized_music_sequences().filter_by(id=id).first_or_404()
    audio_media = get_authorized_audio_media().order_by(Media.created_at.desc()).all()

    return render_template(
        'dashboard/music_sequence_manage.html',
        sequence=sequence,
        media=audio_media
    )

def _parse_non_negative_float(value, default=0.0):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(parsed, 0.0)

def _parse_optional_float(value):
    if value in [None, '']:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

def _bool_from_any(value, default=True):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ['1', 'true', 'yes', 'on']

@main_bp.route('/music_sequence/save/<int:id>', methods=['POST'])
@login_required
def save_music_sequence(id):
    sequence = get_authorized_music_sequences().filter_by(id=id).first_or_404()
    payload = request.get_json(silent=True) or {}
    items = payload.get('items', [])

    if not isinstance(items, list):
        return jsonify({'status': 'error', 'message': 'Invalid items payload.'}), 400

    audio_lookup = {m.id: m for m in get_authorized_audio_media().all()}
    validated = []

    for raw in items:
        if not isinstance(raw, dict):
            continue

        media_id = _safe_int(raw.get('media_id'))
        media_obj = audio_lookup.get(media_id) if media_id else None
        if not media_obj:
            continue

        start_offset = _parse_non_negative_float(raw.get('start_offset_sec'), 0.0)
        end_offset = _parse_optional_float(raw.get('end_offset_sec'))
        if end_offset is not None and end_offset <= start_offset:
            end_offset = None

        fade_in = _parse_non_negative_float(raw.get('fade_in_sec'), 0.0)
        fade_out = _parse_non_negative_float(raw.get('fade_out_sec'), 0.0)
        if end_offset is not None:
            trimmed_span = max(end_offset - start_offset, 0.0)
            fade_in = min(fade_in, trimmed_span)
            fade_out = min(fade_out, trimmed_span)
            if (fade_in + fade_out) > trimmed_span:
                fade_out = max(0.0, trimmed_span - fade_in)

        validated.append({
            'media_id': media_obj.id,
            'start_offset_sec': start_offset,
            'end_offset_sec': end_offset,
            'fade_in_sec': fade_in,
            'fade_out_sec': fade_out
        })

    loop_enabled = _bool_from_any(payload.get('loop_enabled'), default=True)

    # Non-admin edits are staged for moderation.
    if current_user.role not in ['super_admin', 'dept_admin']:
        create_moderation_item(
            'music_sequence',
            sequence.id,
            force_for_admin=True,
            payload_json={
                'mode': 'update',
                'items': validated,
                'loop_enabled': loop_enabled
            }
        )
        db.session.commit()
        audit_action('music_sequence.save.pending', details={
            'music_sequence_id': sequence.id,
            'items_count': len(validated),
            'loop_enabled': loop_enabled
        })
        socketio.emit('update_moderation_count')
        flash("Music sequence changes submitted for moderation approval.", "info")
        return jsonify({
            'status': 'success',
            'pending_moderation': True,
            'message': 'Music sequence changes submitted for moderation approval.'
        })

    MusicSequenceItem.query.filter_by(music_sequence_id=sequence.id).delete()
    for idx, item in enumerate(validated, start=1):
        db.session.add(MusicSequenceItem(
            music_sequence_id=sequence.id,
            media_id=item['media_id'],
            item_order=idx,
            start_offset_sec=item['start_offset_sec'],
            end_offset_sec=item['end_offset_sec'],
            fade_in_sec=item['fade_in_sec'],
            fade_out_sec=item['fade_out_sec']
        ))

    sequence.loop_enabled = loop_enabled

    db.session.commit()
    audit_action('music_sequence.save', details={
        'music_sequence_id': sequence.id,
        'items_count': len(validated),
        'loop_enabled': sequence.loop_enabled
    })
    socketio.emit('playlist_update')
    flash("Music sequence saved.", "success")
    return jsonify({'status': 'success', 'message': 'Music sequence saved.'})

@main_bp.route('/music_sequence/update/<int:id>', methods=['POST'])
@login_required
def update_music_sequence_details(id):
    sequence = get_authorized_music_sequences().filter_by(id=id).first_or_404()
    new_name = (request.form.get('name') or '').strip()
    if new_name:
        old_name = sequence.name
        sequence.name = new_name
        db.session.commit()
        audit_action('music_sequence.rename', details={
            'music_sequence_id': sequence.id,
            'old_name': old_name,
            'new_name': sequence.name
        })
        flash("Music sequence renamed.", "success")
    return redirect(url_for('main.music_sequences_view'))

@main_bp.route('/music_sequence/delete/<int:id>', methods=['POST'])
@login_required
def delete_music_sequence(id):
    if not can_manage_infrastructure():
        flash("Access Denied.", "danger")
        return redirect(url_for('main.music_sequences_view'))

    sequence = get_authorized_music_sequences().filter_by(id=id).first_or_404()
    sequence_name = sequence.name

    Screen.query.filter_by(music_sequence_id=sequence.id).update(dict(music_sequence_id=None))
    ScreenGroup.query.filter_by(music_sequence_id=sequence.id).update(dict(music_sequence_id=None))

    db.session.delete(sequence)
    db.session.commit()
    audit_action('music_sequence.delete', details={'music_sequence_id': id, 'name': sequence_name})
    socketio.emit('playlist_update')
    flash(f"Music sequence '{sequence_name}' deleted and unassigned.", "success")
    return redirect(url_for('main.music_sequences_view'))

# =======================
# SCREEN & GROUP LOGIC (SECURED)
# =======================
def create_slug(name):
    # Convert "Lobby Screen #1" -> "lobby-screen-1"
    slug = name.lower()
    slug = re.sub(r'[^a-z0-9-]', '-', slug)
    slug = re.sub(r'-+', '-', slug)
    return slug.strip('-')

@main_bp.route('/screens')
@login_required
def screens_view():
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip()
    query = get_authorized_query(Screen)
    if search_query:
        query = query.filter(Screen.name.ilike(f"%{search_query}%"))
    screens_pagination = query.order_by(Screen.id.desc()).paginate(
        page=page,
        per_page=DEFAULT_PAGE_SIZE,
        error_out=False
    )
    screens = screens_pagination.items
    now = datetime.utcnow()
    for s in screens:
        is_online = False
        if s.last_seen:
            if (now - s.last_seen).total_seconds() < 60:
                is_online = True
        s.is_online = is_online
        
    groups = get_assignable_groups().all()
    playlists = get_assignable_playlists().all()
    music_sequences = get_assignable_music_sequences().all()
    screen_moderation = get_entity_moderation_map('screen')
    return render_template(
        'dashboard/screens.html',
        screens=screens,
        screens_total=screens_pagination.total,
        screens_pagination=screens_pagination,
        search_query=search_query,
        groups=groups,
        playlists=playlists,
        music_sequences=music_sequences,
        screen_moderation=screen_moderation
    )

@main_bp.route('/groups')
@login_required
def groups_view():
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip()
    query = get_authorized_query(ScreenGroup)
    if search_query:
        query = query.filter(ScreenGroup.name.ilike(f"%{search_query}%"))
    groups_pagination = query.order_by(ScreenGroup.id.desc()).paginate(
        page=page,
        per_page=DEFAULT_PAGE_SIZE,
        error_out=False
    )
    groups = groups_pagination.items
    playlists = get_assignable_playlists().all()
    music_sequences = get_assignable_music_sequences().all()
    now = datetime.utcnow()
    for g in groups:
        for s in g.screens:
            s.status = 'online' if s.last_seen and (now - s.last_seen).total_seconds() < 60 else 'offline'
    group_moderation = get_entity_moderation_map('screen_group')
    return render_template(
        'dashboard/groups.html',
        groups=groups,
        groups_total=groups_pagination.total,
        groups_pagination=groups_pagination,
        search_query=search_query,
        playlists=playlists,
        music_sequences=music_sequences,
        group_moderation=group_moderation
    )

@main_bp.route('/api/screens/status')
@login_required
def api_screens_status():
    ids_raw = (request.args.get('ids') or '').strip()
    requested_ids = []
    if ids_raw:
        for token in ids_raw.split(','):
            parsed = _safe_int(token.strip())
            if parsed:
                requested_ids.append(parsed)

    query = get_authorized_query(Screen)
    if requested_ids:
        query = query.filter(Screen.id.in_(requested_ids))

    rows = query.with_entities(Screen.id, Screen.last_seen).all()
    now = datetime.utcnow()

    statuses = {}
    online_count = 0
    for sid, last_seen in rows:
        is_online = bool(last_seen and (now - last_seen).total_seconds() < 60)
        if is_online:
            online_count += 1
        statuses[str(sid)] = {
            'online': is_online,
            'last_seen': f"{last_seen.isoformat()}Z" if last_seen else None
        }

    total = len(rows)
    return jsonify({
        'statuses': statuses,
        'counts': {
            'online': online_count,
            'offline': max(total - online_count, 0)
        }
    })

@main_bp.route('/add_screen', methods=['POST'])
@login_required
def add_screen():
    if not can_manage_infrastructure(): return redirect(url_for('main.dashboard'))
    
    name = request.form.get('name')
    if name:
        dept_id = current_user.department_id if current_user.role != 'super_admin' else None
        
        # 1. Generate base slug from name
        base_slug = create_slug(name)
        final_slug = base_slug
        
        # 2. Ensure Uniqueness (e.g. lobby-tv -> lobby-tv-1)
        counter = 1
        # Check if slug exists in DB. Loop until we find a free one.
        while Screen.query.filter_by(slug=final_slug).first():
            final_slug = f"{base_slug}-{counter}"
            counter += 1

        # 3. Create Screen with Slug
        new_screen = Screen(
            name=name, 
            slug=final_slug,  # <--- SAVE SLUG
            department_id=dept_id,
            created_by=current_user.id
        )
        db.session.add(new_screen)
        db.session.commit()
        audit_action('screen.create', details={'screen_id': new_screen.id, 'name': new_screen.name, 'slug': new_screen.slug})
        create_moderation_item('screen', new_screen.id, force_for_admin=(current_user.role == 'dept_admin'))
        db.session.commit()
        socketio.emit('update_moderation_count')
        if current_user.role == 'dept_admin':
            flash(f"Screen '{new_screen.name}' created and submitted for moderation.", "info")
        else:
            flash(f"Screen '{new_screen.name}' created. Use the screen menu to open/copy its secure player URL.", "success")
        
    return redirect(request.referrer or url_for('main.dashboard'))

@main_bp.route('/screen/update/<int:id>', methods=['POST'])
@login_required
def update_screen_details(id):
    screen = get_authorized_query(Screen).filter_by(id=id).first_or_404()
    new_name = request.form.get('name') or screen.name
    group_id_raw = request.form.get('group_id')
    group_id = _safe_int(group_id_raw) if group_id_raw else None
    if group_id and not get_assignable_groups().filter_by(id=group_id).first():
        group_id = None
    music_sequence_id = sanitize_music_sequence_assignment(request.form.get('music_sequence_id'))

    global_vol = screen.volume if screen.volume is not None else 100
    gv_raw = request.form.get('global_volume')
    if gv_raw:
        try:
            global_vol = int(gv_raw)
        except ValueError:
            pass

    volume_override = ('volume_override' in request.form)
    inherit = ('inherit_layout' in request.form)
    resolution = request.form.get('resolution') or screen.resolution

    layout_config = screen.layout_config
    zone_map = screen.zone_map
    legacy_playlist_id = screen.playlist_id

    if inherit:
        layout_config = None
        zone_map = None
        legacy_playlist_id = None
        music_sequence_id = None
    else:
        layout_json = request.form.get('layout_config_json')
        if layout_json:
            try:
                layout_config = json.loads(layout_json)
            except json.JSONDecodeError:
                pass

        zone_map_json = request.form.get('zone_map_json')
        if zone_map_json:
            try:
                zone_map = json.loads(zone_map_json)
            except json.JSONDecodeError:
                pass
        zone_map, legacy_playlist_id = sanitize_zone_map_assignments(zone_map)

    # Non-super-admin edits are staged for moderation and do not go live immediately.
    if current_user.role != 'super_admin':
        payload = {
            'mode': 'update',
            'name': new_name,
            'group_id': group_id,
            'volume': global_vol,
            'volume_override': volume_override,
            'resolution': resolution,
            'layout_config': layout_config,
            'zone_map': zone_map,
            'playlist_id': legacy_playlist_id,
            'music_sequence_id': music_sequence_id
        }
        create_moderation_item('screen', screen.id, force_for_admin=True, payload_json=payload)
        db.session.commit()
        audit_action('screen.update_submitted', details={'screen_id': screen.id, 'name': new_name})
        socketio.emit('update_moderation_count')
        flash("Screen changes submitted for moderation approval.", "info")
        return redirect(url_for('main.screens_view'))

    screen.name = new_name
    screen.group_id = group_id
    screen.volume = global_vol
    screen.volume_override = volume_override
    screen.resolution = resolution
    screen.layout_config = layout_config
    screen.zone_map = zone_map
    screen.playlist_id = legacy_playlist_id
    screen.music_sequence_id = music_sequence_id

    db.session.commit()
    audit_action('screen.update', details={'screen_id': screen.id, 'name': screen.name, 'group_id': screen.group_id})
    socketio.emit('playlist_update')
    flash("Screen layout and settings updated.", "success")
    return redirect(url_for('main.screens_view'))

@main_bp.route('/screen/delete/<int:id>', methods=['POST'])
@login_required
def delete_screen(id):
    screen = get_authorized_query(Screen).filter_by(id=id).first_or_404()
    screen_name = screen.name
    db.session.delete(screen)
    db.session.commit()
    audit_action('screen.delete', details={'screen_id': id, 'name': screen_name})
    flash("Screen deleted.", "success")
    return redirect(url_for('main.screens_view'))

@main_bp.route('/add_group', methods=['POST'])
@login_required
def add_group():
    if not can_manage_infrastructure(): return redirect(url_for('main.dashboard'))
    
    name = request.form.get('name')
    if name:
        dept_id = current_user.department_id if current_user.role != 'super_admin' else None
        
        # --- SAVE CREATOR ---
        new_group = ScreenGroup(
            name=name, 
            department_id=dept_id,
            created_by=current_user.id
        )
        db.session.add(new_group)
        db.session.commit()
        audit_action('group.create', details={'group_id': new_group.id, 'name': new_group.name})
        create_moderation_item('screen_group', new_group.id, force_for_admin=(current_user.role == 'dept_admin'))
        db.session.commit()
        socketio.emit('update_moderation_count')
        if current_user.role == 'dept_admin':
            flash(f"Group '{new_group.name}' created and submitted for moderation.", "info")
        else:
            flash(f"Group '{new_group.name}' created.", "success")
        
    return redirect(request.referrer or url_for('main.dashboard'))

@main_bp.route('/group/update/<int:id>', methods=['POST'])
@login_required
def update_group_details(id):
    group = get_authorized_query(ScreenGroup).filter_by(id=id).first_or_404()

    new_name = request.form.get('name') or group.name
    resolution = request.form.get('resolution') or group.resolution

    global_vol = group.volume if group.volume is not None else 100
    gv_raw = request.form.get('global_volume')
    if gv_raw:
        try:
            global_vol = int(gv_raw)
        except ValueError:
            pass
    volume_override = ('volume_override' in request.form)
    music_sequence_id = sanitize_music_sequence_assignment(request.form.get('music_sequence_id'))

    layout_config = group.layout_config
    layout_json = request.form.get('layout_config_json')
    if layout_json:
        try:
            layout_config = json.loads(layout_json)
        except json.JSONDecodeError:
            pass

    zone_map = group.zone_map
    legacy_playlist_id = group.playlist_id
    zone_map_json = request.form.get('zone_map_json')
    if zone_map_json:
        try:
            zone_map = json.loads(zone_map_json)
        except json.JSONDecodeError:
            pass
    zone_map, legacy_playlist_id = sanitize_zone_map_assignments(zone_map)

    # Non-super-admin edits are staged for moderation and do not go live immediately.
    if current_user.role != 'super_admin':
        payload = {
            'mode': 'update',
            'name': new_name,
            'resolution': resolution,
            'volume': global_vol,
            'volume_override': volume_override,
            'layout_config': layout_config,
            'zone_map': zone_map,
            'playlist_id': legacy_playlist_id,
            'music_sequence_id': music_sequence_id
        }
        create_moderation_item('screen_group', group.id, force_for_admin=True, payload_json=payload)
        db.session.commit()
        audit_action('group.update_submitted', details={'group_id': group.id, 'name': new_name})
        socketio.emit('update_moderation_count')
        flash("Group changes submitted for moderation approval.", "info")
        return redirect(url_for('main.groups_view'))

    group.name = new_name
    group.resolution = resolution
    group.volume = global_vol
    group.volume_override = volume_override
    group.layout_config = layout_config
    group.zone_map = zone_map
    group.playlist_id = legacy_playlist_id
    group.music_sequence_id = music_sequence_id

    db.session.commit()
    audit_action('group.update', details={'group_id': group.id, 'name': group.name})
    socketio.emit('playlist_update')
    flash(f"Group '{group.name}' layout and settings updated.", "success")
    return redirect(url_for('main.groups_view'))

@main_bp.route('/group/delete/<int:id>', methods=['POST'])
@login_required
def delete_group(id):
    group = get_authorized_query(ScreenGroup).filter_by(id=id).first_or_404()
    group_name = group.name
    db.session.delete(group)
    db.session.commit()
    audit_action('group.delete', details={'group_id': id, 'name': group_name})
    flash("Group disbanded.", "warning")
    return redirect(url_for('main.groups_view'))

@main_bp.route('/assign_group', methods=['POST'])
@login_required
def assign_group():
    if not can_manage_infrastructure(): return redirect(url_for('main.dashboard'))
    
    screen = get_authorized_query(Screen).filter_by(id=request.form.get('screen_id')).first_or_404()
    group_id = _safe_int(request.form.get('group_id'))
    if group_id:
        group = get_assignable_groups().filter_by(id=group_id).first()
        if not group:
            flash("Selected group is pending approval and cannot be assigned yet.", "warning")
            return redirect(request.referrer or url_for('main.dashboard'))
        screen.group_id = group.id
    else:
        screen.group_id = None
    db.session.commit()
    audit_action('screen.assign_group', details={'screen_id': screen.id, 'group_id': screen.group_id})
    return redirect(request.referrer or url_for('main.dashboard'))

@main_bp.route('/assign_playlist', methods=['POST'])
@login_required
def assign_playlist():
    if not can_manage_infrastructure(): return redirect(url_for('main.dashboard'))

    if 'group_id' in request.form:
        target = get_authorized_query(ScreenGroup).filter_by(id=request.form.get('group_id')).first_or_404()
    else:
        target = get_authorized_query(Screen).filter_by(id=request.form.get('screen_id')).first_or_404()
        
    playlist_id = _safe_int(request.form.get('playlist_id'))
    if playlist_id:
        playlist = get_assignable_playlists().filter_by(id=playlist_id).first()
        if not playlist:
            flash("Selected playlist is pending approval and cannot be assigned yet.", "warning")
            return redirect(request.referrer or url_for('main.dashboard'))
        target.playlist_id = playlist.id
    else:
        target.playlist_id = None
    db.session.commit()
    audit_action('assign.playlist', details={
        'target_type': 'group' if 'group_id' in request.form else 'screen',
        'target_id': target.id,
        'playlist_id': target.playlist_id
    })
    socketio.emit('playlist_update')
    return redirect(request.referrer or url_for('main.dashboard'))

# =======================
# MODERATION (Admins Only)
# =======================
@main_bp.route('/moderation')
@login_required
def moderation():
    if not can_manage_infrastructure():
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    # Get sort parameter from URL (default to 'date')
    sort_by = request.args.get('sort_by', 'date')

    # Start with pending media
    query = Media.query.filter_by(status='pending').join(User)

    # Filter by department if the user is a Dept Admin
    if current_user.role == 'dept_admin' and current_user.department_id:
        query = query.filter(User.department_id == current_user.department_id)
    
    # Apply Sorting
    if sort_by == 'user':
        query = query.order_by(User.username.asc())
    elif sort_by == 'dept':
        # Join Department to sort by its name
        query = query.outerjoin(Department).order_by(Department.name.asc())
    else:
        # Default: Newest first
        query = query.order_by(Media.created_at.desc())

    pending_media = query.all()

    pending_items_query = ModerationItem.query.filter_by(status='pending').join(
        User, ModerationItem.created_by == User.id
    )
    if current_user.role == 'dept_admin' and current_user.department_id:
        pending_items_query = pending_items_query.filter(User.department_id == current_user.department_id)

    pending_items = pending_items_query.order_by(ModerationItem.created_at.desc()).all()

    pending_playlists = []
    pending_surveys = []
    pending_templates = []
    pending_screens = []
    pending_groups = []
    pending_music_sequences = []

    for item in pending_items:
        if item.entity_type == 'playlist':
            entity = Playlist.query.get(item.entity_id)
            if entity: pending_playlists.append((item, entity))
        elif item.entity_type == 'survey':
            entity = Survey.query.get(item.entity_id)
            if entity: pending_surveys.append((item, entity))
        elif item.entity_type == 'template':
            entity = Template.query.get(item.entity_id)
            if entity: pending_templates.append((item, entity))
        elif item.entity_type == 'screen':
            entity = Screen.query.get(item.entity_id)
            if entity: pending_screens.append((item, entity))
        elif item.entity_type == 'screen_group':
            entity = ScreenGroup.query.get(item.entity_id)
            if entity: pending_groups.append((item, entity))
        elif item.entity_type == 'music_sequence':
            entity = MusicSequence.query.get(item.entity_id)
            if entity: pending_music_sequences.append((item, entity))

    def sort_pending_pairs(pairs):
        if sort_by == 'user':
            return sorted(pairs, key=lambda x: (x[0].creator.username.lower() if x[0].creator else ''))
        if sort_by == 'dept':
            return sorted(
                pairs,
                key=lambda x: (
                    x[0].creator.department.name.lower()
                    if x[0].creator and x[0].creator.department else 'zzzz'
                )
            )
        return sorted(pairs, key=lambda x: x[0].created_at, reverse=True)

    pending_playlists = sort_pending_pairs(pending_playlists)
    pending_surveys = sort_pending_pairs(pending_surveys)
    pending_templates = sort_pending_pairs(pending_templates)
    pending_screens = sort_pending_pairs(pending_screens)
    pending_groups = sort_pending_pairs(pending_groups)
    pending_music_sequences = sort_pending_pairs(pending_music_sequences)

    return render_template(
        'dashboard/moderation.html',
        media=pending_media,
        pending_playlists=pending_playlists,
        pending_surveys=pending_surveys,
        pending_templates=pending_templates,
        pending_screens=pending_screens,
        pending_groups=pending_groups,
        pending_music_sequences=pending_music_sequences,
        current_sort=sort_by
    )

@main_bp.route('/media/bulk_moderate', methods=['POST'])
@login_required
def bulk_moderate():
    if not can_manage_infrastructure(): return redirect(url_for('main.dashboard'))
    ids = request.form.getlist('media_ids')
    action = request.form.get('action') 
    
    count = 0
    for media_id in ids:
        media = Media.query.get(media_id)
        if media:
            if action == 'approve':
                # --- AUTO-RENAME ON CONFLICT DURING BULK APPROVE ---
                base_name = media.name
                name_part, ext_part = os.path.splitext(base_name)
                final_name = base_name
                counter = 1
                while Media.query.filter_by(folder_id=media.folder_id, name=final_name, status='approved').first():
                    final_name = f"{name_part}_{counter}{ext_part}"
                    counter += 1
                
                media.name = final_name
                media.status = 'approved'
                # ---------------------------------------------------
                count += 1
            elif action == 'reject':
                try:
                    if media.file_type != 'web' and media.file_type != 'youtube':
                        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], media.filename)
                        if os.path.exists(file_path): os.remove(file_path)
                except Exception as exc:
                    current_app.logger.warning("Failed to remove local media file during delete: %s", exc)
                db.session.delete(media)
                count += 1
    db.session.commit()
    audit_action('moderation.media.bulk', details={'action': action, 'count': count})
    msg_type = "success" if action == 'approve' else "warning"
    flash(f"{'Approved' if action == 'approve' else 'Rejected'} {count} items.", msg_type)
    return redirect(url_for('main.moderation'))

@main_bp.route('/media/approve/<int:id>', methods=['POST'])
@login_required
def approve_media(id):
    if not can_manage_infrastructure():
        return redirect(url_for('main.dashboard'))
        
    media = Media.query.get_or_404(id)
    
    # Final safety check: if a file with this name ALREADY exists as 'approved'
    # in the same folder, we shouldn't have two approved files with same name.
    existing = Media.query.filter_by(
        folder_id=media.folder_id, 
        name=media.name, 
        status='approved'
    ).first()
    
    if existing:
        flash(f"Conflict: A file named {media.name} is already approved in this folder.", "warning")
        return redirect(url_for('main.moderation'))

    media.status = 'approved'
    db.session.commit()
    audit_action('moderation.media.approve', details={'media_id': media.id, 'name': media.name})
    if media.uploaded_by and media.uploaded_by != current_user.id:
        dispatch_notifications(
            recipient_ids=[media.uploaded_by],
            category='moderation_updates',
            event_key='media.approved',
            title='Your Upload Was Approved',
            message=f'{display_name(current_user)} approved your upload "{media.name}".',
            actor_id=current_user.id,
            action_url=url_for('main.library', _external=True),
            payload_json={'media_id': media.id, 'name': media.name, 'status': 'approved'},
        )
        socketio.emit('update_notifications')
    
    # Notify sidebar and library
    socketio.emit('update_moderation_count')
    flash(f"Approved {media.name}", "success")
    return redirect(url_for('main.moderation'))

@main_bp.route('/media/reject/<int:id>', methods=['POST'])
@login_required
def reject_media(id):
    if not can_manage_infrastructure(): return redirect(url_for('main.dashboard'))
    media = Media.query.get_or_404(id)
    uploader_id = media.uploaded_by
    media_name = media.name
    PlaylistItem.query.filter_by(media_id=media.id).delete()
    MusicSequenceItem.query.filter_by(media_id=media.id).delete()
    db.session.delete(media)
    db.session.commit()
    audit_action('moderation.media.reject', details={'media_id': media.id, 'name': media.filename})
    if uploader_id and uploader_id != current_user.id:
        dispatch_notifications(
            recipient_ids=[uploader_id],
            category='moderation_updates',
            event_key='media.rejected',
            title='Your Upload Was Rejected',
            message=f'{display_name(current_user)} rejected your upload "{media_name}".',
            actor_id=current_user.id,
            action_url=url_for('main.library', _external=True),
            payload_json={'name': media_name, 'status': 'rejected'},
        )
        socketio.emit('update_notifications')
    flash(f"Rejected {media.filename}", "warning")
    return redirect(url_for('main.moderation'))

@main_bp.route('/moderation/approve/<entity_type>/<int:entity_id>', methods=['POST'])
@login_required
def approve_entity(entity_type, entity_id):
    if not can_manage_infrastructure():
        return redirect(url_for('main.dashboard'))

    allowed_types = {
        'playlist': Playlist,
        'survey': Survey,
        'template': Template,
        'screen': Screen,
        'screen_group': ScreenGroup,
        'music_sequence': MusicSequence
    }
    if entity_type not in allowed_types:
        flash("Invalid moderation item.", "danger")
        return redirect(url_for('main.moderation'))

    moderation_item = ModerationItem.query.filter_by(
        entity_type=entity_type, entity_id=entity_id, status='pending'
    ).first_or_404()
    creator_id = moderation_item.created_by

    if entity_type == 'screen':
        entity = Screen.query.get(entity_id)
        if entity and moderation_item.payload_json and moderation_item.payload_json.get('mode') == 'update':
            payload = moderation_item.payload_json
            entity.name = payload.get('name', entity.name)
            entity.group_id = payload.get('group_id')
            entity.volume = payload.get('volume', entity.volume)
            entity.volume_override = payload.get('volume_override', entity.volume_override)
            entity.resolution = payload.get('resolution', entity.resolution)
            entity.layout_config = payload.get('layout_config')
            entity.zone_map = payload.get('zone_map')
            entity.playlist_id = payload.get('playlist_id')
            entity.music_sequence_id = payload.get('music_sequence_id')
    elif entity_type == 'screen_group':
        entity = ScreenGroup.query.get(entity_id)
        if entity and moderation_item.payload_json and moderation_item.payload_json.get('mode') == 'update':
            payload = moderation_item.payload_json
            entity.name = payload.get('name', entity.name)
            entity.resolution = payload.get('resolution', entity.resolution)
            entity.volume = payload.get('volume', entity.volume)
            entity.volume_override = payload.get('volume_override', entity.volume_override)
            entity.layout_config = payload.get('layout_config')
            entity.zone_map = payload.get('zone_map')
            entity.playlist_id = payload.get('playlist_id')
            entity.music_sequence_id = payload.get('music_sequence_id')
    elif entity_type == 'music_sequence':
        entity = MusicSequence.query.get(entity_id)
        if entity and moderation_item.payload_json and moderation_item.payload_json.get('mode') == 'update':
            payload = moderation_item.payload_json
            items = payload.get('items') or []
            MusicSequenceItem.query.filter_by(music_sequence_id=entity.id).delete()
            for idx, raw in enumerate(items, start=1):
                media_id = _safe_int((raw or {}).get('media_id'))
                media_obj = Media.query.get(media_id) if media_id else None
                if not media_obj or media_obj.file_type != 'audio' or media_obj.status != 'approved':
                    continue
                start_offset = _parse_non_negative_float(raw.get('start_offset_sec'), 0.0)
                end_offset = _parse_optional_float(raw.get('end_offset_sec'))
                if end_offset is not None and end_offset <= start_offset:
                    end_offset = None
                fade_in = _parse_non_negative_float(raw.get('fade_in_sec'), 0.0)
                fade_out = _parse_non_negative_float(raw.get('fade_out_sec'), 0.0)
                if end_offset is not None:
                    trimmed_span = max(end_offset - start_offset, 0.0)
                    fade_in = min(fade_in, trimmed_span)
                    fade_out = min(fade_out, trimmed_span)
                    if (fade_in + fade_out) > trimmed_span:
                        fade_out = max(0.0, trimmed_span - fade_in)
                db.session.add(MusicSequenceItem(
                    music_sequence_id=entity.id,
                    media_id=media_id,
                    item_order=idx,
                    start_offset_sec=start_offset,
                    end_offset_sec=end_offset,
                    fade_in_sec=fade_in,
                    fade_out_sec=fade_out
                ))
            entity.loop_enabled = _bool_from_any(payload.get('loop_enabled'), default=entity.loop_enabled)

    moderation_item.status = 'approved'
    moderation_item.reviewed_by = current_user.id
    moderation_item.reviewed_at = datetime.utcnow()
    db.session.commit()
    audit_action('moderation.entity.approve', details={'entity_type': entity_type, 'entity_id': entity_id})
    if creator_id and creator_id != current_user.id:
        dispatch_notifications(
            recipient_ids=[creator_id],
            category='moderation_updates',
            event_key=f'{entity_type}.approved',
            title=f'{entity_type.replace("_", " ").title()} Approved',
            message=f'{display_name(current_user)} approved your {entity_type.replace("_", " ")} submission.',
            actor_id=current_user.id,
            action_url=url_for('main.moderation', _external=True),
            payload_json={'entity_type': entity_type, 'entity_id': entity_id, 'status': 'approved'},
        )
        socketio.emit('update_notifications')
    socketio.emit('update_moderation_count')
    socketio.emit('playlist_update')
    flash(f"{entity_type.title()} approved.", "success")
    return redirect(url_for('main.moderation'))

@main_bp.route('/moderation/reject/<entity_type>/<int:entity_id>', methods=['POST'])
@login_required
def reject_entity(entity_type, entity_id):
    if not can_manage_infrastructure():
        return redirect(url_for('main.dashboard'))

    moderation_item = ModerationItem.query.filter_by(
        entity_type=entity_type, entity_id=entity_id, status='pending'
    ).first_or_404()
    creator_id = moderation_item.created_by

    if entity_type == 'playlist':
        entity = Playlist.query.get(entity_id)
        if entity:
            PlaylistItem.query.filter_by(playlist_id=entity.id).delete()
            db.session.delete(entity)
    elif entity_type == 'survey':
        entity = Survey.query.get(entity_id)
        if entity:
            PlaylistItem.query.filter_by(survey_id=entity.id).delete()
            db.session.delete(entity)
    elif entity_type == 'template':
        entity = Template.query.get(entity_id)
        if entity:
            proxy_media_items = Media.query.filter(
                (Media.name.like(f"{TEMPLATE_MEDIA_PREFIX}{entity.id}:%")) |
                (Media.filename.like(f"%/t/{entity.id}%"))
            ).all()
            for proxy_media in proxy_media_items:
                PlaylistItem.query.filter_by(media_id=proxy_media.id).delete()
                db.session.delete(proxy_media)
            db.session.delete(entity)
    elif entity_type == 'screen':
        entity = Screen.query.get(entity_id)
        if entity and not (moderation_item.payload_json and moderation_item.payload_json.get('mode') == 'update'):
            db.session.delete(entity)
    elif entity_type == 'screen_group':
        entity = ScreenGroup.query.get(entity_id)
        if entity and not (moderation_item.payload_json and moderation_item.payload_json.get('mode') == 'update'):
            Screen.query.filter_by(group_id=entity.id).update(dict(group_id=None))
            db.session.delete(entity)
    elif entity_type == 'music_sequence':
        entity = MusicSequence.query.get(entity_id)
        if entity and not (moderation_item.payload_json and moderation_item.payload_json.get('mode') == 'update'):
            Screen.query.filter_by(music_sequence_id=entity.id).update(dict(music_sequence_id=None))
            ScreenGroup.query.filter_by(music_sequence_id=entity.id).update(dict(music_sequence_id=None))
            db.session.delete(entity)
    else:
        flash("Invalid moderation item.", "danger")
        return redirect(url_for('main.moderation'))

    moderation_item.status = 'rejected'
    moderation_item.reviewed_by = current_user.id
    moderation_item.reviewed_at = datetime.utcnow()
    db.session.commit()
    audit_action('moderation.entity.reject', details={'entity_type': entity_type, 'entity_id': entity_id})
    if creator_id and creator_id != current_user.id:
        dispatch_notifications(
            recipient_ids=[creator_id],
            category='moderation_updates',
            event_key=f'{entity_type}.rejected',
            title=f'{entity_type.replace("_", " ").title()} Rejected',
            message=f'{display_name(current_user)} rejected your {entity_type.replace("_", " ")} submission.',
            actor_id=current_user.id,
            action_url=url_for('main.moderation', _external=True),
            payload_json={'entity_type': entity_type, 'entity_id': entity_id, 'status': 'rejected'},
        )
        socketio.emit('update_notifications')
    socketio.emit('update_moderation_count')
    socketio.emit('playlist_update')
    flash(f"{entity_type.title()} rejected.", "warning")
    return redirect(url_for('main.moderation'))

@main_bp.app_context_processor
def inject_pending_moderation():
    if current_user.is_authenticated and current_user.role in ['super_admin', 'dept_admin']:
        # Get count of pending items
        query = Media.query.filter_by(status='pending')
        # Apply department filtering if necessary
        if current_user.role == 'dept_admin' and current_user.department_id:
            query = query.join(User).filter(User.department_id == current_user.department_id)
            
        media_count = query.count()
        q2 = ModerationItem.query.filter_by(status='pending').join(User, ModerationItem.created_by == User.id)
        if current_user.role == 'dept_admin' and current_user.department_id:
            q2 = q2.filter(User.department_id == current_user.department_id)
        return dict(pending_mod_count=media_count + q2.count())
    return dict(pending_mod_count=0)


@main_bp.app_context_processor
def inject_notification_unread():
    if not current_user.is_authenticated:
        return dict(unread_notification_count=0)
    unread_count = Notification.query.filter_by(recipient_id=current_user.id, read_at=None).count()
    return dict(unread_notification_count=unread_count)

@main_bp.route('/api/moderation/count')
@login_required
def get_moderation_count():
    if current_user.role not in ['super_admin', 'dept_admin']:
        return jsonify({'count': 0})

    query = Media.query.filter_by(status='pending')
    
    # Apply Department isolation for Dept Admins
    if current_user.role == 'dept_admin' and current_user.department_id:
        query = query.join(User).filter(User.department_id == current_user.department_id)
        
    media_count = query.count()
    q2 = ModerationItem.query.filter_by(status='pending').join(User, ModerationItem.created_by == User.id)
    if current_user.role == 'dept_admin' and current_user.department_id:
        q2 = q2.filter(User.department_id == current_user.department_id)
    return jsonify({'count': media_count + q2.count()})

# =======================
# TEMPLATES (Canva-lite Editor)
# =======================
@main_bp.route('/templates')
@login_required
def templates_view():
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip()
    query = get_authorized_templates()
    if search_query:
        query = query.filter(Template.name.ilike(f"%{search_query}%"))
    templates_pagination = query.order_by(Template.created_at.desc()).paginate(
        page=page,
        per_page=DEFAULT_PAGE_SIZE,
        error_out=False
    )
    templates = templates_pagination.items
    template_moderation = get_entity_moderation_map('template')
    return render_template(
        'dashboard/templates_manager.html',
        templates=templates,
        templates_total=templates_pagination.total,
        templates_pagination=templates_pagination,
        search_query=search_query,
        template_moderation=template_moderation
    )

@main_bp.route('/templates/create', methods=['POST'])
@login_required
def create_template():
    name = request.form.get('name', 'Untitled Template')
    width = request.form.get('width', 1920, type=int)
    height = request.form.get('height', 1080, type=int)
    embedded_mode = request.form.get('embedded') == '1'
    dept_id = current_user.department_id if current_user.role != 'super_admin' else None

    new_template = Template(
        name=name,
        width=width,
        height=height,
        layout_json=[],
        department_id=dept_id,
        created_by=current_user.id
    )
    db.session.add(new_template)
    db.session.commit()
    audit_action('template.create', details={'template_id': new_template.id, 'name': new_template.name})
    create_moderation_item('template', new_template.id)
    db.session.commit()
    if current_user.role in ['super_admin', 'dept_admin']:
        flash(f"Template '{new_template.name}' created.", "success")
    else:
        socketio.emit('update_moderation_count')
        flash(f"Template '{new_template.name}' submitted for moderation approval.", "info")
    if embedded_mode:
        return jsonify({
            'status': 'success',
            'template': {
                'id': new_template.id,
                'name': new_template.name,
                'width': new_template.width,
                'height': new_template.height,
            },
            'edit_url': url_for('main.edit_template', id=new_template.id, embedded=1)
        })
    return redirect(url_for('main.edit_template', id=new_template.id))

@main_bp.route('/templates/edit/<int:id>')
@login_required
def edit_template(id):
    template = get_authorized_templates().filter_by(id=id).first_or_404()
    embedded_mode = request.args.get('embedded') == '1'
    return render_template('dashboard/template_editor.html', template=template, embedded_mode=embedded_mode)

@main_bp.route('/api/templates/save/<int:id>', methods=['POST'])
@login_required
def save_template_api(id):
    """Saves the Fabric.js JSON payload to the Template database model."""
    try:
        template = get_authorized_templates().filter_by(id=id).first_or_404()
        data = request.get_json()
        
        if data and 'layout_json' in data:
            template.layout_json = data['layout_json']
            if 'name' in data: 
                template.name = data['name']
            if 'width' in data:
                width_val = int(data['width']) if str(data['width']).isdigit() else None
                if width_val and width_val >= 320:
                    template.width = width_val
            if 'height' in data:
                height_val = int(data['height']) if str(data['height']).isdigit() else None
                if height_val and height_val >= 320:
                    template.height = height_val
                
            db.session.commit()
            audit_action('template.save', details={'template_id': template.id, 'name': template.name})
            socketio.emit('playlist_update')
            return jsonify({
                'status': 'success',
                'message': 'Template saved successfully',
                'template': {
                    'id': template.id,
                    'name': template.name,
                    'width': template.width,
                    'height': template.height,
                }
            })
            
        return jsonify({'status': 'error', 'message': 'Invalid payload data'}), 400
        
    except Exception as e:
        current_app.logger.error(f"Error saving template {id}: {str(e)}")
        db.session.rollback()
        return jsonify({'status': 'error', 'message': 'Internal server error during save'}), 500
    
@main_bp.route('/api/templates/library_images')
@login_required
def get_template_library_images():
    folder_id = request.args.get('folder_id', type=int)
    search_query = request.args.get('q', '').strip()
    
    # 1. Fetch Folders (Filtered by search if applicable)
    f_query = MediaFolder.query
    if current_user.role == 'dept_admin' and current_user.department_id:
        f_query = f_query.filter_by(department_id=current_user.department_id)
    elif current_user.role not in ['super_admin', 'dept_admin']:
        f_query = f_query.filter_by(created_by=current_user.id)
    
    if search_query:
        folders = [] # Usually hide folders in library search to focus on files
    else:
        folders = f_query.filter_by(parent_id=folder_id).all()
    
    # 2. Fetch Images
    m_query = Media.query.filter_by(file_type='image', status='approved')
    if current_user.role == 'dept_admin' and current_user.department_id:
        m_query = m_query.join(User).filter(User.department_id == current_user.department_id)
    elif current_user.role not in ['super_admin', 'dept_admin']:
        m_query = m_query.filter_by(uploaded_by=current_user.id)
        
    if search_query:
        m_query = m_query.filter(Media.name.ilike(f'%{search_query}%'))
    else:
        m_query = m_query.filter_by(folder_id=folder_id)
        
    images = m_query.order_by(Media.created_at.desc()).all()
    
    current_folder = f_query.filter_by(id=folder_id).first() if folder_id else None

    return jsonify({
        'status': 'success',
        'parent_id': current_folder.parent_id if current_folder else None,
        'current_folder_name': current_folder.name if current_folder else 'Root',
        'folders': [{'id': f.id, 'name': f.name} for f in folders],
        'images': [{
            'id': i.id, 
            'name': i.name, 
            'url': f"{Config.R2_PUBLIC_DOMAIN}/{i.filename}" if not i.filename.startswith('http') else i.filename,
            'date': i.created_at.strftime('%Y-%m-%d'),
            'user': i.uploader.username if i.uploader else 'System'
        } for i in images]
    })

@main_bp.route('/api/templates/<int:id>/upload_async', methods=['POST'])
@login_required
def upload_template_async(id):
    """AJAX upload that doesn't refresh the page. Saves to Templates -> Assets folder."""
    temp_path = None
    try:
        initial_status = initial_media_status_for_user()
        template = get_authorized_templates().filter_by(id=id).first_or_404()
        file_obj = request.files.get('file')
        if not file_obj:
            return jsonify({'status': 'error', 'message': 'No file'}), 400
        if not allowed_file(file_obj, file_obj.filename or ''):
            return jsonify({'status': 'error', 'message': 'Unsupported or invalid file format'}), 400
        if get_file_type(file_obj.filename or '') != 'image':
            return jsonify({'status': 'error', 'message': 'Only image files are allowed'}), 400

        # Auto-manage folder structure
        root = MediaFolder.query.filter_by(name='Templates', parent_id=None).first()
        if not root:
            root = MediaFolder(name='Templates', department_id=template.department_id, created_by=current_user.id)
            db.session.add(root); db.session.flush()

        sub = MediaFolder.query.filter_by(name=f"Assets: {template.name}", parent_id=root.id).first()
        if not sub:
            sub = MediaFolder(name=f"Assets: {template.name}", parent_id=root.id, department_id=template.department_id, created_by=current_user.id)
            db.session.add(sub); db.session.flush()

        # Save File
        temp_dir = os.path.join(current_app.config['BASE_DIR'], 'temp_processing')
        os.makedirs(temp_dir, exist_ok=True)
        ext = os.path.splitext(file_obj.filename)[1].lower()
        unique_name = f"tpl_{uuid.uuid4().hex}{ext}"
        temp_path = os.path.join(temp_dir, unique_name)
        file_obj.save(temp_path)

        with open(temp_path, 'rb') as f:
            public_url = upload_file_to_r2(f, unique_name, content_type=file_obj.content_type)
        if not public_url:
            return jsonify({'status': 'error', 'message': 'Failed to upload to cloud storage'}), 500

        new_media = Media(
            filename=unique_name,
            name=secure_filename_arabic(file_obj.filename or 'image'),
            file_type='image',
            folder_id=sub.id,
            uploaded_by=current_user.id,
            status=initial_status
        )
        db.session.add(new_media)
        db.session.commit()
        if initial_status != 'approved':
            socketio.emit('update_moderation_count')

        return jsonify({
            'status': 'success',
            'url': public_url,
            'pending_moderation': initial_status != 'approved'
        })
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Template async upload failed for template_id=%s", id)
        return jsonify({'status': 'error', 'message': 'Upload failed due to server error.'}), 500
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

@main_bp.route('/templates/duplicate/<int:id>', methods=['POST'])
@login_required
def duplicate_template(id):
    original = get_authorized_templates().filter_by(id=id).first_or_404()
    embedded_mode = request.form.get('embedded') == '1'
    new_template = Template(
        name=f"Copy of {original.name}",
        width=original.width,
        height=original.height,
        layout_json=original.layout_json,
        department_id=original.department_id,
        created_by=current_user.id
    )
    db.session.add(new_template)
    db.session.commit()
    audit_action('template.duplicate', details={'source_template_id': original.id, 'new_template_id': new_template.id})
    flash("Template duplicated successfully.", "success")
    if embedded_mode:
        return jsonify({
            'status': 'success',
            'template': {
                'id': new_template.id,
                'name': new_template.name,
                'width': new_template.width,
                'height': new_template.height,
            },
            'edit_url': url_for('main.edit_template', id=new_template.id, embedded=1)
        })
    return redirect(url_for('main.templates_view'))

@main_bp.route('/templates/delete/<int:id>', methods=['POST'])
@login_required
def delete_template(id):
    template = get_authorized_templates().filter_by(id=id).first_or_404()
    template_name = template.name

    proxy_media_items = Media.query.filter(
        (Media.name.like(f"{TEMPLATE_MEDIA_PREFIX}{template.id}:%")) |
        (Media.filename.like(f"%/t/{template.id}%"))
    ).all()
    for proxy_media in proxy_media_items:
        PlaylistItem.query.filter_by(media_id=proxy_media.id).delete()
        db.session.delete(proxy_media)

    db.session.delete(template)
    db.session.commit()
    audit_action('template.delete', details={'template_id': id, 'name': template_name})
    socketio.emit('playlist_update')
    flash(f"Template '{template_name}' deleted.", "success")
    return redirect(url_for('main.templates_view'))

@main_bp.route('/templates/publish/<int:id>', methods=['POST'])
@login_required
def publish_template(id):
    template = get_authorized_templates().filter_by(id=id).first_or_404()
    audit_action('template.publish_hint', details={'template_id': template.id, 'name': template.name})
    flash(
        f"'{template.name}' is available directly in Playlist > Edit > Templates tab.",
        "info"
    )
    return redirect(url_for('main.templates_view'))

@main_bp.route('/t/<int:id>')
def render_template_public(id):
    template = Template.query.get_or_404(id)
    token = request.args.get('token', '')
    token_valid = is_valid_template_access_token(template, token)
    if not user_can_access_template(template) and not token_valid:
        abort(403)
    return render_template('public/template_render.html', template=template)

@main_bp.route('/api/templates/fonts')
@login_required
def get_custom_fonts():
    """Fetches all uploaded custom fonts for the template editor."""
    query = Media.query.filter_by(file_type='font', status='approved')

    if current_user.role == 'super_admin' or (current_user.role == 'dept_admin' and current_user.department_id is None):
        pass
    elif current_user.department_id:
        query = query.join(User).filter(User.department_id == current_user.department_id)
    else:
        query = query.filter(Media.uploaded_by == current_user.id)
        
    fonts = query.order_by(Media.created_at.desc()).all()
    font_list = [{
        'name': f.name,
        'url': f"{Config.R2_PUBLIC_DOMAIN}/{f.filename}" if not f.filename.startswith('http') else f.filename
    } for f in fonts]
    
    return jsonify({'status': 'success', 'fonts': font_list})

@main_bp.route('/api/templates/upload_font', methods=['POST'])
@login_required
def upload_font():
    """Directly uploads a custom font via the editor panel."""
    if current_user.role not in ['super_admin', 'dept_admin']:
        return jsonify({'status': 'error', 'message': 'Unauthorized'}), 403
        
    file_obj = request.files.get('file')
    if not file_obj:
        return jsonify({'status': 'error', 'message': 'No file provided'}), 400
    if not allowed_font_file(file_obj, file_obj.filename or ''):
        return jsonify({'status': 'error', 'message': 'Unsupported or invalid font file'}), 400
    
    temp_dir = os.path.join(current_app.config['BASE_DIR'], 'temp_processing')
    os.makedirs(temp_dir, exist_ok=True)
    
    ext = os.path.splitext(file_obj.filename)[1].lower()
    unique_name = f"font_{uuid.uuid4().hex}{ext}"
    temp_path = os.path.join(temp_dir, unique_name)
    try:
        file_obj.save(temp_path)

        # Push to R2
        with open(temp_path, 'rb') as f:
            public_url = upload_file_to_r2(f, unique_name, content_type=file_obj.content_type)

        if not public_url:
            return jsonify({'status': 'error', 'message': 'Failed to upload to cloud storage'}), 500

        new_font = Media(
            filename=unique_name, 
            name=secure_filename_arabic(file_obj.filename or 'font'),
            file_type='font',
            uploaded_by=current_user.id, 
            status='approved'
        )
        db.session.add(new_font)
        db.session.commit()
        return jsonify({'status': 'success', 'url': public_url})
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Custom font upload failed")
        return jsonify({'status': 'error', 'message': 'Font upload failed due to server error.'}), 500
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

# =======================
# UTILITIES (Admins Only)
# =======================
@main_bp.route('/update_ticker', methods=['POST'])
@login_required
def update_ticker():
    # Ticker is currently GLOBAL. 
    # To make per-dept ticker, Ticker model needs department_id
    if not can_manage_infrastructure():
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    ticker = Ticker.query.get(1)
    if not ticker:
        ticker = Ticker(id=1, message="", is_active=False)
        db.session.add(ticker)
        
    ticker.message = request.form.get('message')
    ticker.is_active = 'is_active' in request.form
    db.session.commit()
    audit_action('ticker.update', details={'is_active': ticker.is_active, 'message': (ticker.message or '')[:200]})
    socketio.emit('ticker_update', {'message': ticker.message, 'active': ticker.is_active})
    flash("Ticker updated.", "success")
    return redirect(url_for('main.dashboard'))

@main_bp.route('/trigger_emergency', methods=['POST'])
@login_required
def trigger_emergency():
    # Emergency is currently GLOBAL broadcast
    if not can_manage_infrastructure():
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    is_active = request.form.get('active') == 'true'
    msg = request.form.get('message', 'EMERGENCY ALERT')
    audit_action('emergency.override', details={'active': is_active, 'message': msg[:200]})
    socketio.emit('emergency_broadcast', {'message': msg, 'active': is_active})
    if is_active:
        flash("Emergency broadcast activated.", "warning")
    else:
        flash("Emergency broadcast cleared.", "success")
    return redirect(url_for('main.dashboard', emergency_active=str(is_active).lower()))

# =======================
# USER & DEPARTMENT MANAGEMENT (Super Admin Only)
# =======================
@main_bp.route('/users')
@login_required
def users_view():
    if current_user.role != 'super_admin':
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))
    users = User.query.order_by(User.account_active.desc(), User.username.asc()).all()
    departments = Department.query.all()
    return render_template('dashboard/users.html', users=users, departments=departments)

@main_bp.route('/users/add', methods=['POST'])
@login_required
def add_user():
    if current_user.role != 'super_admin': return redirect(url_for('main.dashboard'))
    first_name = (request.form.get('first_name') or '').strip()
    last_name = (request.form.get('last_name') or '').strip()
    username = (request.form.get('username') or '').strip()
    email = normalize_email(request.form.get('email'))
    password = request.form.get('password') or ''
    role = request.form.get('role') or 'uploader'
    dept_id = request.form.get('department_id')
    try:
        dept_id_int = int(dept_id) if dept_id else None
    except (TypeError, ValueError):
        flash("Invalid department selected.", "danger")
        return redirect(url_for('main.users_view'))

    if not username:
        flash("Username is required.", "danger")
        return redirect(url_for('main.users_view'))
    if not email or not is_valid_email(email):
        flash("A valid email is required.", "danger")
        return redirect(url_for('main.users_view'))
    if role not in ALLOWED_USER_ROLES:
        flash("Invalid role selected.", "danger")
        return redirect(url_for('main.users_view'))

    password_error = validate_password_strength(password)
    if password_error:
        flash(password_error, "danger")
        return redirect(url_for('main.users_view'))

    if User.query.filter_by(username=username).first():
        flash(f"Username '{username}' already exists.", "danger")
        return redirect(url_for('main.users_view'))
    if User.query.filter_by(email=email).first():
        flash(f"Email '{email}' already exists.", "danger")
        return redirect(url_for('main.users_view'))

    new_user = User(
        first_name=first_name or None,
        last_name=last_name or None,
        username=username,
        email=email,
        password_hash=hash_password_secure(password),
        role=role,
        department_id=dept_id_int
    )
    db.session.add(new_user)
    db.session.commit()
    flash(f"User '{username}' created.", "success")
    return redirect(url_for('main.users_view'))

@main_bp.route('/users/delete/<int:id>', methods=['POST'])
@login_required
def delete_user(id):
    if current_user.role != 'super_admin': return redirect(url_for('main.dashboard'))
    if id == current_user.id:
        flash("Cannot delete yourself.", "danger")
        return redirect(url_for('main.users_view'))
    user = User.query.get_or_404(id)
    db.session.delete(user)
    db.session.commit()
    flash("User deleted.", "success")
    return redirect(url_for('main.users_view'))


@main_bp.route('/users/deactivate/<int:id>', methods=['POST'])
@login_required
def deactivate_user(id):
    if current_user.role != 'super_admin':
        return redirect(url_for('main.dashboard'))
    if id == current_user.id:
        flash("You cannot deactivate your own account.", "danger")
        return redirect(url_for('main.users_view'))

    user = User.query.get_or_404(id)
    if not bool(user.account_active):
        flash(f"User '{user.username}' is already deactivated.", "info")
        return redirect(url_for('main.users_view'))

    user.account_active = False
    user.session_version = int(user.session_version or 1) + 1
    db.session.commit()
    socketio.emit(
        'force_logout',
        {'message': 'Your account has been deactivated by an administrator.'},
        room=f"user_{user.id}",
    )
    audit_action('users.deactivate', details={'user_id': user.id, 'username': user.username})
    flash(f"User '{user.username}' deactivated and signed out.", "warning")
    return redirect(url_for('main.users_view'))


@main_bp.route('/users/activate/<int:id>', methods=['POST'])
@login_required
def activate_user(id):
    if current_user.role != 'super_admin':
        return redirect(url_for('main.dashboard'))

    user = User.query.get_or_404(id)
    if bool(user.account_active):
        flash(f"User '{user.username}' is already active.", "info")
        return redirect(url_for('main.users_view'))

    user.account_active = True
    user.session_version = int(user.session_version or 1) + 1
    db.session.commit()
    audit_action('users.activate', details={'user_id': user.id, 'username': user.username})
    flash(f"User '{user.username}' activated.", "success")
    return redirect(url_for('main.users_view'))

@main_bp.route('/users/update/<int:id>', methods=['POST'])
@login_required
def update_user(id):
    if current_user.role != 'super_admin': return redirect(url_for('main.dashboard'))
    user = User.query.get_or_404(id)
    first_name = (request.form.get('first_name') or '').strip()
    last_name = (request.form.get('last_name') or '').strip()
    username = (request.form.get('username') or '').strip()
    email = normalize_email(request.form.get('email'))
    role = request.form.get('role') or 'uploader'
    if not username:
        flash("Username is required.", "danger")
        return redirect(url_for('main.users_view'))
    if not email or not is_valid_email(email):
        flash("A valid email is required.", "danger")
        return redirect(url_for('main.users_view'))
    if role not in ALLOWED_USER_ROLES:
        flash("Invalid role selected.", "danger")
        return redirect(url_for('main.users_view'))
    existing_user = User.query.filter_by(username=username).first()
    if existing_user and existing_user.id != user.id:
        flash(f"Username '{username}' already exists.", "danger")
        return redirect(url_for('main.users_view'))
    existing_email_user = User.query.filter_by(email=email).first()
    if existing_email_user and existing_email_user.id != user.id:
        flash(f"Email '{email}' already exists.", "danger")
        return redirect(url_for('main.users_view'))

    user.first_name = first_name or None
    user.last_name = last_name or None
    user.username = username
    user.email = email
    user.role = role
    dept_id = request.form.get('department_id')
    try:
        user.department_id = int(dept_id) if dept_id else None
    except (TypeError, ValueError):
        flash("Invalid department selected.", "danger")
        return redirect(url_for('main.users_view'))
    new_pass = request.form.get('password') or ''
    if new_pass.strip():
        password_error = validate_password_strength(new_pass)
        if password_error:
            flash(password_error, "danger")
            return redirect(url_for('main.users_view'))
        user.password_hash = hash_password_secure(new_pass)
    db.session.commit()
    flash(f"User '{user.username}' updated.", "success")
    return redirect(url_for('main.users_view'))


@main_bp.route('/profile', methods=['GET'])
@login_required
def profile_view():
    otp_enabled = _otp_enabled()
    otp_pending = bool(session.pop('profile_password_otp_pending', None)) if otp_enabled else False
    backup_codes_otp_pending = bool(session.pop('profile_backup_codes_otp_pending', None)) if otp_enabled else False
    two_factor_disable_otp_pending = bool(session.pop('profile_2fa_disable_otp_pending', None)) if otp_enabled else False
    if not otp_enabled:
        _clear_profile_otp_state()
    backup_summary = get_backup_code_summary(current_user.id)
    fresh_backup_codes = session.pop('fresh_backup_codes', None)
    notification_settings = get_notification_settings_for_user(current_user.id)
    active_tab = (request.args.get('tab') or 'account').strip().lower()
    if active_tab not in {'account', 'security', 'notifications'}:
        active_tab = 'account'
    return render_template(
        'dashboard/profile.html',
        otp_pending=otp_pending,
        backup_codes_otp_pending=backup_codes_otp_pending,
        two_factor_disable_otp_pending=two_factor_disable_otp_pending,
        backup_summary=backup_summary,
        fresh_backup_codes=fresh_backup_codes,
        notification_settings=notification_settings,
        active_tab=active_tab,
        otp_enabled=otp_enabled,
    )


@main_bp.route('/profile/password/request', methods=['POST'])
@login_required
def profile_request_password_change():
    old_password = request.form.get('old_password') or ''
    new_password = request.form.get('new_password') or ''
    confirm_new_password = request.form.get('confirm_new_password') or ''

    if not check_password_hash(current_user.password_hash or '', old_password):
        flash("Old password is incorrect.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))
    if new_password != confirm_new_password:
        flash("New password and confirmation do not match.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))
    if old_password == new_password:
        flash("New password must be different from the old password.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))

    password_error = validate_password_strength(new_password)
    if password_error:
        flash(password_error, "danger")
        return redirect(url_for('main.profile_view', tab='security'))

    new_password_hash = hash_password_secure(new_password)
    if not _otp_enabled():
        current_user.password_hash = new_password_hash
        db.session.commit()
        _clear_profile_otp_state()
        flash("Password updated successfully.", "success")
        audit_action('auth.password_changed', details={'user_id': current_user.id, 'otp_enabled': False})
        return redirect(url_for('main.profile_view', tab='security'))

    if not current_user.email:
        flash("Your account has no email configured. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))
    if not is_valid_email(current_user.email):
        flash("Your account email is invalid. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))

    ip = (request.remote_addr or '').strip() or 'unknown'
    allowed, message = check_otp_resend_rate_limit(ip, current_user.id, 'password_change_resend')
    if not allowed:
        record_otp_attempt(ip, current_user.id, 'password_change_resend', success=False)
        flash(message, "warning")
        audit_action('auth.password_change_otp_resend_rate_limited', details={'user_id': current_user.id}, status_code=429)
        return redirect(url_for('main.profile_view', tab='security'))

    otp_code, _ = issue_otp_challenge(
        current_user.id,
        'password_change',
        payload_json={'new_password_hash': new_password_hash}
    )
    sent = send_templated_email(
        current_user.email,
        'otp_password_change',
        {
            'username': current_user.username,
            'otp_code': otp_code,
            'ttl_minutes': current_app.config.get("OTP_CODE_TTL_MINUTES", 10),
        },
        fallback_subject='SignageOS Password Change OTP',
        fallback_text=f'Your SignageOS password change code is: {otp_code}\n\nThis code expires in {current_app.config.get("OTP_CODE_TTL_MINUTES", 10)} minutes.'
    )
    if not sent:
        record_otp_attempt(ip, current_user.id, 'password_change_resend', success=False)
        if current_app.config.get('ENV') != 'production':
            flash(f"DEV OTP: {otp_code}", "warning")
        else:
            flash("Unable to send OTP email. Please try again.", "danger")
            audit_action('auth.password_change_otp_send_failed', details={'user_id': current_user.id}, status_code=503)
            return redirect(url_for('main.profile_view', tab='security'))
    record_otp_attempt(ip, current_user.id, 'password_change_resend', success=True)

    session['profile_password_otp_pending'] = True
    flash("OTP code sent to your email. Enter it below to confirm password change.", "info")
    audit_action('auth.password_change_requested', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/password/confirm', methods=['POST'])
@login_required
def profile_confirm_password_change():
    if not _otp_enabled():
        _clear_profile_otp_state()
        return redirect(url_for('main.profile_view', tab='security'))

    ip = (request.remote_addr or '').strip() or 'unknown'
    allowed, message = check_otp_verify_rate_limit(ip, current_user.id, 'password_change_verify')
    if not allowed:
        record_otp_attempt(ip, current_user.id, 'password_change_verify', success=False)
        flash(message, "danger")
        audit_action('auth.password_change_otp_rate_limited', details={'user_id': current_user.id}, status_code=429)
        return redirect(url_for('main.profile_view', tab='security'))

    otp_code = (request.form.get('otp_code') or '').strip()
    ok, message, challenge = verify_otp_challenge(current_user.id, 'password_change', otp_code)
    if not ok:
        record_otp_attempt(ip, current_user.id, 'password_change_verify', success=False)
        session['profile_password_otp_pending'] = True
        flash(message, "danger")
        audit_action('auth.password_change_otp_failed', details={'user_id': current_user.id}, status_code=401)
        return redirect(url_for('main.profile_view', tab='security'))

    payload = challenge.payload_json or {}
    new_password_hash = (payload.get('new_password_hash') or '').strip()
    if not new_password_hash:
        flash("Password change payload missing. Please request a new OTP.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))

    current_user.password_hash = new_password_hash
    db.session.commit()
    record_otp_attempt(ip, current_user.id, 'password_change_verify', success=True)
    session.pop('profile_password_otp_pending', None)
    flash("Password updated successfully.", "success")
    audit_action('auth.password_changed', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/2fa/enable', methods=['POST'])
@login_required
def profile_enable_two_factor():
    if not _otp_enabled():
        return redirect(url_for('main.profile_view', tab='security'))

    if bool(current_user.two_factor_enabled):
        flash("Two-factor authentication is already enabled.", "info")
        return redirect(url_for('main.profile_view', tab='security'))

    current_user.two_factor_enabled = True
    db.session.commit()
    session.pop('profile_2fa_disable_otp_pending', None)
    flash("Two-factor authentication enabled.", "success")
    audit_action('auth.2fa_enabled', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/2fa/disable/request', methods=['POST'])
@login_required
def profile_request_disable_two_factor():
    if not bool(current_user.two_factor_enabled):
        flash("Two-factor authentication is already disabled.", "info")
        return redirect(url_for('main.profile_view', tab='security'))
    if not _otp_enabled():
        _clear_profile_otp_state()
        return redirect(url_for('main.profile_view', tab='security'))
    if not current_user.email:
        flash("Your account has no email configured. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))
    if not is_valid_email(current_user.email):
        flash("Your account email is invalid. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))

    ip = (request.remote_addr or '').strip() or 'unknown'
    allowed, message = check_otp_resend_rate_limit(ip, current_user.id, 'two_factor_disable_resend')
    if not allowed:
        record_otp_attempt(ip, current_user.id, 'two_factor_disable_resend', success=False)
        flash(message, "warning")
        audit_action('auth.2fa_disable_otp_resend_rate_limited', details={'user_id': current_user.id}, status_code=429)
        return redirect(url_for('main.profile_view', tab='security'))

    otp_code, _ = issue_otp_challenge(current_user.id, 'two_factor_disable')
    sent = send_templated_email(
        current_user.email,
        'otp_password_change',
        {
            'username': current_user.username,
            'otp_code': otp_code,
            'ttl_minutes': current_app.config.get("OTP_CODE_TTL_MINUTES", 10),
        },
        fallback_subject='SignageOS Two-Factor Disable OTP',
        fallback_text=f'Your SignageOS code to disable two-factor authentication is: {otp_code}\n\nThis code expires in {current_app.config.get("OTP_CODE_TTL_MINUTES", 10)} minutes.'
    )
    if not sent:
        record_otp_attempt(ip, current_user.id, 'two_factor_disable_resend', success=False)
        if current_app.config.get('ENV') != 'production':
            flash(f"DEV OTP: {otp_code}", "warning")
        else:
            flash("Unable to send OTP email. Please try again.", "danger")
            audit_action('auth.2fa_disable_otp_send_failed', details={'user_id': current_user.id}, status_code=503)
            return redirect(url_for('main.profile_view', tab='security'))

    record_otp_attempt(ip, current_user.id, 'two_factor_disable_resend', success=True)
    session['profile_2fa_disable_otp_pending'] = True
    flash("OTP code sent to your email. Enter it to confirm turning off 2FA.", "info")
    audit_action('auth.2fa_disable_requested', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/2fa/disable/confirm', methods=['POST'])
@login_required
def profile_confirm_disable_two_factor():
    if not _otp_enabled():
        _clear_profile_otp_state()
        return redirect(url_for('main.profile_view', tab='security'))

    ip = (request.remote_addr or '').strip() or 'unknown'
    allowed, message = check_otp_verify_rate_limit(ip, current_user.id, 'two_factor_disable_verify')
    if not allowed:
        record_otp_attempt(ip, current_user.id, 'two_factor_disable_verify', success=False)
        flash(message, "danger")
        audit_action('auth.2fa_disable_otp_rate_limited', details={'user_id': current_user.id}, status_code=429)
        return redirect(url_for('main.profile_view', tab='security'))

    otp_code = (request.form.get('otp_code') or '').strip()
    ok, message, _challenge = verify_otp_challenge(current_user.id, 'two_factor_disable', otp_code)
    if not ok:
        record_otp_attempt(ip, current_user.id, 'two_factor_disable_verify', success=False)
        session['profile_2fa_disable_otp_pending'] = True
        flash(message, "danger")
        audit_action('auth.2fa_disable_otp_failed', details={'user_id': current_user.id}, status_code=401)
        return redirect(url_for('main.profile_view', tab='security'))

    current_user.two_factor_enabled = False
    db.session.commit()
    record_otp_attempt(ip, current_user.id, 'two_factor_disable_verify', success=True)
    session.pop('profile_2fa_disable_otp_pending', None)
    flash("Two-factor authentication disabled.", "success")
    audit_action('auth.2fa_disabled', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/backup-codes/generate', methods=['POST'])
@login_required
def profile_generate_backup_codes():
    if not _otp_enabled():
        _clear_profile_otp_state()
        return redirect(url_for('main.profile_view', tab='security'))

    if not current_user.email:
        flash("Your account has no email configured. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))
    if not is_valid_email(current_user.email):
        flash("Your account email is invalid. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))

    ip = (request.remote_addr or '').strip() or 'unknown'
    allowed, message = check_otp_resend_rate_limit(ip, current_user.id, 'backup_codes_resend')
    if not allowed:
        record_otp_attempt(ip, current_user.id, 'backup_codes_resend', success=False)
        flash(message, "warning")
        audit_action('auth.backup_codes_otp_resend_rate_limited', details={'user_id': current_user.id}, status_code=429)
        return redirect(url_for('main.profile_view', tab='security'))

    otp_code, _ = issue_otp_challenge(
        current_user.id,
        'backup_codes',
        payload_json={'regenerate': False}
    )
    sent = send_templated_email(
        current_user.email,
        'otp_password_change',
        {
            'username': current_user.username,
            'otp_code': otp_code,
            'ttl_minutes': current_app.config.get("OTP_CODE_TTL_MINUTES", 10),
        },
        fallback_subject='SignageOS Backup Codes OTP',
        fallback_text=f'Your SignageOS backup codes verification code is: {otp_code}\n\nThis code expires in {current_app.config.get("OTP_CODE_TTL_MINUTES", 10)} minutes.'
    )
    if not sent:
        record_otp_attempt(ip, current_user.id, 'backup_codes_resend', success=False)
        if current_app.config.get('ENV') != 'production':
            flash(f"DEV OTP: {otp_code}", "warning")
        else:
            flash("Unable to send OTP email. Please try again.", "danger")
            audit_action('auth.backup_codes_otp_send_failed', details={'user_id': current_user.id}, status_code=503)
            return redirect(url_for('main.profile_view', tab='security'))
    record_otp_attempt(ip, current_user.id, 'backup_codes_resend', success=True)
    session['profile_backup_codes_otp_pending'] = True
    flash("OTP code sent to your email. Enter it below to generate backup codes.", "info")
    audit_action('auth.backup_codes_generate_requested', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/backup-codes/regenerate', methods=['POST'])
@login_required
def profile_regenerate_backup_codes():
    if not _otp_enabled():
        _clear_profile_otp_state()
        return redirect(url_for('main.profile_view', tab='security'))

    if not current_user.email:
        flash("Your account has no email configured. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))
    if not is_valid_email(current_user.email):
        flash("Your account email is invalid. Contact administrator.", "danger")
        return redirect(url_for('main.profile_view', tab='security'))

    ip = (request.remote_addr or '').strip() or 'unknown'
    allowed, message = check_otp_resend_rate_limit(ip, current_user.id, 'backup_codes_resend')
    if not allowed:
        record_otp_attempt(ip, current_user.id, 'backup_codes_resend', success=False)
        flash(message, "warning")
        audit_action('auth.backup_codes_otp_resend_rate_limited', details={'user_id': current_user.id}, status_code=429)
        return redirect(url_for('main.profile_view', tab='security'))

    otp_code, _ = issue_otp_challenge(
        current_user.id,
        'backup_codes',
        payload_json={'regenerate': True}
    )
    sent = send_templated_email(
        current_user.email,
        'otp_password_change',
        {
            'username': current_user.username,
            'otp_code': otp_code,
            'ttl_minutes': current_app.config.get("OTP_CODE_TTL_MINUTES", 10),
        },
        fallback_subject='SignageOS Backup Codes OTP',
        fallback_text=f'Your SignageOS backup codes verification code is: {otp_code}\n\nThis code expires in {current_app.config.get("OTP_CODE_TTL_MINUTES", 10)} minutes.'
    )
    if not sent:
        record_otp_attempt(ip, current_user.id, 'backup_codes_resend', success=False)
        if current_app.config.get('ENV') != 'production':
            flash(f"DEV OTP: {otp_code}", "warning")
        else:
            flash("Unable to send OTP email. Please try again.", "danger")
            audit_action('auth.backup_codes_otp_send_failed', details={'user_id': current_user.id}, status_code=503)
            return redirect(url_for('main.profile_view', tab='security'))
    record_otp_attempt(ip, current_user.id, 'backup_codes_resend', success=True)
    session['profile_backup_codes_otp_pending'] = True
    flash("OTP code sent to your email. Enter it below to regenerate backup codes.", "info")
    audit_action('auth.backup_codes_regenerate_requested', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/backup-codes/confirm', methods=['POST'])
@login_required
def profile_confirm_backup_codes():
    if not _otp_enabled():
        _clear_profile_otp_state()
        return redirect(url_for('main.profile_view', tab='security'))

    ip = (request.remote_addr or '').strip() or 'unknown'
    allowed, message = check_otp_verify_rate_limit(ip, current_user.id, 'backup_codes_verify')
    if not allowed:
        record_otp_attempt(ip, current_user.id, 'backup_codes_verify', success=False)
        flash(message, "danger")
        audit_action('auth.backup_codes_otp_rate_limited', details={'user_id': current_user.id}, status_code=429)
        return redirect(url_for('main.profile_view', tab='security'))

    otp_code = (request.form.get('otp_code') or '').strip()
    ok, message, challenge = verify_otp_challenge(current_user.id, 'backup_codes', otp_code)
    if not ok:
        record_otp_attempt(ip, current_user.id, 'backup_codes_verify', success=False)
        session['profile_backup_codes_otp_pending'] = True
        flash(message, "danger")
        audit_action('auth.backup_codes_otp_failed', details={'user_id': current_user.id}, status_code=401)
        return redirect(url_for('main.profile_view', tab='security'))

    payload = challenge.payload_json or {}
    regenerate = bool(payload.get('regenerate'))
    codes, _batch_id = generate_backup_codes_for_user(current_user.id, regenerate=regenerate, count=10)
    session['fresh_backup_codes'] = codes
    session.pop('profile_backup_codes_otp_pending', None)
    record_otp_attempt(ip, current_user.id, 'backup_codes_verify', success=True)
    if regenerate:
        flash("Backup codes regenerated. Old unused codes were invalidated.", "success")
        audit_action('auth.backup_codes_regenerated', details={'user_id': current_user.id})
    else:
        flash("Backup codes generated. Store them securely; they are shown only once.", "success")
        audit_action('auth.backup_codes_generated', details={'user_id': current_user.id})
    return redirect(url_for('main.profile_view', tab='security'))


@main_bp.route('/profile/notifications', methods=['POST'])
@login_required
def profile_update_notifications():
    updates = {}
    for item in NOTIFICATION_CATEGORIES:
        key = item['key']
        updates[key] = request.form.get(f'notify_{key}', '')
    update_notification_settings(current_user.id, updates)
    flash("Notification preferences updated.", "success")
    return redirect(url_for('main.profile_view', tab='notifications'))


@main_bp.route('/notifications')
@login_required
def notifications_view():
    page = request.args.get('page', 1, type=int)
    mode = (request.args.get('mode') or 'all').strip().lower()
    query = Notification.query.filter_by(recipient_id=current_user.id)
    if mode == 'unread':
        query = query.filter(Notification.read_at.is_(None))
    else:
        mode = 'all'
    notifications = query.order_by(Notification.created_at.desc()).paginate(page=page, per_page=20, error_out=False)
    return render_template(
        'dashboard/notifications.html',
        notifications=notifications,
        mode=mode,
    )


@main_bp.route('/api/notifications/recent')
@login_required
def api_notifications_recent():
    rows = Notification.query.filter_by(recipient_id=current_user.id).order_by(Notification.created_at.desc()).limit(10).all()
    unread_count = Notification.query.filter_by(recipient_id=current_user.id, read_at=None).count()
    payload = []
    for row in rows:
        payload.append({
            'id': row.id,
            'title': row.title,
            'message': row.message,
            'action_url': row.action_url,
            'created_at': row.created_at.strftime('%Y-%m-%d %H:%M') if row.created_at else '',
            'is_read': bool(row.read_at),
            'category': row.category,
        })
    return jsonify({'items': payload, 'unread_count': unread_count})


@main_bp.route('/api/notifications/read/<int:notification_id>', methods=['POST'])
@login_required
def api_notification_mark_read(notification_id):
    notification = Notification.query.filter_by(id=notification_id, recipient_id=current_user.id).first_or_404()
    if notification.read_at is None:
        notification.read_at = datetime.utcnow()
        db.session.commit()
    unread_count = Notification.query.filter_by(recipient_id=current_user.id, read_at=None).count()
    return jsonify({'status': 'ok', 'unread_count': unread_count})


@main_bp.route('/api/notifications/read-all', methods=['POST'])
@login_required
def api_notifications_mark_all_read():
    Notification.query.filter_by(recipient_id=current_user.id, read_at=None).update(
        {'read_at': datetime.utcnow()},
        synchronize_session=False
    )
    db.session.commit()
    return jsonify({'status': 'ok', 'unread_count': 0})

@main_bp.route('/departments/add', methods=['POST'])
@login_required
def add_department():
    if current_user.role != 'super_admin': return redirect(url_for('main.dashboard'))
    name = (request.form.get('name') or '').strip()
    if not name:
        flash("Department name is required.", "warning")
        return redirect(url_for('main.users_view'))

    existing = Department.query.filter_by(name=name).first()
    if existing:
        flash(f"Department '{name}' already exists.", "warning")
    else:
        db.session.add(Department(name=name))
        db.session.commit()
        flash(f"Department '{name}' created.", "success")
    return redirect(url_for('main.users_view'))

@main_bp.route('/departments/delete/<int:id>', methods=['POST'])
@login_required
def delete_department(id):
    if current_user.role != 'super_admin': return redirect(url_for('main.dashboard'))
    dept = Department.query.get_or_404(id)
    if dept.users:
        flash("Cannot delete: Users assigned.", "warning")
    else:
        dept_name = dept.name
        db.session.delete(dept)
        db.session.commit()
        flash(f"Department '{dept_name}' deleted.", "success")
    return redirect(url_for('main.users_view'))


@main_bp.route('/activity-logs')
@login_required
def activity_logs_view():
    if not can_view_activity_logs():
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip()
    module_filter = request.args.get('module', '').strip().lower()
    action_filter = request.args.get('action', '').strip()
    method_filter = request.args.get('method', '').strip().upper()
    status_filter_raw = request.args.get('status', '').strip()

    query = ActivityLog.query
    if current_user.role == 'dept_admin' and current_user.department_id:
        query = query.filter(ActivityLog.department_id == current_user.department_id)
    scope_query = query

    if search_query:
        query = query.filter(
            db.or_(
                ActivityLog.username.ilike(f"%{search_query}%"),
                ActivityLog.path.ilike(f"%{search_query}%"),
                ActivityLog.endpoint.ilike(f"%{search_query}%"),
                ActivityLog.action.ilike(f"%{search_query}%")
            )
        )

    if module_filter:
        query = query.filter(ActivityLog.action.ilike(f"{module_filter}.%"))

    if action_filter:
        query = query.filter(ActivityLog.action == action_filter)

    if method_filter in {'GET', 'POST', 'PUT', 'PATCH', 'DELETE'}:
        query = query.filter(ActivityLog.method == method_filter)

    if status_filter_raw:
        try:
            query = query.filter(ActivityLog.status_code == int(status_filter_raw))
        except ValueError:
            pass

    logs_pagination = query.order_by(ActivityLog.created_at.desc()).paginate(
        page=page,
        per_page=30,
        error_out=False
    )

    action_values = query.with_entities(ActivityLog.action).distinct().order_by(ActivityLog.action.asc()).all()
    action_options = [row[0] for row in action_values if row[0]]

    module_values = scope_query.with_entities(ActivityLog.action).all()
    module_options = sorted({
        (row[0].split('.', 1)[0] if row and row[0] and '.' in row[0] else 'other')
        for row in module_values
    })

    def _pretty_action(action):
        return (action or '').replace('.', ' ').replace('_', ' ').title()

    folder_cache = {}
    playlist_cache = {}
    template_cache = {}
    survey_cache = {}
    screen_cache = {}
    group_cache = {}

    def _name_from_cache(cache, model, entity_id, fallback='Unknown'):
        if not entity_id:
            return fallback
        if entity_id in cache:
            return cache[entity_id]
        row = model.query.get(entity_id)
        if row is None:
            cache[entity_id] = fallback
            return fallback
        value = getattr(row, 'name', None) or getattr(row, 'title', None) or fallback
        cache[entity_id] = value
        return value

    def _folder_label(folder_id):
        if folder_id in (None, '', 0):
            return 'Root'
        return _name_from_cache(folder_cache, MediaFolder, folder_id, fallback='Unknown Folder')

    def _event_message(log):
        details = log.details_json or {}
        actor = log.username or 'User'
        action = log.action or ''

        if action == 'media.upload':
            files = details.get('file_names') or []
            folder_name = _folder_label(details.get('folder_id'))
            if files:
                if len(files) == 1:
                    return f'{actor} uploaded "{files[0]}" to "{folder_name}".'
                return f'{actor} uploaded {len(files)} files to "{folder_name}".'
            return f'{actor} uploaded media to "{folder_name}".'
        if action == 'media.rename':
            return f'{actor} renamed media "{details.get("old_name", "item")}" to "{details.get("new_name", "item")}".'
        if action == 'media.move_bulk':
            return f'{actor} moved {details.get("count", 0)} media item(s) to "{_folder_label(details.get("target_folder_id"))}".'
        if action == 'media.delete':
            return f'{actor} deleted media "{details.get("name", "item")}".'
        if action == 'media.delete_bulk':
            return f'{actor} deleted {details.get("count", 0)} media item(s).'
        if action == 'media.folder.create':
            return f'{actor} created folder "{details.get("name", "folder")}".'
        if action == 'media.folder.rename':
            return f'{actor} renamed folder "{details.get("old_name", "folder")}" to "{details.get("new_name", "folder")}".'
        if action == 'media.folder.delete':
            return f'{actor} deleted folder "{details.get("name", "folder")}".'

        if action == 'playlist.create':
            return f'{actor} created playlist "{details.get("name", "playlist")}".'
        if action == 'playlist.rename':
            return f'{actor} renamed playlist "{details.get("old_name", "playlist")}" to "{details.get("new_name", "playlist")}".'
        if action == 'playlist.save_sequence':
            name = _name_from_cache(playlist_cache, Playlist, details.get('playlist_id'), fallback='Playlist')
            return f'{actor} saved sequence for "{name}" ({details.get("items_count", 0)} items).'
        if action == 'playlist.reorder':
            name = _name_from_cache(playlist_cache, Playlist, details.get('playlist_id'), fallback='Playlist')
            return f'{actor} reordered items in "{name}".'
        if action == 'playlist.delete_item':
            name = _name_from_cache(playlist_cache, Playlist, details.get('playlist_id'), fallback='Playlist')
            return f'{actor} removed an item from "{name}".'
        if action == 'playlist.delete':
            return f'{actor} deleted playlist "{details.get("name", "playlist")}".'

        if action == 'template.create':
            return f'{actor} created template "{details.get("name", "template")}".'
        if action == 'template.save':
            return f'{actor} saved template "{details.get("name", "template")}".'
        if action == 'template.duplicate':
            new_name = _name_from_cache(template_cache, Template, details.get('new_template_id'), fallback='template copy')
            return f'{actor} duplicated a template as "{new_name}".'
        if action == 'template.delete':
            return f'{actor} deleted template "{details.get("name", "template")}".'

        if action == 'survey.create':
            return f'{actor} created survey "{details.get("title", "survey")}".'
        if action == 'survey.update':
            return f'{actor} updated survey "{details.get("title", "survey")}".'
        if action == 'survey.toggle_status':
            title = _name_from_cache(survey_cache, Survey, details.get('survey_id'), fallback='Survey')
            state = 'active' if details.get('active') else 'closed'
            return f'{actor} set survey "{title}" to {state}.'
        if action == 'survey.delete':
            return f'{actor} deleted survey "{details.get("title", "survey")}".'

        if action == 'screen.create':
            return f'{actor} created screen "{details.get("name", "screen")}".'
        if action == 'screen.update':
            return f'{actor} updated screen "{details.get("name", "screen")}".'
        if action == 'screen.update_submitted':
            return f'{actor} submitted screen updates for approval.'
        if action == 'screen.delete':
            return f'{actor} deleted screen "{details.get("name", "screen")}".'
        if action == 'screen.assign_group':
            screen_name = _name_from_cache(screen_cache, Screen, details.get('screen_id'), fallback='Screen')
            group_name = _name_from_cache(group_cache, ScreenGroup, details.get('group_id'), fallback='No Group') if details.get('group_id') else 'No Group'
            return f'{actor} assigned screen "{screen_name}" to group "{group_name}".'

        if action == 'group.create':
            return f'{actor} created screen group "{details.get("name", "group")}".'
        if action == 'group.update':
            return f'{actor} updated screen group "{details.get("name", "group")}".'
        if action == 'group.update_submitted':
            return f'{actor} submitted group updates for approval.'
        if action == 'group.delete':
            return f'{actor} deleted screen group "{details.get("name", "group")}".'

        if action == 'assign.playlist':
            target_type = details.get('target_type', 'target')
            playlist_name = _name_from_cache(playlist_cache, Playlist, details.get('playlist_id'), fallback='None') if details.get('playlist_id') else 'None'
            if target_type == 'screen':
                target_name = _name_from_cache(screen_cache, Screen, details.get('target_id'), fallback='Screen')
            else:
                target_name = _name_from_cache(group_cache, ScreenGroup, details.get('target_id'), fallback='Group')
            return f'{actor} assigned playlist "{playlist_name}" to {target_type} "{target_name}".'

        if action.startswith('moderation.'):
            return f'{actor} performed moderation action "{action.replace("moderation.", "")}".'
        if action == 'ticker.update':
            state = 'enabled' if details.get('is_active') else 'disabled'
            return f'{actor} updated live ticker and {state} it.'
        if action == 'emergency.override':
            state = 'activated' if details.get('active') else 'cleared'
            return f'{actor} {state} emergency override.'
        if action.startswith('auth.'):
            return f'{actor} performed authentication event "{action.replace("auth.", "")}".'

        return f'{actor} performed "{_pretty_action(action)}".'

    for log in logs_pagination.items:
        action_name = log.action or ''
        log.module = action_name.split('.', 1)[0] if '.' in action_name else 'other'
        log.action_label = _pretty_action(action_name)
        if log.details_json:
            try:
                log.details_preview = json.dumps(log.details_json, ensure_ascii=False)[:220]
            except Exception:
                log.details_preview = str(log.details_json)[:220]
        else:
            log.details_preview = ''
        log.event_message = _event_message(log)

    return render_template(
        'dashboard/activity_logs.html',
        logs=logs_pagination.items,
        logs_pagination=logs_pagination,
        search_query=search_query,
        module_filter=module_filter,
        action_filter=action_filter,
        method_filter=method_filter,
        status_filter=status_filter_raw,
        action_options=action_options,
        module_options=module_options
    )


@main_bp.route('/admin/email-templates', methods=['GET'])
@login_required
def email_templates_view():
    if current_user.role != 'super_admin':
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    template_keys = get_email_template_keys()
    selected_key = (request.args.get('key') or '').strip()
    if not selected_key or selected_key not in template_keys:
        selected_key = template_keys[0] if template_keys else 'otp_login'

    selected_template = get_email_template_entry(selected_key)
    branding = get_email_branding()
    preview_context = {
        'username': current_user.username,
        'otp_code': '482913',
        'ttl_minutes': current_app.config.get('OTP_CODE_TTL_MINUTES', 10),
        'support_email': branding.get('support_email') or (current_app.config.get('SMTP_FROM_EMAIL') or ''),
    }
    preview_subject, preview_text, preview_html = render_email_template(selected_key, preview_context)
    return render_template(
        'dashboard/email_templates.html',
        template_keys=template_keys,
        selected_key=selected_key,
        selected_template=selected_template,
        branding=branding,
        preview_subject=preview_subject,
        preview_text=preview_text,
        preview_html=preview_html,
    )


@main_bp.route('/admin/email-templates/<string:template_key>', methods=['POST'])
@login_required
def email_templates_update(template_key):
    if current_user.role != 'super_admin':
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    subject_template = request.form.get('subject_template', '')
    text_template = request.form.get('text_template', '')
    html_template = request.form.get('html_template', '')
    is_active = (request.form.get('is_active') or '0').strip() == '1'
    update_email_template(
        template_key,
        subject_template=subject_template,
        text_template=text_template,
        html_template=html_template,
        is_active=is_active,
        updated_by=current_user.id,
    )
    update_email_branding({
        'app_name': request.form.get('brand_app_name', ''),
        'logo_url': request.form.get('brand_logo_url', ''),
        'primary_color': request.form.get('brand_primary_color', ''),
        'footer_text': request.form.get('brand_footer_text', ''),
        'support_email': request.form.get('brand_support_email', ''),
    }, updated_by=current_user.id)
    audit_action('settings.email_template_updated', details={'key': template_key, 'user_id': current_user.id})
    flash("Email template and branding saved.", "success")
    return redirect(url_for('main.email_templates_view', key=template_key))


@main_bp.route('/admin/email-templates/<string:template_key>/reset', methods=['POST'])
@login_required
def email_templates_reset(template_key):
    if current_user.role != 'super_admin':
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    reset_email_template(template_key)
    audit_action('settings.email_template_reset', details={'key': template_key, 'user_id': current_user.id})
    flash("Template reset to default.", "success")
    return redirect(url_for('main.email_templates_view', key=template_key))

# =======================
# SURVEYS
# =======================
@main_bp.route('/surveys')
@login_required
def surveys_view():
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip()
    query = get_authorized_surveys()
    if search_query:
        query = query.filter(
            db.or_(
                Survey.title.ilike(f"%{search_query}%"),
                Survey.description.ilike(f"%{search_query}%")
            )
        )
    surveys_pagination = query.order_by(Survey.created_at.desc()).paginate(
        page=page,
        per_page=DEFAULT_PAGE_SIZE,
        error_out=False
    )
    surveys = surveys_pagination.items
    survey_moderation = get_entity_moderation_map('survey')
    return render_template(
        'dashboard/surveys.html',
        surveys=surveys,
        surveys_total=surveys_pagination.total,
        surveys_pagination=surveys_pagination,
        search_query=search_query,
        survey_moderation=survey_moderation
    )

@main_bp.route('/surveys/builder')
@login_required
def survey_builder():
    return render_template('dashboard/survey_builder.html')

@main_bp.route('/surveys/create', methods=['POST'])
@login_required
def create_survey():
    data = request.get_json()
    if not data or not data.get('title'): return jsonify({'error': 'Title required'}), 400
    title = data.get('title')
    description = data.get('description')
    collect_email = data.get('collect_email', False)
    questions = data.get('questions', [])
    if not questions: return jsonify({'error': 'Add questions.'}), 400
    if collect_email:
        questions.insert(0, {"id": "sys_email", "text": "Email", "type": "email", "required": True})
        questions.insert(0, {"id": "sys_name", "text": "Name", "type": "text", "required": True})

    # SAVE CREATOR
    new_survey = Survey(
        title=data.get('title'), 
        description=data.get('description'), 
        questions=data.get('questions', []), 
        active=True,
        created_by=current_user.id
    )
    
    db.session.add(new_survey)
    db.session.commit()
    audit_action('survey.create', details={'survey_id': new_survey.id, 'title': new_survey.title})
    create_moderation_item('survey', new_survey.id)
    db.session.commit()
    if current_user.role in ['super_admin', 'dept_admin']:
        flash(f"Survey '{new_survey.title}' created.", "success")
    else:
        socketio.emit('update_moderation_count')
        flash(f"Survey '{new_survey.title}' submitted for moderation approval.", "info")
    return jsonify({'status': 'success', 'redirect': url_for('main.survey_results', id=new_survey.id)})

@main_bp.route('/surveys/results/<int:id>')
@login_required
def survey_results(id):
    survey = get_authorized_surveys().filter_by(id=id).first_or_404()
    stats = {}
    total_responses = len(survey.responses)
    for q in survey.questions:
        if q['type'] in ['choice', 'checkbox', 'rating']:
            stats[q['id']] = {'title': q['text'], 'type': q['type'], 'counts': Counter(), 'options': q.get('options', [])}
            if q['type'] == 'rating':
                for i in range(5, 0, -1): stats[q['id']]['options'].append(str(i))
    for r in survey.responses:
        for q_id, answer in r.answers.items():
            if q_id in stats:
                if isinstance(answer, list):
                    for sub in answer: stats[q_id]['counts'][sub] += 1
                else:
                    stats[q_id]['counts'][str(answer)] += 1
    return render_template('dashboard/survey_results.html', survey=survey, stats=stats, total_responses=total_responses)

@main_bp.route('/surveys/export/<int:id>')
@login_required
def export_survey_results(id):
    survey = get_authorized_surveys().filter_by(id=id).first_or_404()
    
    # 1. Gather all responses for the 'Data' sheet
    data = []
    for resp in survey.responses:
        row = {
            'Date': resp.submitted_at.strftime('%Y-%m-%d %H:%M'),
            'Respondent Name': resp.respondent_name or 'Anonymous',
            'Email Address': resp.respondent_email or 'N/A'
        }
        for q in survey.questions:
            if q['type'] in ['name', 'email']: continue
            ans = resp.answers.get(q['id'], '-')
            if isinstance(ans, list):
                ans = ", ".join(map(str, ans))
            row[q['text']] = ans
        data.append(row)

    df = pd.DataFrame(data)
    output = io.BytesIO()

    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        # --- SHEET 1: RAW DATA ---
        df.to_excel(writer, sheet_name='Responses', index=False)
        workbook  = writer.book
        worksheet_data = writer.sheets['Responses']
        
        # Header formatting
        header_fmt = workbook.add_format({'bold': True, 'bg_color': '#D7E4BC', 'border': 1})
        for col_num, value in enumerate(df.columns.values):
            worksheet_data.write(0, col_num, value, header_fmt)
            column_len = max(df[value].astype(str).map(len).max(), len(value)) + 2
            worksheet_data.set_column(col_num, col_num, column_len)

        # --- SHEET 2: SUMMARY CHARTS ---
        worksheet_charts = workbook.add_worksheet('Summary Charts')
        chart_position = 1 # Starting row for the first chart
        
        # We only create charts for choice, checkbox, or rating questions
        for q in survey.questions:
            if q['type'] not in ['choice', 'checkbox', 'rating']:
                continue
            
            # Count the occurrences for this question
            counts = {}
            for resp in survey.responses:
                ans = resp.answers.get(q['id'])
                if ans:
                    if isinstance(ans, list):
                        for item in ans:
                            counts[item] = counts.get(item, 0) + 1
                    else:
                        counts[ans] = counts.get(ans, 0) + 1
            
            if not counts: continue

            # Write the small summary table for the chart to reference (hidden columns)
            start_row = chart_position
            worksheet_charts.write(start_row, 10, q['text'], header_fmt) # Col K
            row_idx = start_row + 1
            for option, count in counts.items():
                worksheet_charts.write(row_idx, 10, option)
                worksheet_charts.write(row_idx, 11, count)
                row_idx += 1
            
            # Create the chart
            chart = workbook.add_chart({'type': 'pie' if q['type'] == 'choice' else 'column'})
            chart.add_series({
                'name':       q['text'],
                'categories': ['Summary Charts', start_row + 1, 10, row_idx - 1, 10],
                'values':     ['Summary Charts', start_row + 1, 11, row_idx - 1, 11],
            })
            chart.set_title({'name': q['text']})
            chart.set_style(10)

            # Insert the chart into the worksheet
            worksheet_charts.insert_chart(f'B{chart_position + 1}', chart)
            chart_position += 20 # Leave space for each chart

    output.seek(0)
    clean_title = secure_filename_arabic(survey.title)
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f"Analytics_{clean_title}.xlsx"
    )

@main_bp.route('/surveys/edit/<int:id>')
@login_required
def edit_survey(id):
    survey = get_authorized_surveys().filter_by(id=id).first_or_404()
    if not check_survey_permission(survey):
        flash("Access Denied.", "danger")
        return redirect(url_for('main.surveys_view'))
    
    return render_template('dashboard/survey_builder.html', survey=survey)

@main_bp.route('/surveys/update/<int:id>', methods=['POST'])
@login_required
def update_survey(id):
    survey = get_authorized_surveys().filter_by(id=id).first_or_404()
    if not check_survey_permission(survey):
        return jsonify({'error': 'Unauthorized'}), 403

    data = request.get_json()
    if not data or not data.get('title'):
        return jsonify({'error': 'Title required'}), 400

    # Update logic...
    survey.title = data.get('title')
    survey.description = data.get('description')
    survey.questions = data.get('questions', [])
    
    db.session.commit()
    audit_action('survey.update', details={'survey_id': survey.id, 'title': survey.title})
    socketio.emit('playlist_update')
    flash(f"Survey '{survey.title}' updated.", "success")
    
    return jsonify({
        'status': 'success',
        'message': f"Survey '{survey.title}' updated.",
        # Change the redirect from 'main.surveys_view' to 'main.survey_results'
        'redirect': url_for('main.survey_results', id=id) 
    })

@main_bp.route('/surveys/toggle_status/<int:id>', methods=['POST'])
@login_required
def toggle_survey_status(id):
    if not can_manage_infrastructure():
        flash("Access Denied.", "danger")
        return redirect(url_for('main.dashboard'))

    survey = get_authorized_surveys().filter_by(id=id).first_or_404()
    if not check_survey_permission(survey):
        flash("Access Denied.", "danger")
        return redirect(url_for('main.surveys_view'))
    # Toggle the active boolean
    survey.active = not survey.active
    
    # --- AUTO-REMOVE FROM PLAYLISTS IF CLOSED ---
    if not survey.active:
        # Delete all playlist items referencing this survey
        PlaylistItem.query.filter_by(survey_id=id).delete()
        # --------------------------------------------
    
    db.session.commit()
    audit_action('survey.toggle_status', details={'survey_id': survey.id, 'active': survey.active})
    
    # Notify screens to refresh immediately
    socketio.emit('playlist_update')
    
    status_text = "reopened" if survey.active else "closed and removed from all playlists"
    flash(f"Survey has been {status_text}.", "success")
    
    return redirect(url_for('main.survey_results', id=id))

@main_bp.route('/surveys/delete/<int:id>', methods=['POST'])
@login_required
def delete_survey(id):
    survey = get_authorized_surveys().filter_by(id=id).first_or_404()
    survey_title = survey.title
    if not check_survey_permission(survey):
        flash("Access Denied.", "danger")
        return redirect(url_for('main.surveys_view'))

    PlaylistItem.query.filter_by(survey_id=survey.id).delete()
    db.session.delete(survey)
    db.session.commit()
    audit_action('survey.delete', details={'survey_id': id, 'title': survey_title})
    socketio.emit('playlist_update')
    flash(f"Survey '{survey_title}' deleted.", "success")
    return redirect(url_for('main.surveys_view'))

@main_bp.route('/s/<int:id>', methods=['GET', 'POST'])
def public_survey(id):
    survey = Survey.query.get_or_404(id)
    
    # Check if survey is closed
    if not survey.active:
        return render_template('public/survey_closed.html', survey=survey)
    
    if not survey.active: return "Survey Closed."
    if request.method == 'POST':
        answers = {}
        name = request.form.get('name_field')
        email = request.form.get('email_field')
        for q in survey.questions:
            if q['type'] not in ['name', 'email']:
                answers[q['id']] = request.form.get(q['id'])
        db.session.add(SurveyResponse(survey_id=survey.id, respondent_name=name, respondent_email=email, answers=answers))
        db.session.commit()
        return render_template('public/survey_thankyou.html')
    return render_template('public/survey_view.html', survey=survey)

def build_background_music_payload(sequence_id):
    if not sequence_id:
        return None

    sequence = MusicSequence.query.get(sequence_id)
    if not sequence:
        return None

    items_payload = []
    for item in sorted(sequence.items, key=lambda x: x.item_order):
        media = item.media
        if not media or media.file_type != 'audio' or media.status != 'approved':
            continue

        media_url = media.filename if media.filename.startswith('http') else f"{Config.R2_PUBLIC_DOMAIN}/{media.filename}"
        items_payload.append({
            'id': item.id,
            'media_id': media.id,
            'name': media.name,
            'url': media_url,
            'start_offset_sec': item.start_offset_sec or 0.0,
            'end_offset_sec': item.end_offset_sec,
            'fade_in_sec': item.fade_in_sec or 0.0,
            'fade_out_sec': item.fade_out_sec or 0.0
        })

    if not items_payload:
        return None

    return {
        'id': sequence.id,
        'name': sequence.name,
        'loop_enabled': bool(sequence.loop_enabled),
        'items': items_payload
    }

# =======================
# PLAYER API & PREVIEW
# =======================

@main_bp.route('/play/<screen_identifier>')
def player(screen_identifier):
    screen = resolve_screen_by_identifier(screen_identifier)
    if not screen:
        abort(404)

    supplied_token = request.args.get('token', '')
    token_valid = is_valid_screen_access_token(screen, supplied_token)
    if not user_can_access_screen(screen) and not token_valid:
        abort(403)
    token = supplied_token if token_valid else build_screen_access_token(screen)

    api_url = url_for('main.api_sync', screen_identifier=screen.slug, token=token)
    return render_template(
        'player.html',
        screen_id=screen.slug,
        screen_token=token,
        api_url=api_url,
    )

@main_bp.route('/api/sync/<screen_identifier>')
def api_sync(screen_identifier):
    # 1. Resolve Screen (Try Slug first, then ID)
    screen = resolve_screen_by_identifier(screen_identifier)
    if not screen:
        return jsonify({'error': 'Screen not found'}), 404

    token = request.args.get('token', '')
    token_valid = is_valid_screen_access_token(screen, token)
    if not user_can_access_screen(screen) and not token_valid:
        return jsonify({'error': 'Unauthorized'}), 403
    
    # 2. Update Heartbeat
    try:
        screen.last_seen = datetime.utcnow()
        screen.ip_address = request.remote_addr
        db.session.commit()
    except Exception as e:
        db.session.rollback()

    # --- HELPER: Build Content List ---
    def get_content(pl_id):
        if not pl_id: return []
        try: 
            pl_id = int(pl_id)
        except (ValueError, TypeError): 
            return []

        pl = Playlist.query.get(pl_id)
        if not pl or is_entity_pending('playlist', pl.id): return []
        
        result = []
        for item in sorted(pl.items, key=lambda x: x.item_order):
            data = {
                'id': item.id, 
                'type': 'unknown', 
                'url': '', 
                'duration': item.duration * 1000,
                'filename': '',
                # Scheduling Info
                'start_date': item.start_date.isoformat() if item.start_date else None,
                'end_date': item.end_date.isoformat() if item.end_date else None,
                'start_time': item.start_time.strftime('%H:%M') if item.start_time else None,
                'end_time': item.end_time.strftime('%H:%M') if item.end_time else None,
                'days': item.days_of_week
            }
            
            if item.media:
                template_id = extract_template_id_from_media_name(item.media.name)

                if template_id:
                    template_obj = Template.query.get(template_id)
                    if template_obj and not is_entity_pending('template', template_obj.id):
                        rev = template_layout_revision(template_obj.layout_json)
                        data['type'] = 'web'
                        data['filename'] = f"Template: {template_obj.name}"
                        data['url'] = build_template_public_url(template_obj, rev=rev, external=True)
                    else:
                        continue
                else:
                    if item.media.file_type == 'audio':
                        continue
                    data['type'] = item.media.file_type
                    data['filename'] = item.media.filename
                    
                    # Check if it is an external link (YouTube/Web) OR an uploaded file
                    if item.media.file_type == 'qr':
                        data['url'] = f"https://api.qrserver.com/v1/create-qr-code/?size=1000x1000&data={quote_plus(item.media.filename)}"
                    elif item.media.file_type == 'web':
                        safe_url = normalize_external_web_url(item.media.filename)
                        if not safe_url:
                            continue
                        data['url'] = safe_url
                    elif item.media.file_type == 'youtube':
                        data['url'] = item.media.filename
                    elif item.media.filename.startswith('http'):
                        data['url'] = item.media.filename
                    else:
                        # --- USE R2 PUBLIC URL ---
                        data['url'] = f"{Config.R2_PUBLIC_DOMAIN}/{item.media.filename}"

            elif item.survey:
                if is_entity_pending('survey', item.survey.id):
                    continue
                data['type'] = 'web' # Surveys render as web pages (iframe)
                data['url'] = url_for('main.public_survey', id=item.survey.id, _external=True)
                data['filename'] = f"Survey: {item.survey.title}"
            
            result.append(data)
        return result

    # --- RESOLVE ZONES (INHERITANCE LOGIC) ---
    zones_payload = {}
    
    # 1. Start with Screen's Config
    layout_cfg = screen.layout_config
    mapping = screen.zone_map
    music_sequence_id = screen.music_sequence_id
    
    # 2. If Screen has NO layout, check Group (Inheritance)
    if not layout_cfg and screen.group:
        layout_cfg = screen.group.layout_config
        mapping = screen.group.zone_map
    if screen.group and not music_sequence_id:
        music_sequence_id = screen.group.music_sequence_id

    # 3. If still nothing, Default to Fullscreen
    if not layout_cfg:
        layout_cfg = [{"id": "zone_1", "top": 0, "left": 0, "width": 100, "height": 100, "z": 1}]
    
    mapping = mapping or {}
    
    # 4. Fill Payload
    for zone in layout_cfg:
        z_id = zone['id']
        pl_id = mapping.get(z_id)
        
        # Backward Compatibility for "zone_1" legacy columns
        if not pl_id and z_id == "zone_1":
            # Screen Legacy -> Group Legacy
            pl_id = screen.playlist_id or (screen.group.assigned_playlist.id if screen.group and screen.group.assigned_playlist else None)
            
        zones_payload[z_id] = get_content(pl_id)

    # 5. Ticker (Global)
    ticker_data = {'message': "", 'active': False}
    try:
        ticker = Ticker.query.get(1)
        if not ticker:
            ticker = Ticker(id=1, message="Welcome", is_active=True)
            db.session.add(ticker)
            db.session.commit()
        ticker_data = {'message': ticker.message, 'active': ticker.is_active}
    except: db.session.rollback()
    
    background_music = build_background_music_payload(music_sequence_id)
    return jsonify({
        'screen': screen.name,
        'slug': screen.slug, # Return the slug just in case the player needs it
        'layout_config': layout_cfg, 
        'zones': zones_payload,
        'background_music': background_music,
        'force_mute_zone_media': bool(background_music),
        'ticker': ticker_data,
        
        # --- VOLUME SETTINGS ---
        'global_volume': screen.volume if screen.volume is not None else 100,
        'volume_override': screen.volume_override
    })

@main_bp.route('/playlist/preview/<int:id>')
@login_required
def preview_playlist(id):
    get_authorized_query(Playlist).filter_by(id=id).first_or_404()
    # Pass-through preview params (used by layout designer iframe preview).
    params = {'playlist_id': id}
    volume_arg = request.args.get('volume')
    mute_media_arg = request.args.get('mute_media')
    music_sequence_arg = request.args.get('music_sequence_id')
    play_bg_arg = request.args.get('play_bg')
    if volume_arg not in [None, '']:
        params['volume'] = volume_arg
    if mute_media_arg not in [None, '']:
        params['mute_media'] = mute_media_arg
    if music_sequence_arg not in [None, '']:
        params['music_sequence_id'] = music_sequence_arg
    if play_bg_arg not in [None, '']:
        params['play_bg'] = play_bg_arg
    api_url = url_for('main.api_playlist_preview', **params)
        
    return render_template('player.html', screen_id=0, api_url=api_url, preview_mode=True)

@main_bp.route('/api/preview/<int:playlist_id>')
@login_required
def api_playlist_preview(playlist_id):
    playlist = get_authorized_query(Playlist).filter_by(id=playlist_id).first_or_404()

    # Volume from query params (used by layout designer preview)
    try:
        global_volume = int(request.args.get('volume', 100))
    except (TypeError, ValueError):
        global_volume = 100
    mute_media = str(request.args.get('mute_media', '')).strip().lower() in ['1', 'true', 'yes', 'on']
    music_sequence_id = sanitize_music_sequence_assignment(request.args.get('music_sequence_id'))
    play_bg = str(request.args.get('play_bg', '')).strip().lower() in ['1', 'true', 'yes', 'on']
    background_music = build_background_music_payload(music_sequence_id) if (play_bg and music_sequence_id) else None

    volume_override = True

    def build_content(pl):
        result = []
        for item in sorted(pl.items, key=lambda x: x.item_order):
            data = {
                'id': item.id,
                'type': 'unknown',
                'url': '',
                'duration': item.duration * 1000,
                'filename': '',
                'start_date': item.start_date.isoformat() if item.start_date else None,
                'end_date': item.end_date.isoformat() if item.end_date else None,
                'start_time': item.start_time.strftime('%H:%M') if item.start_time else None,
                'end_time': item.end_time.strftime('%H:%M') if item.end_time else None,
                'days': item.days_of_week
            }

            if item.media:
                template_id = extract_template_id_from_media_name(item.media.name)

                if template_id:
                    template_obj = Template.query.get(template_id)
                    if template_obj and not is_entity_pending('template', template_obj.id):
                        rev = template_layout_revision(template_obj.layout_json)
                        data['type'] = 'web'
                        data['filename'] = f"Template: {template_obj.name}"
                        data['url'] = build_template_public_url(template_obj, rev=rev, external=True)
                    else:
                        continue
                else:
                    if item.media.file_type == 'audio':
                        continue
                    data['type'] = item.media.file_type
                    data['filename'] = item.media.filename
                    if item.media.file_type == 'qr':
                        data['url'] = f"https://api.qrserver.com/v1/create-qr-code/?size=1000x1000&data={quote_plus(item.media.filename)}"
                    elif item.media.file_type == 'web':
                        safe_url = normalize_external_web_url(item.media.filename)
                        if not safe_url:
                            continue
                        data['url'] = safe_url
                    elif item.media.file_type == 'youtube':
                        data['url'] = item.media.filename
                    elif item.media.filename.startswith('http'):
                        data['url'] = item.media.filename
                    else:
                        # --- USE R2 PUBLIC URL ---
                        data['url'] = f"{Config.R2_PUBLIC_DOMAIN}/{item.media.filename}"
            elif item.survey:
                if is_entity_pending('survey', item.survey.id):
                    continue
                data['type'] = 'web'
                data['url'] = url_for('main.public_survey', id=item.survey.id, _external=True)
                data['filename'] = f"Survey: {item.survey.title}"

            result.append(data)
        return result

    ticker = Ticker.query.get(1)

    return jsonify({
        'screen': f"Preview: {playlist.name}",
        'layout_config': [
            {
                'id': 'zone_1',
                'top': 0,
                'left': 0,
                'width': 100,
                'height': 100,
                'z': 1
            }
        ],
        'zones': {
            'zone_1': build_content(playlist)
        },
        'background_music': background_music,
        'force_mute_zone_media': bool(mute_media or background_music),
        'global_volume': global_volume,
        'volume_override': volume_override,
        'ticker': {
            'message': ticker.message if ticker else "",
            'active': ticker.is_active if ticker else False
        }
    })

@main_bp.route('/group/preview/<int:id>')
@login_required
def preview_group(id):
    get_authorized_query(ScreenGroup).filter_by(id=id).first_or_404()
    api_url = url_for('main.api_group_preview', group_id=id)
    return render_template('player.html', screen_id=f'group-{id}', api_url=api_url, preview_mode=True)

@main_bp.route('/api/group/preview/<int:group_id>')
@login_required
def api_group_preview(group_id):
    group = get_authorized_query(ScreenGroup).filter_by(id=group_id).first_or_404()

    # Optional query-param override (useful if launched from a layout editor later)
    try:
        global_volume = int(request.args.get('volume', group.volume if group.volume is not None else 100))
    except (TypeError, ValueError):
        global_volume = group.volume if group.volume is not None else 100
    volume_override = bool(group.volume_override)

    def get_content(pl_id):
        if not pl_id:
            return []
        try:
            pl_id = int(pl_id)
        except (ValueError, TypeError):
            return []

        pl = Playlist.query.get(pl_id)
        if not pl or is_entity_pending('playlist', pl.id):
            return []

        result = []
        for item in sorted(pl.items, key=lambda x: x.item_order):
            data = {
                'id': item.id,
                'type': 'unknown',
                'url': '',
                'duration': item.duration * 1000,
                'filename': '',
                'start_date': item.start_date.isoformat() if item.start_date else None,
                'end_date': item.end_date.isoformat() if item.end_date else None,
                'start_time': item.start_time.strftime('%H:%M') if item.start_time else None,
                'end_time': item.end_time.strftime('%H:%M') if item.end_time else None,
                'days': item.days_of_week
            }

            if item.media:
                template_id = extract_template_id_from_media_name(item.media.name)
                if template_id:
                    template_obj = Template.query.get(template_id)
                    if template_obj and not is_entity_pending('template', template_obj.id):
                        rev = template_layout_revision(template_obj.layout_json)
                        data['type'] = 'web'
                        data['filename'] = f"Template: {template_obj.name}"
                        data['url'] = build_template_public_url(template_obj, rev=rev, external=True)
                    else:
                        continue
                else:
                    if item.media.file_type == 'audio':
                        continue
                    data['type'] = item.media.file_type
                    data['filename'] = item.media.filename
                    if item.media.file_type == 'qr':
                        data['url'] = f"https://api.qrserver.com/v1/create-qr-code/?size=1000x1000&data={quote_plus(item.media.filename)}"
                    elif item.media.file_type == 'web':
                        safe_url = normalize_external_web_url(item.media.filename)
                        if not safe_url:
                            continue
                        data['url'] = safe_url
                    elif item.media.file_type == 'youtube':
                        data['url'] = item.media.filename
                    elif item.media.filename.startswith('http'):
                        data['url'] = item.media.filename
                    else:
                        data['url'] = f"{Config.R2_PUBLIC_DOMAIN}/{item.media.filename}"
            elif item.survey:
                if is_entity_pending('survey', item.survey.id):
                    continue
                data['type'] = 'web'
                data['url'] = url_for('main.public_survey', id=item.survey.id, _external=True)
                data['filename'] = f"Survey: {item.survey.title}"

            result.append(data)
        return result

    layout_cfg = group.layout_config or [{"id": "zone_1", "top": 0, "left": 0, "width": 100, "height": 100, "z": 1}]
    mapping = group.zone_map or {}
    zones_payload = {}
    for zone in layout_cfg:
        z_id = zone['id']
        pl_id = mapping.get(z_id)
        if not pl_id and z_id == "zone_1":
            pl_id = group.playlist_id
        zones_payload[z_id] = get_content(pl_id)

    ticker = Ticker.query.get(1)
    background_music = build_background_music_payload(group.music_sequence_id)
    return jsonify({
        'screen': f"Group Preview: {group.name}",
        'layout_config': layout_cfg,
        'zones': zones_payload,
        'background_music': background_music,
        'force_mute_zone_media': bool(background_music),
        'global_volume': global_volume,
        'volume_override': volume_override,
        'ticker': {
            'message': ticker.message if ticker else "",
            'active': ticker.is_active if ticker else False
        }
    })
