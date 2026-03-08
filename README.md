# SignageOS

SignageOS is a Flask-based digital signage platform for managing screens, media libraries, playlists, layouts, and audience engagement tools from one admin console.

## New and Updated Features

### Security and Access
- Login protection with Google reCAPTCHA verification.
- Role-based access control for `super_admin`, `dept_admin`, and uploader users.
- Department-scoped visibility to isolate users and content.
- Session hardening and authenticated CSRF checks for protected actions.
- Login rate limiting to reduce brute-force attempts.

### Screen and Content Operations
- Real-time screen sync and status updates over Socket.IO.
- Screen grouping for bulk assignment and easier operations.
- Playlist scheduling with date/time/day controls.
- Multi-zone layout and template workflows for advanced screen composition.
- Emergency override support for urgent broadcasts.

### Moderation and Governance
- Moderation queue for pending content and controlled publishing.
- Activity logging for security and operational auditing.
- Department-aware approvals and visibility rules.

### Engagement and Reporting
- Built-in survey builder and public survey views.
- Survey response export support (Excel workflow).
- Global ticker messages for organization-wide announcements.

## Tech Stack
- Backend: Flask, SQLAlchemy, Flask-Login, Flask-Migrate
- Realtime: Flask-SocketIO (eventlet)
- Frontend: Jinja2 templates, Bootstrap 5, vanilla JavaScript
- Storage: Local uploads and Cloudflare R2 support
- Utilities: Pillow, pdf2image, pandas, xlsxwriter

## Quick Start

1. Clone the repository
```bash
git clone https://github.com/yourusername/signage-os.git
cd signage-os
```

2. Create and activate a virtual environment
```bash
# Linux/macOS
python3 -m venv venv
source venv/bin/activate

# Windows (PowerShell)
python -m venv venv
.\venv\Scripts\Activate.ps1
```

3. Install dependencies
```bash
pip install -r requirements.txt
```

4. Configure environment variables in `.env`
```env
SECRET_KEY=change-me
FLASK_ENV=production
DATABASE_URL=sqlite:///signage.db

# reCAPTCHA (required only when enabled)
RECAPTCHA_ENABLED=1
RECAPTCHA_SITE_KEY=your_site_key
RECAPTCHA_SECRET_KEY=your_secret_key
```

5. Run the app
```bash
python run.py
```

App default URL: `http://127.0.0.1:5000`

## Default Admin

If your setup seeds defaults, use:
- Username: `admin`
- Password: `admin`

Change default credentials immediately in non-dev environments.

## Deployment Notes
- Set secure cookie flags in production (`SESSION_COOKIE_SECURE=1`, `REMEMBER_COOKIE_SECURE=1`).
- Configure allowed Socket.IO origins with `SOCKETIO_CORS_ALLOWED_ORIGINS`.
- Add valid hostnames in your Google reCAPTCHA configuration.
- If using R2, configure `R2_ACCOUNT_ID`, `R2_BUCKET_NAME`, `R2_ACCESS_KEY`, `R2_SECRET_KEY`, `R2_ENDPOINT`, and `R2_PUBLIC_DOMAIN`.
