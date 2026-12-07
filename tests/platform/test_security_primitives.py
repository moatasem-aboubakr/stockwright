"""Unit tests of the security primitives (no database)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

import pyotp
import pytest

from stockwright.app.errors import BadRequestError
from stockwright.app.security import api_keys, crypto, csrf, passwords, totp
from stockwright.app.security.spreadsheet import csv_cell, escape_text
from stockwright.app.services.stripe import sign_payload, verify_signature


class TestTotp:
    def test_matches_rfc6238_reference_vector(self) -> None:
        # RFC 6238 Appendix B, SHA-1 secret "12345678901234567890", T = 59 s -> 94287082 (8 digits).
        secret = b"12345678901234567890"
        assert totp.hotp(secret, totp.time_step(59)) == "287082"

    def test_agrees_with_pyotp_and_provisioning_uri_round_trips(self) -> None:
        secret = totp.generate_secret()
        uri = totp.provisioning_uri(secret, "ada@example.test")
        parsed = pyotp.parse_uri(uri)
        now = time.time()
        assert parsed.issuer == "Stockwright"
        assert totp.hotp(secret, totp.time_step(now)) == parsed.at(now)

    def test_accepts_one_step_of_drift_but_not_two(self) -> None:
        secret = totp.generate_secret()
        now = 1_800_000_000.0
        step = totp.time_step(now)
        assert totp.matching_step(secret, totp.hotp(secret, step - 1), now, None) == step - 1
        assert totp.matching_step(secret, totp.hotp(secret, step + 1), now, None) == step + 1
        assert totp.matching_step(secret, totp.hotp(secret, step - 2), now, None) is None
        assert totp.matching_step(secret, totp.hotp(secret, step + 2), now, None) is None

    def test_refuses_replay_of_used_or_earlier_step(self) -> None:
        secret = totp.generate_secret()
        now = 1_800_000_000.0
        step = totp.time_step(now)
        code = totp.hotp(secret, step)
        assert totp.matching_step(secret, code, now, last_used_step=step) is None
        assert totp.matching_step(secret, totp.hotp(secret, step - 1), now, last_used_step=step - 1) is None
        assert totp.matching_step(secret, code, now, last_used_step=step - 1) == step

    @pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 34 5x"])
    def test_rejects_malformed_codes(self, code: str) -> None:
        assert totp.matching_step(totp.generate_secret(), code, time.time(), None) is None

    def test_recovery_codes_are_distinct_and_normalise(self) -> None:
        codes = totp.generate_recovery_codes()
        assert len(codes) == totp.RECOVERY_CODE_COUNT == len(set(codes))
        assert all(len(totp.normalise_recovery_code(c)) == 10 for c in codes)
        assert totp.normalise_recovery_code(" AbCdE-fGhJk ") == "abcdefghjk"


class TestCrypto:
    def test_round_trip_and_fresh_nonce(self) -> None:
        key = bytes(range(32))
        first = crypto.encrypt(key, b"secret", b"user-1")
        second = crypto.encrypt(key, b"secret", b"user-1")
        assert first != second
        assert crypto.decrypt(key, first, b"user-1") == b"secret"

    def test_rejects_other_associated_data_key_or_tampering(self) -> None:
        key = bytes(range(32))
        blob = crypto.encrypt(key, b"secret", b"user-1")
        with pytest.raises(crypto.DecryptionError):
            crypto.decrypt(key, blob, b"user-2")
        with pytest.raises(crypto.DecryptionError):
            crypto.decrypt(bytes(32), blob, b"user-1")
        tampered = blob[:-1] + bytes([blob[-1] ^ 1])
        with pytest.raises(crypto.DecryptionError):
            crypto.decrypt(key, tampered, b"user-1")
        with pytest.raises(crypto.DecryptionError):
            crypto.decrypt(key, b"\x02" + blob[1:], b"user-1")


class TestApiKeys:
    def test_generated_key_parses_back_to_its_hash(self) -> None:
        generated = api_keys.generate_api_key()
        parsed = api_keys.parse_api_key(generated.plaintext)
        assert parsed is not None
        assert parsed.prefix == generated.prefix
        assert hashlib.sha256(parsed.secret).digest() == generated.secret_hash

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "sw_abc",
            "xx_abcdefgh_" + "A" * 43,
            "sw_ABCDEFGH_" + "A" * 43,
            "sw_abcdefg_" + "A" * 43,
            "sw_abcdefgh_" + "A" * 40,
            "sw_abcdefgh_" + "!" * 43,
        ],
    )
    def test_rejects_malformed_keys(self, raw: str) -> None:
        assert api_keys.parse_api_key(raw) is None

    def test_rejects_valid_key_with_appended_garbage(self) -> None:
        generated = api_keys.generate_api_key()
        assert api_keys.parse_api_key(generated.plaintext + "$$") is None


class TestCsrf:
    def test_token_is_bound_to_session_token(self) -> None:
        digest = csrf.csrf_digest("session-a")
        assert csrf.csrf_token_valid(csrf.derive_csrf_token("session-a"), digest)
        assert not csrf.csrf_token_valid(csrf.derive_csrf_token("session-b"), digest)
        assert not csrf.csrf_token_valid(None, digest)

    @pytest.mark.parametrize(
        ("origin", "referer", "allowed"),
        [
            ("https://app.example", None, True),
            ("HTTPS://APP.EXAMPLE", None, True),
            ("https://app.example:8443", None, False),
            ("https://evil.example", None, False),
            ("null", "https://app.example/settings", True),
            (None, "https://app.example/x?y=1", True),
            (None, "https://app.example.evil.test/", False),
            (None, None, False),
        ],
    )
    def test_origin_check(self, origin: str | None, referer: str | None, allowed: bool) -> None:
        assert csrf.origin_allowed(origin, referer, "https://app.example") is allowed


class TestPasswordPolicy:
    def test_accepts_long_uncommon_password(self) -> None:
        assert (
            passwords.check_policy("plum tractor quietly", email="a@example.test") == "plum tractor quietly"
        )

    @pytest.mark.parametrize(
        ("password", "reason"),
        [
            ("short", "too_short"),
            ("x" * 129, "too_long"),
            ("Password1234", "too_common"),
            ("QWERTYUIOP123", "too_common"),
            ("Owner@Example.test", "equals_email"),
        ],
    )
    def test_rejections(self, password: str, reason: str) -> None:
        with pytest.raises(BadRequestError) as caught:
            passwords.check_policy(password, email="owner@example.test")
        assert caught.value.details == {"reason": reason}

    def test_length_is_counted_after_nfkc_normalisation(self) -> None:
        # Eleven fullwidth letters normalise to eleven ASCII letters: still too short.
        with pytest.raises(BadRequestError):
            passwords.check_policy(
                "\uff41\uff42\uff43\uff44\uff45\uff46\uff47\uff48\uff49\uff4a\uff4b", email="a@example.test"
            )

    def test_blocklist_is_loaded_and_sized(self) -> None:
        common = passwords.common_passwords()
        assert 900 <= len(common) <= 1100
        assert all(len(p) >= passwords.MIN_LENGTH for p in common)

    def test_hashing_verifies_and_dummy_never_matches(self) -> None:
        service = passwords.PasswordService(time_cost=1, memory_kib=1024, parallelism=1)
        hashed = service.hash("\uff50\uff41\uff53\uff53 phrase here")
        assert hashed.startswith("$argon2id$")
        assert service.verify(hashed, "pass phrase here")  # NFKC-equivalent input
        assert not service.verify(hashed, "another phrase")
        assert not service.verify("not-a-hash", "pass phrase here")
        service.burn_time("anything")
        assert service.needs_rehash(hashed) is False
        stronger = passwords.PasswordService(time_cost=2, memory_kib=1024, parallelism=1)
        assert stronger.needs_rehash(hashed) is True


class TestSpreadsheetEscaping:
    @pytest.mark.parametrize("text", ["=SUM(A1)", "+1", "-cmd", "@x", "\tx", "\rx"])
    def test_formula_triggers_are_quoted(self, text: str) -> None:
        assert escape_text(text) == "'" + text
        assert csv_cell(text) == "'" + text

    def test_numbers_and_plain_text_are_untouched(self) -> None:
        assert csv_cell(-5) == -5
        assert csv_cell(2.5) == 2.5
        assert csv_cell("widget") == "widget"
        assert csv_cell(None) == ""
        assert csv_cell(True) == "true"
        assert csv_cell(b"\x01\xff") == "01ff"
        assert csv_cell({"k": "=x"}) == '{"k":"=x"}'


class TestStripeSignature:
    SECRET = "whsec_test"

    def test_valid_signature(self) -> None:
        payload = b'{"id":"evt_1"}'
        header = sign_payload(payload, self.SECRET, 1_700_000_000)
        verify_signature(payload, header, self.SECRET, tolerance_seconds=300, now=1_700_000_100)

    def test_any_v1_entry_may_match_during_secret_rotation(self) -> None:
        payload = b"{}"
        good = sign_payload(payload, self.SECRET, 1_700_000_000).split(",")[1]
        header = f"t=1700000000,v1={'0' * 64},{good}"
        verify_signature(payload, header, self.SECRET, tolerance_seconds=300, now=1_700_000_000)

    @pytest.mark.parametrize(
        "header",
        [None, "", "t=1700000000", "v1=abc", "t=notanumber,v1=abc", "t=1700000000,v0=abc"],
    )
    def test_malformed_headers(self, header: str | None) -> None:
        with pytest.raises(BadRequestError) as caught:
            verify_signature(b"{}", header, self.SECRET, tolerance_seconds=300, now=1_700_000_000)
        assert caught.value.code == "invalid_signature"

    def test_wrong_secret_or_modified_body(self) -> None:
        header = sign_payload(b'{"a":1}', self.SECRET, 1_700_000_000)
        with pytest.raises(BadRequestError):
            verify_signature(b'{"a":2}', header, self.SECRET, tolerance_seconds=300, now=1_700_000_000)
        with pytest.raises(BadRequestError):
            verify_signature(b'{"a":1}', header, "whsec_other", tolerance_seconds=300, now=1_700_000_000)

    def test_signed_payload_is_timestamp_dot_body(self) -> None:
        mac = hmac.new(self.SECRET.encode(), b"1700000000.{}", hashlib.sha256).hexdigest()
        assert sign_payload(b"{}", self.SECRET, 1_700_000_000) == f"t=1700000000,v1={mac}"

    @pytest.mark.parametrize("skew", [301, -301])
    def test_stale_or_future_timestamp(self, skew: int) -> None:
        header = sign_payload(b"{}", self.SECRET, 1_700_000_000)
        with pytest.raises(BadRequestError) as caught:
            verify_signature(b"{}", header, self.SECRET, tolerance_seconds=300, now=1_700_000_000 + skew)
        assert caught.value.code == "stale_signature"


def test_base64_padding_does_not_leak_into_tokens() -> None:
    generated = api_keys.generate_api_key()
    assert "=" not in generated.plaintext
    assert len(base64.urlsafe_b64decode(generated.plaintext.split("_", 2)[2] + "=")) == 32
