from flask import render_template, redirect, url_for, flash, request
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash
from datetime import datetime, timedelta
from app import db, login_manager
from app.auth import auth_bp
from app.models import User
from app.activity import log_activity

LOGIN_RATE_LIMIT_WINDOW = timedelta(minutes=15)
LOGIN_RATE_LIMIT_ATTEMPTS = 8
_login_attempts = {}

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
            return render_template('auth/login.html'), 429
        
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
            
    return render_template('auth/login.html')

@auth_bp.route('/logout')
@login_required
def logout():
    log_activity(action='auth.logout', status_code=200, user=current_user)
    logout_user()
    flash('You have been logged out.', 'info')
    # Redirect to the public landing page (/) instead of login
    return redirect(url_for('main.index'))
