"""
RQMS v2 - Radiology Queue Management and Patient Notification System
St. Paul Hospital | Python Flask + MySQL (XAMPP) + HTML/CSS/JavaScript

Start:  python app.py
"""

import socket

from config import Config
from rqms import create_app

app = create_app()


def _lan_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    print("RQMS v2 is running.")
    print("  This PC:          http://127.0.0.1:{}".format(Config.PORT))
    print("  Other PCs on LAN: http://{}:{}  (display monitor: /display)".format(_lan_address(), Config.PORT))
    print("  SMS mode: {}   |   Press Ctrl+C to stop.".format(Config.SMS_MODE))
    try:
        from waitress import serve
    except ImportError:
        print("Note: install Waitress (pip install waitress) for a production-grade server.")
        app.run(host=Config.HOST, port=Config.PORT, debug=False, threaded=True, use_reloader=False)
    else:
        serve(app, host=Config.HOST, port=Config.PORT, threads=Config.THREADS)
