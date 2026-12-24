import fcntl
import sys

import uvicorn

from . import config

config.ensure_dirs()
lock = open(config.DATA / "lock", "w")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(f"Nook is already running with this data folder ({config.DATA}).")
from .server import app  # noqa: E402

uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning", timeout_graceful_shutdown=3)
