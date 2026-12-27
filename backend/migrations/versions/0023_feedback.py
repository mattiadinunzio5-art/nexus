"""feedback: modulo di feedback strutturato per chi prova NEXUS

Revision ID: 0023
Revises: 0022
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = '0023'
down_revision: Union[str, None] = '0022'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("email", sa.String(200), nullable=False, server_default=""),
        sa.Column("role", sa.String(20), nullable=False, server_default="altro"),
        sa.Column("affiliation", sa.String(200), nullable=False, server_default=""),
        sa.Column("subject", sa.String(200), nullable=False, server_default=""),
        sa.Column("tried", sa.Text(), nullable=False, server_default=""),
        sa.Column("helped", sa.Text(), nullable=False, server_default=""),
        sa.Column("wrong", sa.Text(), nullable=False, server_default=""),
        sa.Column("missing", sa.Text(), nullable=False, server_default=""),
        sa.Column("use_again", sa.String(10), nullable=False, server_default=""),
        sa.Column("value", sa.String(300), nullable=False, server_default=""),
        sa.Column("usefulness", sa.Integer(), nullable=True),
        sa.Column("accuracy", sa.Integer(), nullable=True),
        sa.Column("contact_ok", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("lang", sa.String(5), nullable=False, server_default="it"),
        sa.Column("source", sa.String(60), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_feedback_user_id", "feedback", ["user_id"])
    if op.get_bind().dialect.name == "postgresql":
        # Come le altre tabelle: nessun accesso diretto dal browser, solo dal server di NEXUS.
        op.execute("ALTER TABLE feedback ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_feedback_user_id", table_name="feedback")
    op.drop_table("feedback")
