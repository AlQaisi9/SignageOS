from datetime import datetime
from threading import Thread

from flask import current_app

from app import db
from app.models import Notification, NotificationPreference, User
from app.queue import get_queue, queue_is_available
from app.security import is_valid_email, send_templated_email


NOTIFICATION_CATEGORIES = [
    {
        'key': 'moderation_queue',
        'label': 'Approval Requests',
        'description': 'When content is waiting for your approval.',
        'default_channel': 'in_app',
    },
    {
        'key': 'moderation_updates',
        'label': 'Approval Outcomes',
        'description': 'When your content is approved or rejected by admins.',
        'default_channel': 'both',
    },
    {
        'key': 'security',
        'label': 'Account & Security',
        'description': 'Critical account actions and security alerts.',
        'default_channel': 'both',
    },
    {
        'key': 'system',
        'label': 'System',
        'description': 'Important platform updates and service notices.',
        'default_channel': 'in_app',
    },
]

CHANNEL_VALUES = {'in_app', 'email', 'both', 'off'}
DEFAULT_CHANNEL_BY_CATEGORY = {item['key']: item['default_channel'] for item in NOTIFICATION_CATEGORIES}


def _channel_flags(value):
    channel = (value or '').strip().lower()
    if channel == 'in_app':
        return True, False
    if channel == 'email':
        return False, True
    if channel == 'both':
        return True, True
    return False, False


def _dispatch_email_jobs_async(jobs):
    if not jobs:
        return

    if queue_is_available():
        queue = get_queue()
        if queue is not None:
            retry_max = int(current_app.config.get('NOTIFICATION_QUEUE_RETRY_MAX', 3) or 3)
            timeout = int(current_app.config.get('NOTIFICATION_QUEUE_JOB_TIMEOUT', 300) or 300)
            intervals_raw = current_app.config.get('NOTIFICATION_QUEUE_RETRY_INTERVALS') or []
            retry_intervals = []
            for value in intervals_raw:
                try:
                    retry_intervals.append(max(1, int(str(value).strip())))
                except (TypeError, ValueError):
                    continue
            try:
                from rq import Retry
                retry_obj = Retry(max=retry_max, interval=(retry_intervals or [30, 120, 300]))
            except Exception:
                retry_obj = None

            for job in jobs:
                kwargs = {
                    'job_timeout': timeout,
                }
                if retry_obj is not None:
                    kwargs['retry'] = retry_obj
                queue.enqueue('app.notification_jobs.send_app_notification_email', job, **kwargs)
            return

    app_obj = current_app._get_current_object()

    def _worker():
        with app_obj.app_context():
            for job in jobs:
                send_templated_email(
                    job['to_email'],
                    'app_notification',
                    {
                        'username': job.get('username') or '',
                        'title': job.get('title') or '',
                        'message': job.get('message') or '',
                        'action_url': job.get('action_url') or '',
                    },
                    fallback_subject=job.get('title') or 'SignageOS Notification',
                    fallback_text=f"{job.get('title') or 'Notification'}\n\n{job.get('message') or ''}\n\n{job.get('action_url') or ''}".strip()
                )

    thread = Thread(target=_worker, daemon=True)
    thread.start()


def get_notification_settings_for_user(user_id):
    rows = NotificationPreference.query.filter_by(user_id=user_id).all()
    existing = {row.category: row.channel for row in rows}
    result = []
    for category in NOTIFICATION_CATEGORIES:
        result.append({
            'key': category['key'],
            'label': category['label'],
            'description': category['description'],
            'channel': existing.get(category['key'], category['default_channel']),
            'default_channel': category['default_channel'],
        })
    return result


def update_notification_settings(user_id, updates):
    cleaned = {}
    for category in NOTIFICATION_CATEGORIES:
        key = category['key']
        value = (updates.get(key) or '').strip().lower()
        if value in CHANNEL_VALUES:
            cleaned[key] = value

    if not cleaned:
        return False

    existing = {
        row.category: row
        for row in NotificationPreference.query.filter(
            NotificationPreference.user_id == user_id,
            NotificationPreference.category.in_(list(cleaned.keys()))
        ).all()
    }

    for category, channel in cleaned.items():
        row = existing.get(category)
        if row:
            row.channel = channel
            row.updated_at = datetime.utcnow()
        else:
            db.session.add(NotificationPreference(
                user_id=user_id,
                category=category,
                channel=channel,
            ))

    db.session.commit()
    return True


def dispatch_notifications(
    recipient_ids,
    category,
    event_key,
    title,
    message,
    actor_id=None,
    action_url=None,
    payload_json=None,
):
    recipient_ids = sorted({int(uid) for uid in (recipient_ids or []) if uid})
    if not recipient_ids:
        return 0

    default_channel = DEFAULT_CHANNEL_BY_CATEGORY.get(category, 'both')
    users = User.query.filter(User.id.in_(recipient_ids)).all()
    if not users:
        return 0

    pref_rows = NotificationPreference.query.filter(
        NotificationPreference.user_id.in_(recipient_ids),
        NotificationPreference.category == category
    ).all()
    pref_map = {row.user_id: (row.channel or default_channel) for row in pref_rows}

    now = datetime.utcnow()
    notification_rows = []
    email_jobs = []

    for user in users:
        channel = pref_map.get(user.id, default_channel)
        send_in_app, send_email = _channel_flags(channel)
        if send_in_app:
            notification_rows.append({
                'recipient_id': user.id,
                'actor_id': actor_id,
                'category': category,
                'event_key': event_key,
                'title': title,
                'message': message,
                'action_url': action_url,
                'payload_json': payload_json,
                'read_at': None,
                'created_at': now,
            })
        if send_email and user.email and is_valid_email(user.email):
            email_jobs.append({
                'to_email': user.email,
                'username': user.username,
                'title': title,
                'message': message,
                'action_url': action_url,
            })

    inserted = 0
    if notification_rows:
        db.session.bulk_insert_mappings(Notification, notification_rows)
        db.session.commit()
        inserted = len(notification_rows)

    _dispatch_email_jobs_async(email_jobs)
    return inserted
