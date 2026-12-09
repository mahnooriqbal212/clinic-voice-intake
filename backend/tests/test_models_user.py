"""Tests for the users table definition."""

from sqlalchemy import UniqueConstraint
from sqlalchemy.dialects import postgresql

from app.db.models import User, UserRole

USERS = User.__table__


def test_email_is_trimmed_and_lower_cased():
    user = User(email="  Sara@Clinic.PK ", password_hash="x", full_name="Dr Sara", role=UserRole.DOCTOR)
    assert user.email == "sara@clinic.pk"


def test_roles_are_stored_as_lower_case_words():
    assert USERS.c.role.type.enums == ["admin", "doctor", "receptionist"]


def test_email_must_be_unique():
    unique_columns = [
        [column.name for column in constraint.columns]
        for constraint in USERS.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert ["email"] in unique_columns


def test_new_accounts_are_active_by_default():
    default_sql = USERS.c.is_active.server_default.arg.compile(dialect=postgresql.dialect())
    assert str(default_sql) == "true"


def test_required_fields_cannot_be_empty():
    for name in ("email", "password_hash", "full_name", "role", "is_active", "must_change_password"):
        assert USERS.c[name].nullable is False, name


def test_new_accounts_need_no_password_change_by_default():
    default_sql = USERS.c.must_change_password.server_default.arg.compile(dialect=postgresql.dialect())
    assert str(default_sql) == "false"


def test_token_version_starts_at_zero_and_is_required():
    default_sql = USERS.c.token_version.server_default.arg.compile(dialect=postgresql.dialect())
    assert str(default_sql) == "0"
    assert USERS.c.token_version.nullable is False
