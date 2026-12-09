"""Tests for creating and checking staff login tokens."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.db.models.user import UserRole
from app.errors import UnauthorizedError
from app.security.tokens import (
    JWT_ALGORITHM,
    REQUIRED_CLAIMS,
    build_claims,
    create_access_token,
    decode_access_token,
    get_signing_key,
)
from tests.conftest import FAKE_ENV

USER_ID = uuid.uuid4()
NOW = datetime.now(UTC).replace(microsecond=0)
EXPIRE_MINUTES = int(FAKE_ENV["JWT_EXPIRE_MINUTES"])


def sign(claims: dict, key: str | None = None, algorithm: str = JWT_ALGORITHM) -> str:
    """Sign hand-made claims, to test tokens the app itself would never make."""
    return jwt.encode(claims, key or get_signing_key(), algorithm=algorithm)


def valid_claims() -> dict:
    return build_claims(USER_ID, UserRole.DOCTOR, NOW, NOW)


def assert_refused(token: str) -> None:
    with pytest.raises(UnauthorizedError):
        decode_access_token(token)


def test_token_round_trip():
    claims = decode_access_token(create_access_token(USER_ID, UserRole.DOCTOR, now=NOW))
    assert claims.user_id == USER_ID
    assert claims.role == UserRole.DOCTOR
    assert claims.issued_at == NOW
    assert claims.expires_at == NOW + timedelta(minutes=EXPIRE_MINUTES)
    assert claims.auth_time == NOW


def test_token_contains_exactly_the_planned_claims():
    payload = jwt.decode(create_access_token(USER_ID, UserRole.ADMIN), options={"verify_signature": False})
    assert set(payload) == set(REQUIRED_CLAIMS)


def test_renewal_keeps_the_original_login_time():
    logged_in_at = NOW - timedelta(hours=2)
    claims = decode_access_token(create_access_token(USER_ID, UserRole.DOCTOR, now=NOW, auth_time=logged_in_at))
    assert claims.auth_time == logged_in_at


def test_every_token_gets_its_own_id():
    first = decode_access_token(create_access_token(USER_ID, UserRole.DOCTOR, now=NOW))
    second = decode_access_token(create_access_token(USER_ID, UserRole.DOCTOR, now=NOW))
    assert first.token_id != second.token_id


def test_expired_token_is_refused():
    assert_refused(create_access_token(USER_ID, UserRole.DOCTOR, now=NOW - timedelta(minutes=EXPIRE_MINUTES + 1)))


def test_token_signed_with_another_secret_is_refused():
    assert_refused(sign(valid_claims(), key="another-secret-that-is-long-enough-1234"))


def test_token_edited_to_admin_is_refused():
    token = create_access_token(USER_ID, UserRole.RECEPTIONIST)
    header, _payload, signature = token.split(".")
    claims = jwt.decode(token, options={"verify_signature": False}) | {"role": "admin"}
    forged_payload = jwt.utils.base64url_encode(json.dumps(claims).encode()).decode()
    assert_refused(f"{header}.{forged_payload}.{signature}")


def test_unsigned_token_is_refused():
    assert_refused(jwt.encode(valid_claims(), key=None, algorithm="none"))


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")  # HS512 wants longer keys; never used
def test_other_algorithm_is_refused_even_with_the_right_secret():
    assert_refused(sign(valid_claims(), algorithm="HS512"))


@pytest.mark.parametrize("missing", REQUIRED_CLAIMS)
def test_token_missing_a_claim_is_refused(missing):
    claims = valid_claims()
    del claims[missing]
    assert_refused(sign(claims))


@pytest.mark.parametrize(
    ("claim", "bad_value"),
    [("sub", "not-a-uuid"), ("role", "nurse"), ("auth_time", "yesterday"), ("ver", "1"), ("ver", True), ("ver", 1.0)],
)
def test_token_with_a_malformed_claim_is_refused(claim, bad_value):
    assert_refused(sign(valid_claims() | {claim: bad_value}))


def test_garbage_is_refused():
    assert_refused("not.a.token")
    assert_refused("")


def test_refusal_says_only_please_log_in_again():
    with pytest.raises(UnauthorizedError) as caught:
        decode_access_token("not.a.token")
    assert caught.value.message == "Please log in again."


def test_token_carries_the_token_version():
    claims = decode_access_token(create_access_token(USER_ID, UserRole.DOCTOR, now=NOW, token_version=7))
    assert claims.token_version == 7
