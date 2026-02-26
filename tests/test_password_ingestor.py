import unittest

from app.collector.password_ingestor import ingest_password_email, parse_password_subject


class PasswordIngestorTests(unittest.TestCase):
    def test_parse_password_subject(self) -> None:
        parsed = parse_password_subject("PWD|wechat|2026W09")
        self.assertEqual(parsed, ("wechat", "2026W09"))

    def test_ingest_password_email(self) -> None:
        payload = ingest_password_email(
            subject="PWD|alipay|2026W08",
            body="password=abc123\nfile_sha256=deadbeef",
        )
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload.platform, "alipay")
        self.assertEqual(payload.batch_id, "2026W08")
        self.assertEqual(payload.password, "abc123")
        self.assertEqual(payload.file_sha256, "deadbeef")


if __name__ == "__main__":
    unittest.main()
