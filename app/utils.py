import os
import uuid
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