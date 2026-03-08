from datetime import datetime
from flask import request
from flask_login import current_user

SENSITIVE_KEYS = {
    'password', 'password_hash', 'secret', 'token', 'csrf', '_csrf_token',
    'r2_secret_key', 'access_key', 'api_key'
}


def _safe_value(value):
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [_safe_value(v) for v in value[:50]]
    if isinstance(value, dict):
        return _sanitize_dict(value)
    return str(value)[:500]


def _sanitize_dict(payload):
    clean = {}
    for key, value in (payload or {}).items():
        lower_key = str(key).lower()
        if any(s in lower_key for s in SENSITIVE_KEYS):
            clean[key] = '***'
        else:
            clean[key] = _safe_value(value)
    return clean


def _request_details():
    details = {}
    if request.args:
        details['query'] = _sanitize_dict(request.args.to_dict(flat=True))
    if request.form:
        details['form'] = _sanitize_dict(request.form.to_dict(flat=True))
    payload = request.get_json(silent=True)
    if isinstance(payload, dict):
        details['json'] = _sanitize_dict(payload)
    elif isinstance(payload, list):
        details['json_count'] = len(payload)
    return details or None


def log_activity(action='request', status_code=None, details=None, user=None):
    from app import db
    from app.models import ActivityLog

    actor = user
    if actor is None and current_user.is_authenticated:
        actor = current_user

    ip = request.headers.get('X-Forwarded-For', request.remote_addr or '')
    ip = ip.split(',')[0].strip() if ip else None

    user_agent = (request.user_agent.string or '')[:255]
    payload = details if details is not None else _request_details()

    row = ActivityLog(
        user_id=actor.id if actor else None,
        username=actor.username if actor else None,
        role=actor.role if actor else None,
        department_id=actor.department_id if actor else None,
        action=action,
        method=request.method,
        endpoint=request.endpoint,
        path=(request.path or '')[:300],
        status_code=status_code,
        ip_address=ip,
        user_agent=user_agent,
        details_json=payload,
        created_at=datetime.utcnow()
    )
    try:
        db.session.add(row)
        db.session.commit()
    except Exception:
        db.session.rollback()
