"""
Say which account each input_and_output row was written for

Revision ID: e5a9c3b71d46
Revises: c91e4f7a2d38

Adds the nullable column user_id, so a test run's cleanup check can see rows made for a test account. Nothing backfills them: rows written before this revision stay NULL.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = 'e5a9c3b71d46'
down_revision: Union[str, Sequence[str], None] = 'c91e4f7a2d38'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE_NAME = "input_and_output"
COLUMN     = "user_id"


def _has_column():
    return COLUMN in { column[ "name" ] for column in inspect( op.get_bind() ).get_columns( TABLE_NAME ) }


def upgrade() -> None:
    """
    Add the column when missing.

    Requires:
        - input_and_output exists

    Ensures:
        - user_id exists, nullable text, with no default
        - a column already there is left as it is
    """
    if not _has_column(): op.add_column( TABLE_NAME, sa.Column( COLUMN, sa.Text(), nullable=True ) )


def downgrade() -> None:
    """
    Drop the column when present.

    Ensures:
        - user_id does not exist; what it held is lost
    """
    if _has_column(): op.drop_column( TABLE_NAME, COLUMN )
