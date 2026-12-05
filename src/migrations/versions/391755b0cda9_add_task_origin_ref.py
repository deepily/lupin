"""
Say which row a copied task-store row came from, and refuse a second copy of it

Revision ID: 391755b0cda9
Revises: e5a9c3b71d46

The VM-to-dev ticket copier writes each test-VM row into the dev store once.
This revision adds the nullable column `origin_ref`, for example "vm:<uuid>".
It also adds a unique index over the column that ignores NULL.
So the database refuses a second copy of the same row.
Rows written before this revision stay NULL, so nothing is backfilled.

Idempotent on Postgres: each step inspects the live schema first, because
`auto_migrate.run_migrations_to_head` runs `upgrade head` on every process start.
The index predicate must match `postgres_models.TaskItem` verbatim; a unit test checks it.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = '391755b0cda9'
down_revision: Union[str, Sequence[str], None] = 'e5a9c3b71d46'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE_NAME             = "task_items"
COLUMN                 = "origin_ref"
COLUMN_LENGTH          = 64
INDEX_NAME             = "uq_task_items_origin_ref"
ORIGIN_REF_INDEX_WHERE = "origin_ref IS NOT NULL"


def _present( inspector ):
    """
    Read what of this revision the live table already has.

    Ensures:
        - returns ( table exists, column exists, index exists )
    """
    if TABLE_NAME not in inspector.get_table_names(): return False, False, False
    columns = { c[ "name" ] for c in inspector.get_columns( TABLE_NAME ) }
    indexes = { i[ "name" ] for i in inspector.get_indexes( TABLE_NAME ) }
    return True, COLUMN in columns, INDEX_NAME in indexes


def upgrade() -> None:
    """
    Add the column, then its partial unique index.

    Ensures:
        - no-op when task_items is absent (a fresh database built from the models)
        - the column and the index are each added only when missing
    """
    table, column, index = _present( inspect( op.get_bind() ) )
    if not table: return
    if not column: op.add_column( TABLE_NAME, sa.Column( COLUMN, sa.String( COLUMN_LENGTH ), nullable=True ) )
    if not index:
        op.create_index( INDEX_NAME, TABLE_NAME, [ COLUMN ], unique=True,
                         postgresql_where=sa.text( ORIGIN_REF_INDEX_WHERE ), sqlite_where=sa.text( ORIGIN_REF_INDEX_WHERE ) )


def downgrade() -> None:
    """
    Drop the index, then the column.

    Ensures:
        - no-op when task_items is absent; each drop happens only when the thing is there
        - every row's record of where it was copied from is discarded with the column
    """
    table, column, index = _present( inspect( op.get_bind() ) )
    if not table: return
    if index: op.drop_index( INDEX_NAME, table_name=TABLE_NAME )
    if column: op.drop_column( TABLE_NAME, COLUMN )
