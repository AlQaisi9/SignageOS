from flask import request
from flask_socketio import emit, join_room
from app import socketio, db
from app.models import Screen
from datetime import datetime

@socketio.on('connect')
def handle_connect():
    print(f"⚡ Client connected: {request.sid}")

@socketio.on('screen_heartbeat')
def handle_heartbeat(data):
    """
    Received every 5 seconds from the Player.
    Updates the database to say 'I am alive'.
    """
    identifier = data.get('screen_id') # This might be an Int ID (1) OR a Slug ("reception-tv")
    
    if identifier:
        screen = None
        
        # 1. Try to find by Integer ID (Legacy)
        if str(identifier).isdigit():
            screen = Screen.query.get(int(identifier))
            
        # 2. If not found or identifier is text, try to find by Slug (Modern)
        if not screen:
            screen = Screen.query.filter_by(slug=str(identifier)).first()

        if screen:
            screen.last_seen = datetime.utcnow()
            screen.status = 'online'
            
            # Commit the heartbeat
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
            
            # Join a room specific to this screen ID (Internal ID)
            join_room(f"screen_{screen.id}")
            
            # Also join room by Slug (for future proofing)
            join_room(f"screen_{screen.slug}")
            
            # If screen belongs to a group, join that group's room
            if screen.group_id:
                join_room(f"group_{screen.group_id}")

@socketio.on('trigger_emergency')
def handle_emergency(data):
    """Broadcasts RED ALERT to all connected screens immediately."""
    message = data.get('message', 'EMERGENCY ALERT')
    print(f"🚨 EMERGENCY TRIGGERED: {message}")
    emit('emergency_broadcast', {'message': message, 'active': True}, broadcast=True)

@socketio.on('clear_emergency')
def clear_emergency():
    """Returns screens to normal programming."""
    print("✅ Emergency Cleared")
    emit('emergency_broadcast', {'active': False}, broadcast=True)