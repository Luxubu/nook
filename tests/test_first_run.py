"""What a new user can run into: Docker that is closed, a Mac without IPv6, and faults in Nook itself."""
import asyncio
import contextlib
import io
import json
import socket
import unittest
from unittest import mock

from starlette.requests import Request

from nookd import config, db, deploy, folders, gitops, runner, server


def ask(name):
    """The answer of one of the server's own routes: (status, what it says)."""
    route = next(r for r in server.ROUTES if r.name == name)
    out = asyncio.run(route.endpoint(Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b"", "path_params": {}})))
    return out.status_code, json.loads(out.body)


class LeavingHalfway(unittest.TestCase):
    def test_a_browser_that_leaves_is_no_fault(self):
        """Nothing is done with half a request, and it isn't an error in Nook's log."""
        async def gone():
            return {"type": "http.disconnect"}
        route = next(r for r in server.ROUTES if "PUT" in r.methods)
        ask = Request({"type": "http", "method": "PUT", "path": "/", "headers": [], "query_string": b"", "path_params": {}}, gone)
        self.assertEqual(asyncio.run(route.endpoint(ask)).status_code, 400)


class FirstRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config.ensure_dirs()
        db.init()

    def setUp(self):
        server._docker.update(at=0, ok=True)

    def docker(self, on):
        return mock.patch.object(deploy, "docker", return_value=(0 if on else 1, ""))

    def test_the_example_waits_for_docker(self):
        with mock.patch.object(runner, "pushed") as pushed:
            with self.docker(True):
                self.assertTrue(server.docker_on())
            with self.docker(False), self.assertRaisesRegex(server.ApiError, "needs Docker") as no:     # even if it was running a moment ago
                server.create_repo({"name": "hello", "start": "example"})
            self.assertEqual(no.exception.status, 409)
            self.assertIsNone(db.one("SELECT id FROM repos WHERE name='hello'"))
            self.assertFalse(gitops.path("hello").exists())
            pushed.assert_not_called()
            with self.docker(False):
                server.create_repo({"name": "plain", "start": "empty"})      # the others don't need it
            with self.docker(True):
                server.create_repo({"name": "hello", "start": "example"})
            pushed.assert_called_once()

    def test_docker_is_soon_seen_to_start(self):
        with mock.patch.object(server.time, "time") as clock:
            clock.return_value = 1000
            with self.docker(False):
                self.assertFalse(server.docker_on())
            with self.docker(True):
                clock.return_value = 1001
                self.assertFalse(server.docker_on())
                clock.return_value = 1003
                self.assertTrue(server.docker_on())
            with self.docker(False) as asked:
                clock.return_value = 1008
                self.assertTrue(server.docker_on())
                asked.assert_not_called()

    def test_opening_docker(self):
        with mock.patch.object(folders, "_run_open") as run:
            server.open_docker()
            run.assert_called_once_with(["-a", "Docker"])
            run.side_effect = folders.FolderError("Unable to find application named 'Docker'")
            with self.assertRaisesRegex(server.ApiError, "docker.com"):
                server.open_docker()

    def test_without_ipv6(self):
        real = socket.socket

        def only_ipv4(family=socket.AF_INET, *a, **k):
            if family == socket.AF_INET6:
                raise OSError(97, "Address family not supported by protocol")
            return real(family, *a, **k)
        with real(socket.AF_INET, socket.SOCK_STREAM) as s, mock.patch.object(deploy.socket, "socket", only_ipv4):
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            self.assertFalse(deploy.port_busy(port))
            s.listen()
            self.assertTrue(deploy.port_busy(port))

    def test_a_fault_in_nook_says_what_it_was(self):
        for fault, says in ((OSError(28, "No space left on device"), "No space left on device"), (KeyError(), "KeyError")):
            with mock.patch.object(server.attention, "info", side_effect=fault), contextlib.redirect_stderr(io.StringIO()) as log:
                status, out = ask("what_needs_you")
            self.assertEqual(status, 500)
            self.assertIn("Something went wrong in Nook", out["error"])
            self.assertIn(says, out["error"])
            self.assertIn("Traceback", log.getvalue())      # the rest is for the log


if __name__ == "__main__":
    unittest.main()
