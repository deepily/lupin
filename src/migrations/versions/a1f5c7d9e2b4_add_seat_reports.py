"""
Add the seat_reports table (the fleet map's latest self-report per seat)

Revision ID: a1f5c7d9e2b4
Revises: b3f7d1a94e62

Each seat publishes what it is doing through a fixed form. A report held only in memory is lost
at every server bounce. So the latest one per seat is stored here, keyed on the session id that
survives a clear.

Idempotent: `auto_migrate.run_migrations_to_head` runs on every process start, so the table is
created only when absent.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB


revision: str = 'a1f5c7d9e2b4'
down_revision: Union[str, Sequence[str], None] = 'b3f7d1a94e62'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE_NAME = "seat_reports"
INDEX_NAME = "ix_seat_reports_session_id"


def upgrade() -> None:
    """
    Create seat_reports and its session_id index when missing.

    Ensures:
        - a no-op when the table already exists
    """
    if TABLE_NAME in inspect( op.get_bind() ).get_table_names():
        return

    op.create_table(
        TABLE_NAME,
        sa.Column( "stable_session_id", sa.String( 64 ), primary_key=True ),
        sa.Column( "session_id", sa.String( 64 ), nullable=False ),
        sa.Column( "persona", sa.String( 64 ), nullable=False ),
        sa.Column( "project", sa.String( 64 ), nullable=False ),
        sa.Column( "report", sa.JSON().with_variant( JSONB(), "postgresql" ), nullable=False ),
        sa.Column( "identity_verified", sa.Boolean(), nullable=False ),
        sa.Column( "as_of", sa.DateTime( timezone=True ), nullable=False, server_default=sa.func.now() ),
    )
    op.create_index( INDEX_NAME, TABLE_NAME, [ "session_id" ] )


def downgrade() -> None:
    """
    Drop seat_reports when present.

    Ensures:
        - a no-op when the table is absent
    """
    if TABLE_NAME in inspect( op.get_bind() ).get_table_names():
        op.drop_table( TABLE_NAME )
