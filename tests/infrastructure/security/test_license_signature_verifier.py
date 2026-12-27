import base64
import hashlib
import logging
import secrets
import unittest
from unittest.mock import patch

from ost_visualizer.infrastructure.security import (
    license_signature_verifier as verifier_module,
)
from ost_visualizer.infrastructure.security.license_signature_verifier import (
    LicenseSignatureVerifier,
)

LOGGER_NAME = "tests.license_signature_verifier"
PAYLOAD = {
    "license_key": "LIC-throwaway",
    "expiry_date": "2030-01-01T00:00:00+00:00",
    "hwid": "v1:" + "A" * 64,
}
EXPONENT = 65537
KEY_BITS = 1024
_LONG_LENGTH_FLAG = 128
_SMALL_PRIMES = [
    number
    for number in range(3, 2000, 2)
    if all(number % divisor for divisor in range(3, int(number**0.5) + 1, 2))
]


def _is_prime(candidate):
    if any(candidate % prime == 0 for prime in _SMALL_PRIMES):
        return False
    odd, twos = candidate - 1, 0
    while odd % 2 == 0:
        odd, twos = odd // 2, twos + 1
    for _round in range(20):
        value = pow(secrets.randbelow(candidate - 3) + 2, odd, candidate)
        if value in (1, candidate - 1):
            continue
        for _step in range(twos - 1):
            value = value * value % candidate
            if value == candidate - 1:
                break
        else:
            return False
    return True


def _prime():
    bits = KEY_BITS // 2
    while True:
        candidate = secrets.randbits(bits - 4) | (12 << (bits - 4)) | 1
        if candidate % EXPONENT != 1 and _is_prime(candidate):
            return candidate


def _tlv(tag, content):
    length = len(content)
    size = (length.bit_length() + 7) // 8
    if length < _LONG_LENGTH_FLAG:
        return bytes([tag, length]) + content
    return (
        bytes([tag, _LONG_LENGTH_FLAG | size]) + length.to_bytes(size, "big") + content
    )


def _integer(value):
    return _tlv(2, value.to_bytes(value.bit_length() // 8 + 1, "big"))


def _with_long_length(der, size):
    content = der[3:]
    length = len(content).to_bytes(size, "big")
    return der[:1] + bytes([_LONG_LENGTH_FLAG | size]) + length + content


def _pem(der):
    text = base64.encodebytes(der).decode("ascii")
    return f"-----BEGIN KEY-----\n{text}-----END KEY-----\n"


def _xor(left, right):
    return bytes(a ^ b for a, b in zip(left, right, strict=True))


class ThrowawayKey:
    """RSA key pair made for one test run; signs with RSA-PSS and SHA-256."""

    RSA_OID = bytes.fromhex("2a864886f70d010101")

    def __init__(self):
        first, second = _prime(), _prime()
        self.modulus = first * second
        self._private = pow(EXPONENT, -1, (first - 1) * (second - 1))

    def pkcs1(self):
        return _tlv(0x30, _integer(self.modulus) + _integer(EXPONENT))

    def spki(self, oid=RSA_OID, parameters=b"\x05\x00", unused_bits=0, extra=b""):
        algorithm = _tlv(0x30, _tlv(6, oid) + parameters)
        key_bits = _tlv(3, bytes([unused_bits]) + self.pkcs1())
        return _tlv(0x30, algorithm + key_bits + extra)

    def sign(self, text, separator=b"\x01", trailer=b"\xbc", top_bit=0):
        size = KEY_BITS // 8
        salt = secrets.token_bytes(size - 32 - 2)
        message_hash = hashlib.sha256(text.encode()).digest()
        digest = hashlib.sha256(bytes(8) + message_hash + salt).digest()
        mask = b"".join(
            hashlib.sha256(digest + counter.to_bytes(4, "big")).digest()
            for counter in range(size // 32 + 1)
        )
        masked = bytearray(_xor(separator + salt, mask[: len(salt) + 1]))
        masked[0] = masked[0] & 0x7F | top_bit
        encoded = int.from_bytes(bytes(masked) + digest + trailer, "big")
        if encoded >= self.modulus:
            return self.sign(text, separator, trailer, top_bit)
        return pow(encoded, self._private, self.modulus).to_bytes(size, "big")


def _text(payload):
    return ":".join(payload[name] for name in ("license_key", "expiry_date", "hwid"))


def _encoded(signature):
    return base64.b64encode(signature).decode("ascii")


class LicenseSignatureVerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = ThrowawayKey()
        cls.signature = cls.key.sign(_text(PAYLOAD))

    def verifier(self, pem=None):
        return LicenseSignatureVerifier(
            _pem(self.key.spki()) if pem is None else pem,
            logging.getLogger(LOGGER_NAME),
        )

    def assert_refused(self, verifier, payload, signature):
        with self.assertLogs(LOGGER_NAME, "WARNING") as logs:
            self.assertIs(verifier.verify_license_payload(payload, signature), False)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("License signature verification", logs.output[0])
        self.assert_no_values(logs, signature)

    def assert_no_values(self, logs, signature=None):
        text = "\n".join(logs.output)
        for value in (*PAYLOAD.values(), signature, _encoded(self.signature)):
            if value:
                self.assertFalse(value in text, "a private value is in the log")

    def test_a_genuine_signature_is_accepted_with_both_public_key_formats(self):
        for name, der in (
            ("spki", self.key.spki()),
            ("spki without parameters", self.key.spki(parameters=b"")),
            ("pkcs1", self.key.pkcs1()),
            ("four length bytes", _with_long_length(self.key.pkcs1(), 4)),
        ):
            with self.subTest(name=name), self.assertNoLogs(LOGGER_NAME):
                self.assertIs(
                    self.verifier(_pem(der)).verify_license_payload(
                        PAYLOAD, _encoded(self.signature)
                    ),
                    True,
                )

    def test_the_built_in_public_key_is_used_without_another_one(self):
        with patch.object(
            verifier_module, "TRUSTED_LICENSE_PUBLIC_KEY_PEM", _pem(self.key.spki())
        ):
            verifier = LicenseSignatureVerifier(logger=logging.getLogger(LOGGER_NAME))
        self.assertIs(
            verifier.verify_license_payload(PAYLOAD, _encoded(self.signature)), True
        )

    def test_a_changed_license_is_refused(self):
        for name, value in (
            ("license_key", "LIC-throwawaz"),
            ("expiry_date", "2031-01-01T00:00:00+00:00"),
            ("hwid", "v1:" + "A" * 63 + "B"),
        ):
            for changed in (value, "", None):
                with self.subTest(name=name, empty=not changed):
                    self.assert_refused(
                        self.verifier(),
                        {**PAYLOAD, name: changed},
                        _encoded(self.signature),
                    )

    def test_a_signature_of_another_key_is_refused(self):
        other = ThrowawayKey()
        self.assert_refused(
            self.verifier(), PAYLOAD, _encoded(other.sign(_text(PAYLOAD)))
        )
        self.assert_refused(
            self.verifier(_pem(other.spki())), PAYLOAD, _encoded(self.signature)
        )

    def test_a_changed_or_wrongly_sized_signature_is_refused(self):
        signature = self.signature
        for name, changed in (
            ("first bit", bytes([signature[0] ^ 1]) + signature[1:]),
            ("last bit", signature[:-1] + bytes([signature[-1] ^ 1])),
            ("too short", signature[:-1]),
            ("too long", signature + b"\x00"),
            ("longer with the same value", b"\x00" + signature),
            ("zero", bytes(len(signature))),
            ("not below the modulus", b"\xff" * len(signature)),
        ):
            with self.subTest(name=name):
                self.assert_refused(self.verifier(), PAYLOAD, _encoded(changed))

    def test_a_signature_with_the_wrong_padding_is_refused(self):
        for name, padding in (
            ("separator", {"separator": b"\x02"}),
            ("trailer", {"trailer": b"\xbb"}),
            ("top bit", {"top_bit": 0x80}),
        ):
            with self.subTest(name=name):
                self.assert_refused(
                    self.verifier(),
                    PAYLOAD,
                    _encoded(self.key.sign(_text(PAYLOAD), **padding)),
                )

    def test_a_second_number_for_the_same_signature_is_refused(self):
        size = KEY_BITS // 8
        number = self.key.modulus << KEY_BITS
        while number >> KEY_BITS:
            signature = self.key.sign(_text(PAYLOAD))
            number = int.from_bytes(signature, "big") + self.key.modulus
        self.assert_refused(
            self.verifier(), PAYLOAD, _encoded(number.to_bytes(size, "big"))
        )

    def test_a_missing_or_unreadable_signature_is_refused(self):
        genuine = _encoded(self.signature)
        for signature in (None, "", "not base64!", "abc", "\u00e9" * 4, f"!{genuine}"):
            with self.subTest(genuine_part=genuine in (signature or "")):
                self.assert_refused(self.verifier(), PAYLOAD, signature)

    def test_a_text_that_cannot_be_encoded_is_refused(self):
        for name in PAYLOAD:
            with self.subTest(name=name):
                self.assert_refused(
                    self.verifier(),
                    {**PAYLOAD, name: "\ud800"},
                    _encoded(self.signature),
                )

    def test_missing_fields_are_signed_as_empty_text(self):
        signature = _encoded(self.key.sign("::"))
        for payload in (
            {},
            {"license_key": "", "expiry_date": "", "hwid": ""},
            {"license_key": None, "expiry_date": None, "hwid": None},
        ):
            with self.subTest(payload=payload), self.assertNoLogs(LOGGER_NAME):
                self.assertIs(
                    self.verifier().verify_license_payload(payload, signature), True
                )
        self.assert_refused(self.verifier(), PAYLOAD, signature)

    def test_a_missing_public_key_refuses_everything(self):
        with self.assertNoLogs(LOGGER_NAME):
            verifier = self.verifier("")
        self.assert_refused(verifier, PAYLOAD, _encoded(self.signature))

    def test_a_broken_public_key_is_logged_and_refuses_everything(self):
        spki, pkcs1 = self.key.spki(), self.key.pkcs1()
        for name, pem in (
            ("no lines", "-----BEGIN KEY-----\n-----END KEY-----"),
            ("no base64", "-----BEGIN KEY-----\n!!!\n-----END KEY-----"),
            ("cut off", _pem(spki[:-1])),
            ("other text in the key", _pem(pkcs1).replace("\n", "\n!", 1)),
            ("cut off after the first byte", _pem(b"\x30")),
            ("cut off inside a length", _pem(b"\x30\x82\x01")),
            ("unlimited length", _pem(b"\x30\x80" + spki)),
            ("five length bytes", _pem(_with_long_length(pkcs1, 5))),
            ("unused bits", _pem(self.key.spki(unused_bits=1))),
            ("something after the key", _pem(self.key.spki(extra=b"\x05\x00"))),
            ("empty", _pem(b"\x30\x00")),
            ("no sequence", _pem(b"\x04" + pkcs1[1:])),
            ("other algorithm", _pem(self.key.spki(oid=b"\x2a\x03"))),
            ("filled null", _pem(self.key.spki(parameters=b"\x05\x01\x00"))),
            ("one number", _pem(_tlv(0x30, _integer(self.key.modulus)))),
            ("empty number", _pem(_tlv(0x30, b"\x02\x00" + _integer(EXPONENT)))),
            (
                "three numbers",
                _pem(_tlv(0x30, _integer(self.key.modulus) + _integer(3) * 2)),
            ),
        ):
            with self.subTest(name=name):
                with self.assertLogs(LOGGER_NAME, "WARNING") as logs:
                    verifier = self.verifier(pem)
                self.assertEqual(len(logs.output), 1)
                self.assertIn("public key could not be loaded", logs.output[0])
                self.assert_no_values(logs)
                self.assert_refused(verifier, PAYLOAD, _encoded(self.signature))


if __name__ == "__main__":
    unittest.main()
