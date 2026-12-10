"""add summary revision and lock approved summaries

Revision ID: 355ae484ab5b
Revises: e575c0b86c90
Create Date: 2026-12-10 15:12:25.114918

revision counts the saved versions of a summary (existing rows start at 1). The trigger refuses any UPDATE or
DELETE of a summary whose stored status is already approved. Its SQL is a frozen copy of app/db/ddl.py.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '355ae484ab5b'
down_revision: Union[str, Sequence[str], None] = 'e575c0b86c90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KEEP_APPROVED_SUMMARY_FUNCTION = """
CREATE OR REPLACE FUNCTION keep_approved_summary_unchanged() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'approved' THEN
        RAISE EXCEPTION 'an approved summary cannot be changed or removed'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'summaries_approved_is_locked';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

KEEP_APPROVED_SUMMARY_TRIGGER = """
CREATE TRIGGER summaries_lock_approved
    BEFORE UPDATE OR DELETE ON summaries
    FOR EACH ROW EXECUTE FUNCTION keep_approved_summary_unchanged()
"""


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('summaries', sa.Column('revision', sa.Integer(), server_default='1', nullable=False))
    op.execute(KEEP_APPROVED_SUMMARY_FUNCTION)
    op.execute(KEEP_APPROVED_SUMMARY_TRIGGER)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TRIGGER summaries_lock_approved ON summaries")
    op.execute("DROP FUNCTION keep_approved_summary_unchanged()")
    op.drop_column('summaries', 'revision')
