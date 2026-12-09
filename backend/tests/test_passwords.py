"""Tests for password hashing and checking."""

import time

from argon2 import PasswordHasher

from app.security.passwords import (
    MIN_PASSWORD_LENGTH,
    get_dummy_hash,
    hash_password,
    new_temporary_password,
    needs_rehash,
    verify_dummy_password,
    verify_password,
)

PASSWORD = "correct horse battery staple"


def test_hash_is_argon2id_and_never_contains_the_password():
    password_hash = hash_password(PASSWORD)
    assert password_hash.startswith("$argon2id$")
    assert PASSWORD not in password_hash


def test_same_password_gives_different_hashes():
    assert hash_password(PASSWORD) != hash_password(PASSWORD)


def test_correct_password_is_accepted():
    assert verify_password(PASSWORD, hash_password(PASSWORD)) is True


def test_wrong_password_is_refused():
    assert verify_password("wrong password", hash_password(PASSWORD)) is False


def test_urdu_password_works():
    urdu_password = "میرا پاس ورڈ ۱۲۳"
    assert verify_password(urdu_password, hash_password(urdu_password)) is True


def test_damaged_hash_is_refused_instead_of_crashing():
    assert verify_password(PASSWORD, "not-a-real-hash") is False
    assert verify_password(PASSWORD, "") is False


def test_current_hash_needs_no_rehash():
    assert needs_rehash(hash_password(PASSWORD)) is False


def test_hash_with_weaker_settings_needs_rehash():
    weak_hash = PasswordHasher(time_cost=1, memory_cost=8192).hash(PASSWORD)
    assert needs_rehash(weak_hash) is True


def test_dummy_hash_is_made_once_and_matches_no_ordinary_password():
    assert get_dummy_hash() is get_dummy_hash()
    assert verify_password(PASSWORD, get_dummy_hash()) is False


def test_dummy_check_takes_about_as_long_as_a_real_check():
    real_hash = hash_password(PASSWORD)
    get_dummy_hash()  # make the dummy hash before timing

    start = time.perf_counter()
    verify_password("wrong password", real_hash)
    real_seconds = time.perf_counter() - start

    start = time.perf_counter()
    verify_dummy_password("wrong password")
    dummy_seconds = time.perf_counter() - start

    assert dummy_seconds > real_seconds / 3  # same order of time, with room for a busy machine


def test_temporary_passwords_are_long_random_and_url_safe():
    passwords = {new_temporary_password() for _ in range(20)}
    assert len(passwords) == 20
    for password in passwords:
        assert len(password) == 16 >= MIN_PASSWORD_LENGTH
        assert password.replace("-", "").replace("_", "").isalnum()
