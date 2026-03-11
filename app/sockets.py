from flask import request
from flask_socketio import emit, join_room
from flask_login import current_user
from app import socketio, db
from app.models import Screen
from app.utils import is_valid_screen_access_token
from datetime import datetime

# Track active socket connections per screen so one tab disconnect does not
# incorrectly mark a screen offline while another tab is still connected.
_sid_to_screen = {}
_screen_to_sids = {}


def _resolve_screen(identifier):
    if not identifier:
        return None
    screen = None
    if str(identifier).isdigit():
        screen = Screen.query.get(int(identifier))
    if not screen:
        screen = Screen.query.filter_by(slug=str(identifier)).first()
    return screen


def _can_manage_emergency():
    return current_user.is_authenticated and current_user.role in ['super_admin', 'dept_admin']

def _utc_iso(dt):
    if not dt:
        return None
    # `last_seen` is stored as UTC naive in DB; mark it explicitly as UTC for JS parsing.
    return f"{dt.isoformat()}Z"


@socketio.on('connect')
def handle_connect():
    if current_user.is_authenticated:
        join_room(f"user_{current_user.id}")
    print(f"Client connected: {request.sid}")


@socketio.on('screen_heartbeat')
def handle_heartbeat(data):
    """
    Received every 5 seconds from the Player.
    Updates the database to say 'I am alive'.
    """
    payload = data or {}
    identifier = payload.get('screen_id')
    screen = _resolve_screen(identifier)
    if not screen:
        return
    if not is_valid_screen_access_token(screen, payload.get('token')):
        return

    sid = request.sid
    prev_screen_id = _sid_to_screen.get(sid)
    if prev_screen_id and prev_screen_id != screen.id:
        prev_sids = _screen_to_sids.get(prev_screen_id)
        if prev_sids:
            prev_sids.discard(sid)
            if not prev_sids:
                _screen_to_sids.pop(prev_screen_id, None)

    _sid_to_screen[sid] = screen.id
    _screen_to_sids.setdefault(screen.id, set()).add(sid)

    screen.last_seen = datetime.utcnow()
    screen.status = 'online'

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return

    # Push live status updates to dashboard clients.
    emit(
        'screen_status_update',
        {
            'screen_id': screen.id,
            'last_seen': _utc_iso(screen.last_seen),
            'online': True,
        },
        broadcast=True,
    )

    # Join rooms for targeted events.
    join_room(f"screen_{screen.id}")
    join_room(f"screen_{screen.slug}")
    if screen.group_id:
        join_room(f"group_{screen.group_id}")


@socketio.on('disconnect')
def handle_disconnect():
    sid = request.sid
    screen_id = _sid_to_screen.pop(sid, None)
    if not screen_id:
        return

    sids = _screen_to_sids.get(screen_id)
    if sids:
        sids.discard(sid)
        if sids:
            return
        _screen_to_sids.pop(screen_id, None)

    screen = Screen.query.get(screen_id)
    if not screen:
        return

    screen.status = 'offline'
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return

    emit(
        'screen_status_update',
        {
            'screen_id': screen.id,
            'last_seen': _utc_iso(screen.last_seen),
            'online': False,
        },
        broadcast=True,
    )


@socketio.on('trigger_emergency')
def handle_emergency(data):
    """Broadcasts emergency alert to all connected screens immediately."""
    if not _can_manage_emergency():
        return
    data = data or {}
    message = data.get('message', 'EMERGENCY ALERT')
    print(f"EMERGENCY TRIGGERED: {message}")
    emit('emergency_broadcast', {'message': message, 'active': True}, broadcast=True)


@socketio.on('clear_emergency')
def clear_emergency():
    """Returns screens to normal programming."""
    if not _can_manage_emergency():
        return
    print("Emergency cleared")
    emit('emergency_broadcast', {'active': False}, broadcast=True)
