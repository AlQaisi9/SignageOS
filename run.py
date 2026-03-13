# app/main.py

import socket
import logging
from dotenv import load_dotenv

load_dotenv(override=True)

from app import create_app, socketio

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def get_local_ipv4_addresses():
    addresses = set()
    hostname = socket.gethostname()

    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                addresses.add(ip)
    except socket.gaierror as exc:
        logger.warning("Failed to resolve local IP addresses: %s", exc)

    return sorted(addresses)

app = create_app()

if __name__ == "__main__":
    ips = get_local_ipv4_addresses()
    for ip in ips:
        logger.info("Server available at http://%s:3000", ip)

    socketio.run(app, host="0.0.0.0", port=3000, debug=False)
