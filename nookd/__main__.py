import fcntl
import os
import socket
import sys

import uvicorn

from . import config

config.ensure_dirs()
lock = open(config.DATA / "lock", "w")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(f"Nook is already running with this data folder ({config.DATA}).")
from . import fullbackup  # noqa: E402

fullbackup.apply()    # a whole restore is put in place while nothing is using the data
config.ensure_dirs()
from .server import app  # noqa: E402

server, again = uvicorn.Server(uvicorn.Config(app, host=config.HOST, port=config.PORT, log_level="warning", timeout_graceful_shutdown=3)), []


def restart():
    again.append(True)
    server.should_exit = True


def listen(port):
    try:
        return socket.create_server((config.HOST, port))
    except OSError as e:
        return print(f"Nook can't use port {port}: {e.strerror}", file=sys.stderr)


fullbackup.restart = restart
main, phone = listen(config.PORT), listen(config.PHONE)
if not main:
    sys.exit(1)
server.run([s for s in (main, phone) if s])     # without the phone's port, all but the phone works
if again:
    lock.close()
    os.execv(sys.executable, [sys.executable, "-m", "nookd"])
