import secrets
from datetime import datetime, timedelta
from urllib.parse import urlparse

from flask import render_template, redirect, url_for, flash, request, current_app, session, make_response
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
import requests as http_requests
from app import db, login_manager
from app.auth import auth_bp
from app.models import User, LoginAttempt
from app.activity import log_activity

LOGIN_RATE_LIMIT_WINDOW = timedelta(minutes=15)
LOGIN_RATE_LIMIT_ATTEMPTS = 8
LOGIN_RATE_LIMIT_ATTEMPTS_PER_IP = 40
LOGIN_RATE_LIMIT_ATTEMPTS_PER_USER = 12
LOGIN_FORM_TOKEN_TTL = timedelta(minutes=15)
_login_attempts = {}
_DUMMY_PASSWORD_HASH = generate_password_hash('not-a-real-password', method='scrypt')
_last_attempt_cleanup_at = None


def _render_login(status_code=200):
    token = secrets.token_urlsafe(32)
    session['login_form_token'] = token
    session['login_form_token_at'] = datetime.utcnow().isoformat()
    response = make_response(render_template(
        'auth/login.html',
        login_form_token=token,
        recaptcha_enabled=current_app.config.get('RECAPTCHA_ENABLED', False),
        recaptcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY', '')
    ), status_code)
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


def _cleanup_attempts(now):
    if len(_login_attempts) < 2000:
        return
    stale_cutoff = now - LOGIN_RATE_LIMIT_WINDOW
    for key in list(_login_attempts.keys()):
        kept = [ts for ts in _login_attempts.get(key, []) if ts >= stale_cutoff]
        if kept:
            _login_attempts[key] = kept
        else:
            _login_attempts.pop(key, None)


def _pruned_attempts(key, now):
    attempts = _login_attempts.get(key, [])
    attempts = [ts for ts in attempts if now - ts <= LOGIN_RATE_LIMIT_WINDOW]
    _login_attempts[key] = attempts
    return attempts


def _db_cleanup_attempts(now):
    global _last_attempt_cleanup_at
    if _last_attempt_cleanup_at and (now - _last_attempt_cleanup_at) < timedelta(minutes=1):
        return
    cutoff = now - LOGIN_RATE_LIMIT_WINDOW
    try:
        LoginAttempt.query.filter(LoginAttempt.created_at < cutoff).delete(synchronize_session=False)
        db.session.commit()
        _last_attempt_cleanup_at = now
    except Exception:
        db.session.rollback()


def _db_attempt_count(now, ip=None, username_norm=None):
    cutoff = now - LOGIN_RATE_LIMIT_WINDOW
    query = LoginAttempt.query.filter(LoginAttempt.created_at >= cutoff)
    if ip is not None:
        query = query.filter(LoginAttempt.ip_address == ip)
    if username_norm is not None:
        query = query.filter(LoginAttempt.username_norm == username_norm)
    try:
        return query.count()
    except Exception:
        db.session.rollback()
        return 0


def _db_record_attempt(now, ip, username_norm):
    try:
        db.session.add(LoginAttempt(ip_address=ip, username_norm=username_norm or None, created_at=now))
        db.session.commit()
    except Exception:
        db.session.rollback()


def _db_clear_attempts(ip, username_norm):
    try:
        LoginAttempt.query.filter(
            LoginAttempt.ip_address == ip,
            LoginAttempt.username_norm == (username_norm or None)
        ).delete(synchronize_session=False)
        if username_norm:
            LoginAttempt.query.filter(LoginAttempt.username_norm == username_norm).delete(synchronize_session=False)
        db.session.commit()
    except Exception:
        db.session.rollback()


def _is_safe_next_path(next_page):
    if not next_page or not isinstance(next_page, str):
        return False
    if not next_page.startswith('/') or next_page.startswith('//'):
        return False
    parsed = urlparse(next_page)
    return (parsed.scheme == '' and parsed.netloc == '')


def _validate_login_form_token():
    sent = request.form.get('login_form_token', '')
    expected = session.pop('login_form_token', '')
    issued_raw = session.pop('login_form_token_at', '')
    if not sent or not expected or sent != expected:
        return False
    try:
        issued_at = datetime.fromisoformat(issued_raw)
    except Exception:
        return False
    return (datetime.utcnow() - issued_at) <= LOGIN_FORM_TOKEN_TTL


def _verify_recaptcha(token, remote_ip):
    if not current_app.config.get('RECAPTCHA_ENABLED', False):
        return True

    secret_key = current_app.config.get('RECAPTCHA_SECRET_KEY', '')
    site_key = current_app.config.get('RECAPTCHA_SITE_KEY', '')
    if not secret_key or not site_key:
        current_app.logger.warning('reCAPTCHA is enabled but keys are missing. Blocking login.')
        return False

    if not token:
        return False

    try:
        response = http_requests.post(
            'https://www.google.com/recaptcha/api/siteverify',
            data={'secret': secret_key, 'response': token, 'remoteip': remote_ip},
            timeout=5
        )
        payload = response.json()
        return bool(payload.get('success'))
    except Exception:
        current_app.logger.exception('reCAPTCHA verification failed due to request error.')
        return False

# This function tells Flask-Login how to find a specific user from the ID stored in the session cookie
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    # If user is already logged in, send them straight to the dashboard
    # This will now redirect to /control automatically
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    
    if request.method == 'POST':
        if not _validate_login_form_token():
            flash('Security validation failed. Please try again.', 'warning')
            log_activity(action='auth.login_token_failed', status_code=400, details={})
            return _render_login(400)

        recaptcha_token = request.form.get('g-recaptcha-response', '')
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        username_norm = username.lower()
        # Avoid trusting spoofable headers unless proxy handling is explicitly configured.
        ip = (request.remote_addr or '').strip() or 'unknown'
        key_combo = f"{ip}:{username_norm}"
        key_ip = f"ip:{ip}"
        key_user = f"user:{username_norm}" if username_norm else None
        now = datetime.utcnow()
        _cleanup_attempts(now)
        _db_cleanup_attempts(now)

        attempts_combo = _pruned_attempts(key_combo, now)
        attempts_ip = _pruned_attempts(key_ip, now)
        attempts_user = _pruned_attempts(key_user, now) if key_user else []
        db_attempts_combo = _db_attempt_count(now, ip=ip, username_norm=username_norm) if username_norm else 0
        db_attempts_ip = _db_attempt_count(now, ip=ip)
        db_attempts_user = _db_attempt_count(now, username_norm=(username_norm or None)) if username_norm else 0
        if (
            max(len(attempts_combo), db_attempts_combo) >= LOGIN_RATE_LIMIT_ATTEMPTS or
            max(len(attempts_ip), db_attempts_ip) >= LOGIN_RATE_LIMIT_ATTEMPTS_PER_IP or
            max(len(attempts_user), db_attempts_user) >= LOGIN_RATE_LIMIT_ATTEMPTS_PER_USER
        ):
            flash('Too many login attempts. Please wait 15 minutes and try again.', 'warning')
            log_activity(action='auth.login_rate_limited', status_code=429, details={'username': username})
            return _render_login(429)

        if not _verify_recaptcha(recaptcha_token, ip):
            flash('CAPTCHA verification failed. Please try again.', 'warning')
            log_activity(action='auth.login_captcha_failed', status_code=400, details={'username': username})
            return _render_login(400)
        
        # Check if user exists in DB
        user = User.query.filter_by(username=username).first()
        
        # Timing-safe-ish check path: always run a hash verify cost even when user doesn't exist.
        hash_to_check = (user.password_hash if (user and user.password_hash) else _DUMMY_PASSWORD_HASH)
        password_ok = check_password_hash(hash_to_check, password)
        if user and password_ok:
            _login_attempts.pop(key_combo, None)
            _login_attempts.pop(key_ip, None)
            if key_user:
                _login_attempts.pop(key_user, None)
            _db_clear_attempts(ip, username_norm)
            if not (user.password_hash or '').startswith('scrypt:'):
                # Seamless hash upgrade for legacy accounts after successful login.
                user.password_hash = generate_password_hash(password, method='scrypt')
                db.session.commit()
            session.clear()
            login_user(user)
            log_activity(action='auth.login_success', status_code=200, user=user)
            
            # If they tried to access a restricted page (e.g. /control), redirect them there after login
            next_page = request.args.get('next')
            
            # Security check: Ensure 'next' is a local in-app path only.
            if not _is_safe_next_path(next_page):
                next_page = url_for('main.dashboard')
                
            return redirect(next_page)
        else:
            _login_attempts.setdefault(key_combo, []).append(now)
            _login_attempts.setdefault(key_ip, []).append(now)
            if key_user:
                _login_attempts.setdefault(key_user, []).append(now)
            _db_record_attempt(now, ip, username_norm)
            log_activity(action='auth.login_failed', status_code=401, details={'username': username})
            flash('Invalid username or password', 'danger')
            
    return _render_login()

@auth_bp.route('/logout')
@login_required
def logout():
    log_activity(action='auth.logout', status_code=200, user=current_user)
    logout_user()
    # Redirect to the public landing page (/) instead of login
    return redirect(url_for('main.index'))
