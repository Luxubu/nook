"""Serves one static site on localhost. Run by Nook as its own process."""
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class Handler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        full = os.path.realpath(super().translate_path(path))
        root = os.path.realpath(self.directory)
        # Links in the repo must not expose other files on this Mac.
        return full if full == root or full.startswith(root + os.sep) else os.path.join(root, ".nook-not-found")

    def list_directory(self, path):
        self.send_error(404, "Not found")

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


if __name__ == "__main__":
    folder, port = sys.argv[1], int(sys.argv[2])
    ThreadingHTTPServer(("127.0.0.1", port), lambda *a, **k: Handler(*a, directory=folder, **k)).serve_forever()
