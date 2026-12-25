"""Listing containers while others come and go. Docker's answers are made up here."""
import json
import unittest
from unittest import mock

from nookd import databases


class Vanishing(unittest.TestCase):
    def look(self, gone, error="error: no such object: "):
        def run(args, *_, **__):
            if args[0] == "ps":
                return b"a b c"
            if gone & set(args[1:]):
                raise databases.DatabaseError(f"Docker didn't answer. {error}{sorted(gone)[0]}")
            return json.dumps([{"Id": i} for i in args[1:]]).encode()
        with mock.patch.object(databases, "_run", run):
            return [c["Id"] for c in databases._inspect()]

    def test_one_that_went_away_does_not_hide_the_others(self):
        self.assertEqual(self.look(set()), ["a", "b", "c"])
        self.assertEqual(self.look({"b"}), ["a", "c"])

    def test_docker_being_off_is_still_an_error(self):
        with self.assertRaises(databases.DatabaseError):
            self.look({"b"}, "Cannot connect to the Docker daemon ")
