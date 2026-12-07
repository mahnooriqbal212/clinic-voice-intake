"""Tests for patient intake link tokens."""

import re
from datetime import timedelta

from app.security.patient_tokens import hash_token, intake_link_expiry, new_intake_token
from tests.db_rows import VISIT_START

SHA256_HEX = re.compile(r"[0-9a-f]{64}")  # the same rule the database CHECK uses


def test_new_token_comes_with_its_hash():
    token, token_hash = new_intake_token()
    assert token_hash == hash_token(token)
    assert SHA256_HEX.fullmatch(token_hash)


def test_hash_never_contains_the_token():
    token, token_hash = new_intake_token()
    assert token not in token_hash


def test_tokens_are_long_and_never_repeat():
    tokens = {new_intake_token().token for _ in range(100)}
    assert len(tokens) == 100
    assert all(len(token) >= 43 for token in tokens)  # 32 random bytes in URL-safe text


def test_same_token_always_gives_the_same_hash():
    assert hash_token("same-token") == hash_token("same-token")


def test_link_works_for_24_hours_by_default():
    assert intake_link_expiry(VISIT_START) == VISIT_START + timedelta(hours=24)
