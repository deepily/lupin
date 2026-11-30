"""
The row growth check names every table that says which user owns a row.

A new table with such a column and no entry would let a test leave rows the check never counts.

Venue: :7999 (unit, reads the ORM metadata).
"""
from cosa.rest.db.vector_store_models import Base as VectorBase
from cosa.rest.postgres_models import Base
from scripts import test_row_growth as growth

_OWNER_COLUMNS = ( "user_id", "user_email", "email", "recipient_id", "owner_user_id", "owner_email", "owner_id" )


def _owned_in_the_models():
    tables = { **Base.metadata.tables, **VectorBase.metadata.tables }
    return { name: table for name, table in tables.items() if any( c.name in _OWNER_COLUMNS for c in table.columns ) }


def test_every_table_with_an_owner_column_is_checked_or_excluded_by_name():
    owned = _owned_in_the_models()
    assert len( owned ) >= 10, "the scan found too few tables to trust it"
    missing = set( owned ) - set( growth.OWNED_TABLES ) - set( growth.EXCLUDED_TABLES )
    assert missing == set(), f"no entry in test_row_growth for: {sorted( missing )}"


def test_each_entry_names_the_key_and_every_owner_column_of_its_table():
    owned = _owned_in_the_models()
    for name, ( key, id_columns, email_columns ) in growth.OWNED_TABLES.items():
        table = owned[ name ]
        assert [ c.name for c in table.primary_key.columns ] == [ key ], name
        assert set( id_columns ) | set( email_columns ) == { c.name for c in table.columns if c.name in _OWNER_COLUMNS }, name


def test_only_the_audit_trail_is_excluded():
    assert growth.EXCLUDED_TABLES == ( "auth_audit_log", )
