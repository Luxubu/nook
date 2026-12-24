"""Tests never use the real ~/.nook: whichever test loads first, Nook's folder is a throwaway one."""
import atexit
import os
import shutil
import tempfile

_tmp = tempfile.mkdtemp(prefix="nook tests ")
os.environ["NOOK_DATA"] = os.path.join(_tmp, "data")
atexit.register(shutil.rmtree, _tmp, ignore_errors=True)
