import unittest
from unittest.mock import patch

from backend.catalogue.database import settings


class SettingsTests(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    def test_local(self):
        with patch("pathlib.Path.read_text", return_value="local") as read:
            self.assertEqual(settings("commerce_api")["host"], "db")
            read.assert_called_once()

    def test_cloud(self):
        with patch.dict(
            "os.environ",
            {
                "TWIGGY_DB_HOST": "ep-example.ap-southeast-1.aws.neon.tech",
                "TWIGGY_DB_READER_PASSWORD": "read-test",
                "TWIGGY_DB_COMMERCE_PASSWORD": "write-test",
            },
            clear=True,
        ):
            for role, password in (
                ("commerce_api", "write-test"),
                ("catalogue_reader", "read-test"),
            ):
                config = settings(role)
                self.assertEqual(config["password"], password)
                self.assertEqual(config["user"], role)
                self.assertEqual(config["sslmode"], "verify-full")
                self.assertEqual(config["sslrootcert"], "/etc/ssl/certs/ca-certificates.crt")
                self.assertEqual(config["channel_binding"], "require")
            with self.assertRaises(KeyError):
                settings("postgres")

    def test_invalid(self):
        for config in (
            {"RENDER": "true"},
            {"TWIGGY_DB_HOST": "ep-test.aws.neon.tech"},
            {
                "TWIGGY_DB_HOST": "ep-test.aws.neon.tech.example",
                "TWIGGY_DB_READER_PASSWORD": "x",
            },
        ):
            with (
                patch.dict("os.environ", config, clear=True),
                self.assertRaises(RuntimeError),
            ):
                settings("catalogue_reader")
