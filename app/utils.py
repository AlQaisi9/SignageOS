import os
import uuid
import hmac
import hashlib
import filetype # <--- NEW IMPORT
from werkzeug.utils import secure_filename
from flask import current_app

# Define allowed MIME types map
ALLOWED_MIMES = {
    'image/jpeg': 'image',
    'image/png': 'image',
    'image/gif': 'image',
    'image/webp': 'image',
    'video/mp4': 'video',
    'video/mpeg': 'video',
    'video/quicktime': 'video', # .mov
    'video/x-msvideo': 'video',  # .avi
    'font/ttf': 'font',
    'font/otf': 'font',
    'font/woff': 'font',
    'font/woff2': 'font',
    'application/x-font-ttf': 'font',
    'application/x-font-opentype': 'font'
}


def _token_secret():
    secret = current_app.config.get('SECRET_KEY', '')
    if not isinstance(secret, str):
        secret = str(secret or '')
    return secret.encode('utf-8')


def build_signed_token(scope, value):
    """Build deterministic HMAC token for public player/template links."""
    raw = f"{scope}:{value}".encode('utf-8')
    return hmac.new(_token_secret(), raw, hashlib.sha256).hexdigest()


def secure_compare(value_a, value_b):
    if value_a is None or value_b is None:
        return False
    return hmac.compare_digest(str(value_a), str(value_b))


def build_screen_access_token(screen):
    if not screen:
        return ''
    return build_signed_token('screen', f"{screen.id}:{screen.slug}")


def is_valid_screen_access_token(screen, provided_token):
    expected = build_screen_access_token(screen)
    return bool(expected) and secure_compare(expected, provided_token)


def build_template_access_token(template_or_id):
    template_id = getattr(template_or_id, 'id', template_or_id)
    if template_id in (None, ''):
        return ''
    return build_signed_token('template', str(template_id))


def is_valid_template_access_token(template_or_id, provided_token):
    expected = build_template_access_token(template_or_id)
    return bool(expected) and secure_compare(expected, provided_token)

def process_upload(file_storage):
    """
    Validates file content (Magic Numbers) and saves it.
    Returns a list of metadata dictionaries.
    """
    # 1. Read the first 2048 bytes to guess the type
    head = file_storage.read(2048)
    
    # 2. Reset file pointer to beginning (CRITICAL, otherwise save is empty)
    file_storage.seek(0)
    
    # 3. Guess file type based on headers (Magic Numbers)
    kind = filetype.guess(head)
    
    if kind is None:
        # Could not determine type (likely text, script, or exe)
        print(f"Security Alert: Could not determine file type for {file_storage.filename}")
        return []

    # 4. Check if the detected MIME type is allowed
    if kind.mime not in ALLOWED_MIMES:
        print(f"Security Alert: Rejected {file_storage.filename}. Detected type: {kind.mime}")
        return []

    # 5. Determine internal file_type ('image' or 'video')
    internal_type = ALLOWED_MIMES[kind.mime]
    
    # 6. Safe Filename Logic
    original_name = secure_filename(file_storage.filename)
    extension = kind.extension # Use the REAL extension, not what user typed
    unique_filename = f"{uuid.uuid4().hex}.{extension}"
    
    save_path = os.path.join(current_app.config['UPLOAD_FOLDER'], unique_filename)
    
    # 7. Save File
    file_storage.save(save_path)
    
    # 8. Get Size
    size = os.path.getsize(save_path)
    
    return [{
        'filename': unique_filename,
        'name': original_name,
        'type': internal_type,
        'size': size
    }]

def extract_youtube_id(url):
    """
    Extracts the Video ID from various YouTube URL formats.
    """
    import re
    if not url: return None
    
    # Patterns for: youtube.com/watch?v=, youtu.be/, shorts/
    patterns = [
        r'(?:v=|\/)([0-9A-Za-z_-]{11}).*',
        r'(?:embed\/)([0-9A-Za-z_-]{11})',
        r'(?:shorts\/)([0-9A-Za-z_-]{11})'
    ]
    
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
            
    return None
