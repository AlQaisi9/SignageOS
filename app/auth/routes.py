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
from app.security import (
    normalize_email,
    is_valid_email,
    issue_otp_challenge,
    verify_otp_challenge,
    send_templated_email,
    check_otp_verify_rate_limit,
    check_otp_resend_rate_limit,
    record_otp_attempt,
    verify_backup_code,
)
try:
    from authlib.integrations.flask_client import OAuth
except Exception:  # pragma: no cover
    OAuth = None

oauth = OAuth() if OAuth else None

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
        recaptcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY', ''),
        google_oauth_enabled=_oauth_login_enabled('google'),
        microsoft_oauth_enabled=_oauth_login_enabled('microsoft'),
        login_support_email=_get_support_email(),
    ), status_code)
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


def _oauth_login_enabled(provider):
    if oauth is None:
        return False
    if provider == 'google':
        return bool(
            current_app.config.get('GOOGLE_OAUTH_ENABLED') and
            current_app.config.get('GOOGLE_OAUTH_CLIENT_ID') and
            current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET')
        )
    if provider == 'microsoft':
        return bool(
            current_app.config.get('MICROSOFT_OAUTH_ENABLED') and
            current_app.config.get('MICROSOFT_OAUTH_CLIENT_ID') and
            current_app.config.get('MICROSOFT_OAUTH_CLIENT_SECRET')
        )
    return False


def _get_support_email():
    value = (current_app.config.get('LOGIN_SUPPORT_EMAIL') or '').strip()
    return value or 'info.signageos@gmail.com'


def _otp_enabled():
    return bool(current_app.config.get('OTP_ENABLED', True))


def _user_requires_otp(user):
    return _otp_enabled() and bool(getattr(user, 'two_factor_enabled', True))


def _flash_unregistered_email():
    support_email = _get_support_email()
    flash(f'This email is not registered. Please contact {support_email}.', 'warning')


def _clean_name(value):
    return ' '.join(str(value or '').strip().split())


def _extract_profile_names(profile):
    payload = profile or {}
    first_name = _clean_name(
        payload.get('given_name') or
        payload.get('givenName') or
        payload.get('first_name')
    )
    last_name = _clean_name(
        payload.get('family_name') or
        payload.get('surname') or
        payload.get('last_name')
    )
    full_name = _clean_name(payload.get('name') or payload.get('displayName'))

    if not first_name and full_name:
        parts = full_name.split(' ')
        if len(parts) == 1:
            first_name = parts[0]
        else:
            first_name = parts[0]
            if not last_name:
                last_name = ' '.join(parts[1:])

    return first_name, last_name


def _sync_user_names_from_oauth_profile(user, profile, provider):
    first_name, last_name = _extract_profile_names(profile)
    if not first_name and not last_name:
        return

    changed = False
    if not _clean_name(user.first_name) and first_name:
        user.first_name = first_name
        changed = True
    if not _clean_name(user.last_name) and last_name:
        user.last_name = last_name
        changed = True
    if not changed:
        return

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            'Failed to sync %s profile names for user_id=%s',
            provider,
            user.id,
        )


def _ensure_oauth_client(provider):
    if oauth is None:
        return None
    if provider == 'google':
        name = 'google'
        client = oauth.create_client(name)
        if client:
            return client
        oauth.register(
            name=name,
            server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
            client_id=current_app.config.get('GOOGLE_OAUTH_CLIENT_ID'),
            client_secret=current_app.config.get('GOOGLE_OAUTH_CLIENT_SECRET'),
            client_kwargs={'scope': 'openid email profile'},
        )
        return oauth.create_client(name)
    if provider == 'microsoft':
        name = 'microsoft'
        client = oauth.create_client(name)
        if client:
            return client
        tenant = (current_app.config.get('MICROSOFT_OAUTH_TENANT') or 'common').strip() or 'common'
        oauth.register(
            name=name,
            server_metadata_url=f'https://login.microsoftonline.com/{tenant}/v2.0/.well-known/openid-configuration',
            client_id=current_app.config.get('MICROSOFT_OAUTH_CLIENT_ID'),
            client_secret=current_app.config.get('MICROSOFT_OAUTH_CLIENT_SECRET'),
            client_kwargs={'scope': 'openid email profile User.Read'},
        )
        return oauth.create_client(name)
    return None


def _login_user_with_fresh_session(user):
    session.clear()
    login_user(user)
    session['auth_session_version'] = int(getattr(user, 'session_version', 1) or 1)


def _complete_login_without_otp(user, next_page, success_action):
    _login_user_with_fresh_session(user)
    if not _is_safe_next_path(next_page):
        next_page = url_for('main.dashboard')
    flash('Signed in successfully.', 'success')
    log_activity(action=f'{success_action}_without_2fa', status_code=200, details={'user_id': user.id})
    return redirect(next_page)


def _start_otp_login_flow(user, next_page, success_action):
    otp_code, _ = issue_otp_challenge(user.id, 'login')
    sent = send_templated_email(
        user.email,
        'otp_login',
        {
            'username': user.username,
            'otp_code': otp_code,
            'ttl_minutes': current_app.config.get("OTP_CODE_TTL_MINUTES", 10),
        },
        fallback_subject='SignageOS Login OTP',
        fallback_text=f'Your SignageOS login code is: {otp_code}\n\nThis code expires in {current_app.config.get("OTP_CODE_TTL_MINUTES", 10)} minutes.'
    )
    if not sent:
        if current_app.config.get('ENV') != 'production':
            flash(f'DEV OTP: {otp_code}', 'warning')
        else:
            flash('Unable to send OTP email right now. Please try again.', 'danger')
            log_activity(action=f'{success_action}_otp_send_failed', status_code=503, details={'user_id': user.id})
            return False

    session['pending_login_user_id'] = user.id
    session['pending_login_next'] = next_page
    flash('OTP code sent to your email.', 'info')
    log_activity(action=success_action, status_code=200, details={'user_id': user.id})
    return True


def _render_login_otp(status_code=200):
    token = secrets.token_urlsafe(32)
    session['login_otp_form_token'] = token
    session['login_otp_form_token_at'] = datetime.utcnow().isoformat()
    response = make_response(render_template(
        'auth/login_otp.html',
        login_otp_form_token=token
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


def _validate_login_otp_form_token():
    sent = request.form.get('login_otp_form_token', '')
    expected = session.pop('login_otp_form_token', '')
    issued_raw = session.pop('login_otp_form_token_at', '')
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
        email = normalize_email(request.form.get('email'))
        password = request.form.get('password') or ''
        username_norm = email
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
            log_activity(action='auth.login_rate_limited', status_code=429, details={'email': email})
            return _render_login(429)

        if not _verify_recaptcha(recaptcha_token, ip):
            flash('CAPTCHA verification failed. Please try again.', 'warning')
            log_activity(action='auth.login_captcha_failed', status_code=400, details={'email': email})
            return _render_login(400)

        if not is_valid_email(email):
            flash('Please enter a valid email address.', 'danger')
            log_activity(action='auth.login_failed', status_code=400, details={'email': email})
            return _render_login(400)
        
        # Check if user exists in DB
        user = User.query.filter_by(email=email).first()
        
        # Timing-safe-ish check path: always run a hash verify cost even when user doesn't exist.
        hash_to_check = (user.password_hash if (user and user.password_hash) else _DUMMY_PASSWORD_HASH)
        password_ok = check_password_hash(hash_to_check, password)
        if user and password_ok:
            if not bool(getattr(user, 'account_active', True)):
                flash('Your account is deactivated. Please contact an administrator.', 'warning')
                log_activity(action='auth.login_inactive_user', status_code=403, details={'user_id': user.id, 'email': email})
                return _render_login(403)
            if not user.email:
                flash('This account has no email assigned. Contact your administrator.', 'danger')
                log_activity(action='auth.login_missing_email', status_code=400, details={'user_id': user.id})
                return _render_login(400)

            _login_attempts.pop(key_combo, None)
            _login_attempts.pop(key_ip, None)
            if key_user:
                _login_attempts.pop(key_user, None)
            _db_clear_attempts(ip, username_norm)
            if not (user.password_hash or '').startswith('scrypt:'):
                # Seamless hash upgrade for legacy accounts after successful login.
                user.password_hash = generate_password_hash(password, method='scrypt')
                db.session.commit()
            # If they tried to access a restricted page (e.g. /control), redirect them there after OTP login
            next_page = request.args.get('next')
            
            # Security check: Ensure 'next' is a local in-app path only.
            if not _is_safe_next_path(next_page):
                next_page = url_for('main.dashboard')
            if _user_requires_otp(user):
                if not _start_otp_login_flow(user, next_page, 'auth.login_password_ok'):
                    return _render_login(503)
                return redirect(url_for('auth.login_otp'))
            return _complete_login_without_otp(user, next_page, 'auth.login_password_ok')
        else:
            _login_attempts.setdefault(key_combo, []).append(now)
            _login_attempts.setdefault(key_ip, []).append(now)
            if key_user:
                _login_attempts.setdefault(key_user, []).append(now)
            _db_record_attempt(now, ip, username_norm)
            if not user:
                log_activity(action='auth.login_unregistered', status_code=401, details={'email': email})
                _flash_unregistered_email()
            else:
                log_activity(action='auth.login_failed', status_code=401, details={'email': email})
                flash('Invalid email or password', 'danger')
            
    return _render_login()


@auth_bp.route('/login/otp', methods=['GET', 'POST'])
def login_otp():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))

    pending_user_id = session.get('pending_login_user_id')
    if not _otp_enabled():
        if pending_user_id:
            user = User.query.get(pending_user_id)
            if user and bool(getattr(user, 'account_active', True)):
                return _complete_login_without_otp(user, session.get('pending_login_next'), 'auth.login_otp_disabled')
        session.pop('pending_login_user_id', None)
        session.pop('pending_login_next', None)
        return redirect(url_for('auth.login'))

    if not pending_user_id:
        flash('Start login first.', 'warning')
        return redirect(url_for('auth.login'))

    user = User.query.get(pending_user_id)
    if not user:
        session.pop('pending_login_user_id', None)
        session.pop('pending_login_next', None)
        flash('Session expired. Please login again.', 'warning')
        return redirect(url_for('auth.login'))
    if not bool(getattr(user, 'account_active', True)):
        session.pop('pending_login_user_id', None)
        session.pop('pending_login_next', None)
        flash('Your account has been deactivated. Please contact an administrator.', 'warning')
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        if not _validate_login_otp_form_token():
            flash('Security validation failed. Please try again.', 'warning')
            return _render_login_otp(400)

        action = (request.form.get('action') or 'verify').strip().lower()
        ip = (request.remote_addr or '').strip() or 'unknown'

        def _complete_login():
            next_page = session.pop('pending_login_next', None)
            session.pop('pending_login_user_id', None)
            _login_user_with_fresh_session(user)
            log_activity(action='auth.login_success', status_code=200, user=user)
            if not _is_safe_next_path(next_page):
                next_page = url_for('main.dashboard')
            return redirect(next_page)

        if action == 'resend':
            allowed, message = check_otp_resend_rate_limit(ip, user.id, 'login_resend')
            if not allowed:
                record_otp_attempt(ip, user.id, 'login_resend', success=False)
                flash(message, 'warning')
                log_activity(action='auth.login_otp_resend_rate_limited', status_code=429, details={'user_id': user.id})
                return _render_login_otp(429)

            otp_code, _ = issue_otp_challenge(user.id, 'login')
            sent = send_templated_email(
                user.email,
                'otp_login',
                {
                    'username': user.username,
                    'otp_code': otp_code,
                    'ttl_minutes': current_app.config.get("OTP_CODE_TTL_MINUTES", 10),
                },
                fallback_subject='SignageOS Login OTP',
                fallback_text=f'Your SignageOS login code is: {otp_code}\n\nThis code expires in {current_app.config.get("OTP_CODE_TTL_MINUTES", 10)} minutes.'
            )
            if not sent:
                record_otp_attempt(ip, user.id, 'login_resend', success=False)
                if current_app.config.get('ENV') != 'production':
                    flash(f'DEV OTP: {otp_code}', 'warning')
                else:
                    flash('Unable to resend OTP right now.', 'danger')
                    log_activity(action='auth.login_otp_resend_failed', status_code=503, details={'user_id': user.id})
                    return _render_login_otp(503)
            record_otp_attempt(ip, user.id, 'login_resend', success=True)
            flash('OTP resent to your email.', 'info')
            log_activity(action='auth.login_otp_resent', status_code=200, details={'user_id': user.id})
            return _render_login_otp()

        allowed, message = check_otp_verify_rate_limit(ip, user.id, 'login_verify')
        if not allowed:
            record_otp_attempt(ip, user.id, 'login_verify', success=False)
            flash(message, 'danger')
            log_activity(action='auth.login_otp_rate_limited', status_code=429, details={'user_id': user.id})
            return _render_login_otp(429)

        otp_or_backup = (request.form.get('otp_code') or '').strip()
        ok, message, _challenge = verify_otp_challenge(user.id, 'login', otp_or_backup)
        if not ok:
            if verify_backup_code(user.id, otp_or_backup):
                record_otp_attempt(ip, user.id, 'login_verify', success=True)
                log_activity(action='auth.login_backup_code_success', status_code=200, details={'user_id': user.id})
                flash('Backup code accepted. Signed in successfully.', 'success')
                return _complete_login()

            record_otp_attempt(ip, user.id, 'login_verify', success=False)
            flash(message if otp_or_backup.isdigit() else 'Invalid OTP code.', 'danger')
            log_activity(action='auth.login_otp_failed', status_code=401, details={'user_id': user.id})
            return _render_login_otp(401)

        record_otp_attempt(ip, user.id, 'login_verify', success=True)
        return _complete_login()

    return _render_login_otp()


@auth_bp.route('/login/google')
def login_google():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    if not _oauth_login_enabled('google'):
        return redirect(url_for('auth.login'))

    client = _ensure_oauth_client('google')
    if not client:
        flash('Google sign-in is unavailable right now.', 'danger')
        return redirect(url_for('auth.login'))

    next_page = request.args.get('next')
    if not _is_safe_next_path(next_page):
        next_page = url_for('main.dashboard')
    session['oauth_login_next'] = next_page
    nonce = secrets.token_urlsafe(24)
    session['oauth_google_nonce'] = nonce
    redirect_uri = url_for('auth.login_google_callback', _external=True)
    return client.authorize_redirect(redirect_uri, nonce=nonce, prompt='select_account')


@auth_bp.route('/auth/google/callback')
def login_google_callback():
    if not _oauth_login_enabled('google'):
        return redirect(url_for('auth.login'))

    client = _ensure_oauth_client('google')
    if not client:
        flash('Google sign-in is unavailable right now.', 'danger')
        return redirect(url_for('auth.login'))

    try:
        token = client.authorize_access_token()
    except Exception:
        current_app.logger.exception('Google OAuth token exchange failed')
        flash('Google sign-in failed. Please try again.', 'danger')
        return redirect(url_for('auth.login'))

    nonce = session.pop('oauth_google_nonce', None)
    profile = token.get('userinfo') if isinstance(token, dict) else None
    if not profile:
        try:
            profile = client.parse_id_token(token, nonce=nonce)
        except Exception:
            profile = None

    email = normalize_email((profile or {}).get('email'))
    if not email or not is_valid_email(email):
        flash('Google account did not return a valid email.', 'danger')
        return redirect(url_for('auth.login'))

    if not bool((profile or {}).get('email_verified', True)):
        flash('Please verify your Google account email and try again.', 'warning')
        return redirect(url_for('auth.login'))

    user = User.query.filter_by(email=email).first()
    if not user:
        _flash_unregistered_email()
        log_activity(action='auth.login_google_unregistered', status_code=403, details={'email': email})
        return redirect(url_for('auth.login'))
    if not bool(getattr(user, 'account_active', True)):
        flash('Your account is deactivated. Please contact an administrator.', 'warning')
        log_activity(action='auth.login_google_inactive_user', status_code=403, details={'user_id': user.id, 'email': email})
        return redirect(url_for('auth.login'))
    _sync_user_names_from_oauth_profile(user, profile, 'google')

    next_page = session.pop('oauth_login_next', None)
    if not _is_safe_next_path(next_page):
        next_page = url_for('main.dashboard')
    if _user_requires_otp(user):
        if not _start_otp_login_flow(user, next_page, 'auth.login_google_ok'):
            return _render_login(503)
        return redirect(url_for('auth.login_otp'))
    return _complete_login_without_otp(user, next_page, 'auth.login_google_ok')


@auth_bp.route('/login/google/callback')
def login_google_callback_legacy():
    return redirect(url_for('auth.login_google_callback', **request.args), code=302)


@auth_bp.route('/login/microsoft')
def login_microsoft():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    if not _oauth_login_enabled('microsoft'):
        return redirect(url_for('auth.login'))

    client = _ensure_oauth_client('microsoft')
    if not client:
        flash('Microsoft sign-in is unavailable right now.', 'danger')
        return redirect(url_for('auth.login'))

    next_page = request.args.get('next')
    if not _is_safe_next_path(next_page):
        next_page = url_for('main.dashboard')
    session['oauth_login_next'] = next_page
    nonce = secrets.token_urlsafe(24)
    session['oauth_microsoft_nonce'] = nonce
    redirect_uri = url_for('auth.login_microsoft_callback', _external=True)
    return client.authorize_redirect(redirect_uri, nonce=nonce, prompt='select_account')


@auth_bp.route('/auth/microsoft/callback')
def login_microsoft_callback():
    if not _oauth_login_enabled('microsoft'):
        return redirect(url_for('auth.login'))

    client = _ensure_oauth_client('microsoft')
    if not client:
        flash('Microsoft sign-in is unavailable right now.', 'danger')
        return redirect(url_for('auth.login'))

    try:
        token = client.authorize_access_token()
    except Exception:
        current_app.logger.exception('Microsoft OAuth token exchange failed')
        flash('Microsoft sign-in failed. Please try again.', 'danger')
        return redirect(url_for('auth.login'))

    nonce = session.pop('oauth_microsoft_nonce', None)
    profile = token.get('userinfo') if isinstance(token, dict) else None
    if not profile:
        try:
            profile = client.parse_id_token(token, nonce=nonce)
        except Exception:
            profile = None

    raw_email = (
        (profile or {}).get('email') or
        (profile or {}).get('preferred_username') or
        (profile or {}).get('upn') or
        ''
    )
    email = normalize_email(raw_email)
    if not email or not is_valid_email(email):
        flash('Microsoft account did not return a valid email.', 'danger')
        return redirect(url_for('auth.login'))

    user = User.query.filter_by(email=email).first()
    if not user:
        _flash_unregistered_email()
        log_activity(action='auth.login_microsoft_unregistered', status_code=403, details={'email': email})
        return redirect(url_for('auth.login'))
    if not bool(getattr(user, 'account_active', True)):
        flash('Your account is deactivated. Please contact an administrator.', 'warning')
        log_activity(action='auth.login_microsoft_inactive_user', status_code=403, details={'user_id': user.id, 'email': email})
        return redirect(url_for('auth.login'))
    _sync_user_names_from_oauth_profile(user, profile, 'microsoft')

    next_page = session.pop('oauth_login_next', None)
    if not _is_safe_next_path(next_page):
        next_page = url_for('main.dashboard')
    if _user_requires_otp(user):
        if not _start_otp_login_flow(user, next_page, 'auth.login_microsoft_ok'):
            return _render_login(503)
        return redirect(url_for('auth.login_otp'))
    return _complete_login_without_otp(user, next_page, 'auth.login_microsoft_ok')


@auth_bp.route('/login/microsoft/callback')
def login_microsoft_callback_legacy():
    return redirect(url_for('auth.login_microsoft_callback', **request.args), code=302)

@auth_bp.route('/logout')
@login_required
def logout():
    log_activity(action='auth.logout', status_code=200, user=current_user)
    logout_user()
    # Redirect to the public landing page (/) instead of login
    return redirect(url_for('main.index'))
