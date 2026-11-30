"""
Drop the two tables of the retired trust system

Revision ID: c91e4f7a2d38
Revises: b3f7d1a94e62

The upgrade drops proxy_decisions and trust_states, with their rows.
The downgrade recreates both empty, in the shape the chain had built.
Neither direction restores a row, so a backup is taken before the upgrade reaches a database.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c91e4f7a2d38'
down_revision: Union[str, Sequence[str], None] = 'b3f7d1a94e62'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


DECISIONS_TABLE = "proxy_decisions"
STATES_TABLE    = "trust_states"


def _uuid_key():
    return sa.Column( "id", postgresql.UUID( as_uuid=True ), nullable=False, server_default=sa.text( "gen_random_uuid()" ) )


def _stamp( name ):
    return sa.Column( name, sa.DateTime( timezone=True ), nullable=False, server_default=sa.text( "now()" ) )


def _create_decisions():
    op.create_table(
        DECISIONS_TABLE,
        _uuid_key(),
        sa.Column( "notification_id", sa.String( 255 ), nullable=False ),
        sa.Column( "domain", sa.String( 50 ), nullable=False ),
        sa.Column( "category", sa.String( 100 ), nullable=False ),
        sa.Column( "question", sa.Text(), nullable=False ),
        sa.Column( "sender_id", sa.String( 255 ), nullable=True ),
        sa.Column( "action", sa.String( 50 ), nullable=False ),
        sa.Column( "decision_value", sa.Text(), nullable=True ),
        sa.Column( "confidence", sa.Float(), nullable=True ),
        sa.Column( "trust_level", sa.Integer(), nullable=False ),
        sa.Column( "reason", sa.Text(), nullable=True ),
        sa.Column( "ratification_state", sa.String( 50 ), nullable=False, server_default="not_required" ),
        sa.Column( "ratified_by", sa.String( 255 ), nullable=True ),
        sa.Column( "ratified_at", sa.DateTime( timezone=True ), nullable=True ),
        sa.Column( "ratification_feedback", sa.Text(), nullable=True ),
        sa.Column( "metadata_json", postgresql.JSONB(), nullable=True ),
        sa.Column( "data_origin", sa.String( 50 ), nullable=False, server_default="organic" ),
        _stamp( "created_at" ),
        sa.Column( "rule_agreement", sa.Boolean(), nullable=True ),
        sa.PrimaryKeyConstraint( "id" ),
    )
    for name, columns in (
        ( "action", [ "action" ] ), ( "category", [ "category" ] ), ( "created_at", [ "created_at" ] ),
        ( "data_origin", [ "data_origin" ] ), ( "domain", [ "domain" ] ), ( "domain_category", [ "domain", "category" ] ),
        ( "ratification", [ "ratification_state" ] ),
    ):
        op.create_index( f"idx_{DECISIONS_TABLE}_{name}", DECISIONS_TABLE, columns )
    for column in ( "action", "category", "data_origin", "domain", "notification_id", "ratification_state", "sender_id" ):
        op.create_index( f"ix_{DECISIONS_TABLE}_{column}", DECISIONS_TABLE, [ column ] )


def _create_states():
    op.create_table(
        STATES_TABLE,
        _uuid_key(),
        sa.Column( "user_email", sa.String( 255 ), nullable=False ),
        sa.Column( "domain", sa.String( 50 ), nullable=False ),
        sa.Column( "category", sa.String( 100 ), nullable=False ),
        sa.Column( "trust_level", sa.Integer(), nullable=False ),
        sa.Column( "total_decisions", sa.Integer(), nullable=False ),
        sa.Column( "successful_decisions", sa.Integer(), nullable=False ),
        sa.Column( "rejected_decisions", sa.Integer(), nullable=False ),
        sa.Column( "circuit_breaker_state", postgresql.JSONB(), nullable=True ),
        _stamp( "created_at" ),
        _stamp( "updated_at" ),
        sa.Column( "decision_history", postgresql.JSONB(), nullable=True ),
        sa.Column( "blr_state", postgresql.JSONB(), nullable=True ),
        sa.PrimaryKeyConstraint( "id" ),
    )
    op.create_index( f"idx_{STATES_TABLE}_category", STATES_TABLE, [ "category" ] )
    op.create_index( f"idx_{STATES_TABLE}_user_domain", STATES_TABLE, [ "user_email", "domain" ] )
    op.create_index( f"idx_{STATES_TABLE}_user_domain_category", STATES_TABLE, [ "user_email", "domain", "category" ], unique=True )
    for column in ( "category", "domain", "user_email" ):
        op.create_index( f"ix_{STATES_TABLE}_{column}", STATES_TABLE, [ column ] )


def upgrade() -> None:
    """
    Drop both trust tables.

    Ensures:
        - each table is dropped only when it exists, so a database built from the models is left alone
        - the rows go with the table
        - no other table is touched
    """
    existing = set( inspect( op.get_bind() ).get_table_names() )
    for table in ( DECISIONS_TABLE, STATES_TABLE ):
        if table in existing: op.drop_table( table )


def downgrade() -> None:
    """
    Recreate both trust tables, empty.

    Ensures:
        - each table is created only when it is absent
        - columns and indexes match what the earlier revisions built
        - no row is restored
    """
    existing = set( inspect( op.get_bind() ).get_table_names() )
    if DECISIONS_TABLE not in existing: _create_decisions()
    if STATES_TABLE not in existing: _create_states()
