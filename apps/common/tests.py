import base64
import struct

from django.test import SimpleTestCase

from .hashers import check_password, make_password


class AspNetIdentityHasherTests(SimpleTestCase):
    def test_roundtrip(self):
        encoded = make_password("Secret123")
        self.assertTrue(check_password("Secret123", encoded))
        self.assertFalse(check_password("secret123", encoded))

    def test_format_matches_identity_v3(self):
        raw = base64.b64decode(make_password("x"))
        self.assertEqual(raw[0], 1)
        self.assertEqual(struct.unpack(">III", raw[1:13]), (2, 100_000, 16))
        self.assertEqual(len(raw), 61)

    def test_garbage_is_rejected(self):
        self.assertFalse(check_password("x", "not-base64!!"))
        self.assertFalse(check_password("x", ""))
