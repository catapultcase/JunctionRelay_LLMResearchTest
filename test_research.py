import os
import shlex
import subprocess
import unittest
import uuid
from unittest import mock

import research


def _stopped(argv, **kwargs):
    return subprocess.CompletedProcess(argv, 1, "", "stopped")


class ChatIdValidation(unittest.TestCase):
    def test_a_chat_id_that_is_not_a_uuid_is_refused_before_ssh(self):
        with mock.patch.dict(os.environ, {"OWUI_SSH": "user@host"}), \
             mock.patch.object(research.subprocess, "run") as run:
            with self.assertRaises(SystemExit):
                research.pull({}, "x", "a;id")
        run.assert_not_called()

    def test_a_uuid_is_canonicalised_before_it_is_quoted(self):
        chat_id = uuid.uuid4()
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv
            return _stopped(argv)

        with mock.patch.dict(os.environ, {"OWUI_SSH": "user@host"}), \
             mock.patch.object(research.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(SystemExit):
                research.pull({}, "x", str(chat_id).upper())
        self.assertEqual(seen["argv"][-1], shlex.quote(str(chat_id)))


class RemoteArgumentsAreQuoted(unittest.TestCase):
    def _after_exec(self, argv):
        return argv[argv.index("exec") + 2:]

    def test_pull_quotes_the_container_and_chat_id(self):
        chat_id = str(uuid.uuid4())
        container = "open-webui; touch /tmp/pwned"
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv
            return _stopped(argv)

        with mock.patch.dict(os.environ, {"OWUI_SSH": "user@host"}), \
             mock.patch.object(research, "CONTAINER", container), \
             mock.patch.object(research.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(SystemExit):
                research.pull({}, "x", chat_id)
        remote = self._after_exec(seen["argv"])
        self.assertEqual(remote[0], shlex.quote(container))
        self.assertEqual(remote[-1], shlex.quote(chat_id))

    def test_prefix_lookup_quotes_the_container(self):
        container = "open-webui$(id)"
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv
            return _stopped(argv)

        with mock.patch.dict(os.environ, {"OWUI_SSH": "user@host"}), \
             mock.patch.object(research, "CONTAINER", container), \
             mock.patch.object(research.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(SystemExit):
                research.strip_prefix("model", prefixes=None)
        remote = self._after_exec(seen["argv"])
        self.assertEqual(remote[0], shlex.quote(container))


if __name__ == "__main__":
    unittest.main()
