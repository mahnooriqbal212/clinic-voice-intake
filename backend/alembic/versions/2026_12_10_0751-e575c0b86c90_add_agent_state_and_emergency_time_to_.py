"""add agent state and emergency time to intakes

Revision ID: e575c0b86c90
Revises: d5272887b04c
Create Date: 2026-12-10 07:51:24.983605

agent_state holds encrypted text (the assistant's structured notes); emergency_detected_at is a plain time.
The CHECK makes the database refuse a withdrawn intake that still holds the transcript or the notes.
Withdrawn rows already have no transcript and agent_state is new (empty), so existing rows pass the CHECK.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e575c0b86c90'
down_revision: Union[str, Sequence[str], None] = 'd5272887b04c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('intake_sessions', sa.Column('agent_state', sa.Text(), nullable=True))
    op.add_column('intake_sessions', sa.Column('emergency_detected_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f('ck_intake_sessions_withdrawn_has_no_answers'),
        'intake_sessions',
        "status != 'withdrawn' OR (transcript IS NULL AND agent_state IS NULL)",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f('ck_intake_sessions_withdrawn_has_no_answers'), 'intake_sessions', type_='check')
    op.drop_column('intake_sessions', 'emergency_detected_at')
    op.drop_column('intake_sessions', 'agent_state')
