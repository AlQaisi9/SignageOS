from flask import render_template, redirect, url_for, flash, request, current_app
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash
from datetime import datetime, timedelta
import requests as http_requests
from app import db, login_manager
from app.auth import auth_bp
from app.models import User
from app.activity import log_activity

LOGIN_RATE_LIMIT_WINDOW = timedelta(minutes=15)
LOGIN_RATE_LIMIT_ATTEMPTS = 8
_login_attempts = {}


def _render_login(status_code=200):
    return render_template(
        'auth/login.html',
        recaptcha_enabled=current_app.config.get('RECAPTCHA_ENABLED', False),
        recaptcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY', '')
    ), status_code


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
        recaptcha_token = request.form.get('g-recaptcha-response', '')
        username = request.form.get('username')
        password = request.form.get('password')
        ip = request.headers.get('X-Forwarded-For', request.remote_addr or '').split(',')[0].strip() or 'unknown'
        key = f"{ip}:{(username or '').strip().lower()}"
        now = datetime.utcnow()

        attempts = _login_attempts.get(key, [])
        attempts = [ts for ts in attempts if now - ts <= LOGIN_RATE_LIMIT_WINDOW]
        if len(attempts) >= LOGIN_RATE_LIMIT_ATTEMPTS:
            flash('Too many login attempts. Please wait 15 minutes and try again.', 'warning')
            _login_attempts[key] = attempts
            log_activity(action='auth.login_rate_limited', status_code=429, details={'username': username})
            return _render_login(429)

        if not _verify_recaptcha(recaptcha_token, ip):
            flash('CAPTCHA verification failed. Please try again.', 'warning')
            log_activity(action='auth.login_captcha_failed', status_code=400, details={'username': username})
            return _render_login(400)
        
        # Check if user exists in DB
        user = User.query.filter_by(username=username).first()
        
        # Verify password hash
        # Note: Ensure your User model has 'password_hash' or use user.check_password(password) if you defined a helper
        if user and check_password_hash(user.password_hash, password):
            _login_attempts.pop(key, None)
            login_user(user)
            log_activity(action='auth.login_success', status_code=200, user=user)
            
            # If they tried to access a restricted page (e.g. /control), redirect them there after login
            next_page = request.args.get('next')
            
            # Security check: Ensure 'next' is not an external URL (Open Redirect protection)
            if not next_page or not next_page.startswith('/'):
                next_page = url_for('main.dashboard')
                
            return redirect(next_page)
        else:
            attempts.append(now)
            _login_attempts[key] = attempts
            log_activity(action='auth.login_failed', status_code=401, details={'username': username})
            flash('Invalid username or password', 'danger')
            
    return _render_login()

@auth_bp.route('/logout')
@login_required
def logout():
    log_activity(action='auth.logout', status_code=200, user=current_user)
    logout_user()
    flash('You have been logged out.', 'info')
    # Redirect to the public landing page (/) instead of login
    return redirect(url_for('main.index'))
