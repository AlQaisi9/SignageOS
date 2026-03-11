_worker_app = None


def _get_worker_app():
    global _worker_app
    if _worker_app is None:
        from app import create_app
        _worker_app = create_app()
    return _worker_app


def send_app_notification_email(payload):
    app = _get_worker_app()
    with app.app_context():
        from app.security import send_templated_email

        to_email = (payload or {}).get('to_email') or ''
        title = (payload or {}).get('title') or 'SignageOS Notification'
        message = (payload or {}).get('message') or ''
        username = (payload or {}).get('username') or ''
        action_url = (payload or {}).get('action_url') or ''

        sent = send_templated_email(
            to_email,
            'app_notification',
            {
                'username': username,
                'title': title,
                'message': message,
                'action_url': action_url,
            },
            fallback_subject=title,
            fallback_text=f"{title}\n\n{message}\n\n{action_url}".strip()
        )
        if not sent:
            raise RuntimeError(f"Failed to send app notification email to {to_email}")
