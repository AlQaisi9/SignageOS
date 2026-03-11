from flask import current_app

try:
    from redis import Redis
except Exception:  # pragma: no cover
    Redis = None

try:
    from rq import Queue
except Exception:  # pragma: no cover
    Queue = None


def queue_is_available():
    if not current_app.config.get('NOTIFICATION_QUEUE_ENABLED'):
        return False
    return bool(
        current_app.config.get('REDIS_URL') and
        Redis is not None and
        Queue is not None
    )


def get_queue():
    if not queue_is_available():
        return None

    redis_url = current_app.config.get('REDIS_URL')
    queue_name = current_app.config.get('NOTIFICATION_QUEUE_NAME', 'notifications')
    try:
        connection = Redis.from_url(redis_url)
        connection.ping()
        return Queue(name=queue_name, connection=connection)
    except Exception:
        current_app.logger.exception('Notification queue connection failed')
        return None
