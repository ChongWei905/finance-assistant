import unittest

from app.collector.password_ingestor import ingest_password_email, parse_password_subject


class PasswordIngestorTests(unittest.TestCase):
    def test_parse_password_subject(self) -> None:
        parsed = parse_password_subject("PWD|wechat|2026W09")
        self.assertEqual(parsed, ("wechat", "2026W09"))

    def test_parse_password_subject_with_alias_and_no_batch(self) -> None:
        parsed = parse_password_subject("PWD|微信支付")
        self.assertEqual(parsed, ("wechat", None))

    def test_parse_password_subject_with_cmb_alias(self) -> None:
        parsed = parse_password_subject("PWD|招商银行|20260227")
        self.assertEqual(parsed, ("cmb", "20260227"))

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

    def test_ingest_password_email_without_batch(self) -> None:
        payload = ingest_password_email(
            subject="PWD|支付宝",
            body="password=abc123",
        )
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload.platform, "alipay")
        self.assertIsNone(payload.batch_id)


if __name__ == "__main__":
    unittest.main()
