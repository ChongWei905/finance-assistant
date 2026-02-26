import unittest

from app.security.crypto import decrypt_secret, encrypt_secret, generate_master_key


class CryptoTests(unittest.TestCase):
    def test_encrypt_and_decrypt(self) -> None:
        key = generate_master_key()
        ciphertext = encrypt_secret("s3cr3t", key)
        plaintext = decrypt_secret(ciphertext, key)
        self.assertEqual(plaintext, "s3cr3t")


if __name__ == "__main__":
    unittest.main()

