import fcntl
import os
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


fullbackup.restart = restart
server.run()
if again:
    lock.close()
    os.execv(sys.executable, [sys.executable, "-m", "nookd"])
