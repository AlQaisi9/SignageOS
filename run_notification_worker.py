from app import create_app
from app.queue import get_queue


def main():
    app = create_app()
    with app.app_context():
        queue = get_queue()
        if queue is None:
            raise RuntimeError('Notification queue unavailable. Check REDIS_URL and queue settings.')

        from rq import Connection, Worker
        with Connection(queue.connection):
            worker = Worker([queue.name])
            worker.work()


if __name__ == '__main__':
    main()
