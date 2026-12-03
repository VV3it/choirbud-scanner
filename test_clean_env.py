"""homr runs in a separate process made of other people's code: it must never be handed the database key."""
import os
import unittest
from unittest import mock

from choir_omr.homr_runner import clean_env


class CleanEnv(unittest.TestCase):
    def test_database_settings_and_tokens_are_not_passed_on(self):
        fake = {"SUPABASE_URL": "u", "SUPABASE_SERVICE_ROLE_KEY": "k", "supabase_anon": "a", "ANTHROPIC_API_KEY": "x",
                "GITHUB_TOKEN": "t", "ACTIONS_RUNTIME_TOKEN": "r", "PATH": "/bin", "HOMR_SRC": "/s"}
        with mock.patch.dict(os.environ, fake, clear=True):
            env = clean_env(PYTHONPATH="/p")
        self.assertEqual(env, {"PATH": "/bin", "HOMR_SRC": "/s", "PYTHONPATH": "/p"})

    def test_the_real_environment_is_left_alone(self):
        with mock.patch.dict(os.environ, {"SUPABASE_SERVICE_ROLE_KEY": "k"}, clear=True):
            clean_env()
            self.assertEqual(os.environ["SUPABASE_SERVICE_ROLE_KEY"], "k")


if __name__ == "__main__":
    unittest.main()
