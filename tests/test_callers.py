"""Who opened a connection: a container, or a program on this Mac."""
import os
import shutil
import socket
import subprocess
import sys
import unittest
from unittest import mock

from nookd import callers

HAS_DOCKER = shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


@unittest.skipUnless(sys.platform == "darwin", "Only for macOS")
class Callers(unittest.TestCase):
    def setUp(self):
        callers._engine.update(at=0, homes=frozenset())
        self.addCleanup(callers._engine.update, at=0, homes=frozenset())
        self.server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.server.close)
        self.port = self.server.getsockname()[1]

    def asked_by(self, path, engine=()):
        """The answer if the connection belongs to the program with this path."""
        with mock.patch.object(callers, "_lsof", return_value=[(1, "127.0.0.1:4600->127.0.0.1:5"), (2, "127.0.0.1:5->127.0.0.1:4600")]), \
                mock.patch.object(callers, "_path", {1: "/usr/bin/python3", 2: path}.get), \
                mock.patch.object(callers, "engine", return_value=frozenset(engine)):
            return callers.from_container(5)

    def test_docker_apps(self):
        for path in ("/Applications/Docker.app/Contents/MacOS/com.docker.backend",
                     "/Applications/OrbStack.app/Contents/Frameworks/OrbStack Helper.app/Contents/MacOS/OrbStack Helper",
                     "/opt/homebrew/Cellar/lima/2.0.0/bin/limactl", "/opt/homebrew/bin/colima", "/opt/homebrew/bin/qemu-system-aarch64",
                     "/opt/podman/bin/gvproxy", "/Applications/Rancher Desktop.app/Contents/Resources/resources/darwin/lima/bin/limactl"):
            self.assertIs(self.asked_by(path), True, path)

    def test_programs_on_this_mac(self):
        for path in ("/Applications/Safari.app/Contents/MacOS/Safari", "/usr/bin/curl", "/opt/homebrew/opt/git/libexec/git-core/git-remote-http",
                     "/Users/sam/docker/orbstack/.venv/bin/python"):     # a folder's name says nothing
            self.assertIs(self.asked_by(path, {"/Applications/Docker.app"}), False, path)

    def test_a_docker_app_nobody_heard_of(self):
        path = "/Applications/Whale.app/Contents/Helpers/net"
        self.assertIs(self.asked_by(path), False)
        self.assertIs(self.asked_by(path, {"/Applications/Whale.app"}), True)
        self.assertIs(self.asked_by("/opt/whale/bin/whaled", {"/opt/whale/bin/whaled"}), True)

    def test_no_telling(self):
        self.assertIsNone(self.asked_by(None))        # it closed in the meantime
        with mock.patch.object(callers.subprocess, "run", side_effect=subprocess.TimeoutExpired("lsof", 10)):
            self.assertIsNone(callers.from_container(5))

    def test_a_real_program(self):
        with socket.create_connection(("127.0.0.1", self.port)) as s:
            port = s.getsockname()[1]
            self.assertIs(callers.from_container(port), False)
        self.assertIsNone(callers.from_container(port))

    @unittest.skipUnless(HAS_DOCKER, "Docker isn't running")
    def test_a_real_container(self):
        code = f"import socket; s = socket.create_connection(('host.docker.internal', {self.port})); s.recv(1)"
        p = subprocess.Popen(["docker", "run", "--rm", "--name", f"nook-test-db-{os.environ.get('NOOK_TEST_PORT', '4700')}-callers", "python:3.13-alpine", "python", "-c", code])
        try:
            self.server.settimeout(120)
            conn, (_, port) = self.server.accept()
            with conn:
                self.assertIs(callers.from_container(port), True)
                with mock.patch.object(callers, "KNOWN", ()):      # only by what answers on Docker's socket
                    self.assertIs(callers.from_container(port), True)
                    with mock.patch.object(callers, "engine", return_value=frozenset()):
                        self.assertIs(callers.from_container(port), False)
        finally:
            p.wait(60)


if __name__ == "__main__":
    unittest.main()
