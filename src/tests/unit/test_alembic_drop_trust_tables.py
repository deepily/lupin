"""
Migration c91e4f7a2d38: drop the two trust tables; the downgrade recreates them empty.

No database server is needed: upgrade() and downgrade() run against a recording stand-in for alembic's op.
The shape proof against a real Postgres is in the alembic roundtrip smoke test.
"""
import importlib.util

import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory

from cosa.rest.db.auto_migrate import build_alembic_config

_REVISION = "c91e4f7a2d38"
_PARENT   = "b3f7d1a94e62"
_TABLES   = ( "proxy_decisions", "trust_states" )


class _RecordingOp:
    """Records each table and index call; get_bind() hands back a marker."""

    def __init__( self ):
        self.dropped, self.created, self.indexes = [], {}, []

    def get_bind( self ):                  return self
    def drop_table( self, name ):          self.dropped.append( name )
    def create_table( self, name, *items ): self.created[ name ] = [ i.name for i in items if isinstance( i, sa.Column ) ]

    def create_index( self, name, table, columns, unique=False ):
        self.indexes.append( ( table, name, tuple( columns ), unique ) )


def _script():
    return ScriptDirectory.from_config( build_alembic_config( database_url=None ) )


def _run( monkeypatch, verb, existing ):
    spec   = importlib.util.spec_from_file_location( "mig_drop_trust", _script().get_revision( _REVISION ).path )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    fake = _RecordingOp()
    monkeypatch.setattr( module, "op", fake, raising=True )
    monkeypatch.setattr( module, "inspect", lambda _bind: type( "I", (), { "get_table_names": lambda self: list( existing ) } )() )
    getattr( module, verb )()
    return fake


def test_the_revision_follows_the_applicability_column_and_is_the_single_head():
    script = _script()
    assert script.get_revision( _REVISION ).down_revision == _PARENT
    assert script.get_heads() == [ _REVISION ]


@pytest.mark.parametrize( "existing, dropped", [
    ( ( "users", ) + _TABLES, list( _TABLES ) ),
    ( ( "users", "trust_states" ), [ "trust_states" ] ),
    ( ( "users", "proxy_decisions" ), [ "proxy_decisions" ] ),
    ( ( "users", ), [] ),
] )
def test_upgrade_drops_only_the_trust_tables_that_exist( monkeypatch, existing, dropped ):
    fake = _run( monkeypatch, "upgrade", existing )
    assert fake.dropped == dropped
    assert fake.created == {}


def test_downgrade_creates_both_tables_with_the_later_columns_and_their_indexes( monkeypatch ):
    fake = _run( monkeypatch, "downgrade", ( "users", ) )
    assert tuple( fake.created ) == _TABLES
    assert "rule_agreement" in fake.created[ "proxy_decisions" ]
    assert { "decision_history", "blr_state" } <= set( fake.created[ "trust_states" ] )
    assert [ sum( 1 for i in fake.indexes if i[ 0 ] == t ) for t in _TABLES ] == [ 14, 6 ]
    assert [ i[ 1 ] for i in fake.indexes if i[ 3 ] ] == [ "idx_trust_states_user_domain_category" ]
    assert fake.dropped == []


@pytest.mark.parametrize( "present, created", [
    ( "proxy_decisions", [ "trust_states" ] ),
    ( "trust_states", [ "proxy_decisions" ] ),
] )
def test_downgrade_creates_only_the_table_that_is_absent( monkeypatch, present, created ):
    assert list( _run( monkeypatch, "downgrade", ( present, ) ).created ) == created
