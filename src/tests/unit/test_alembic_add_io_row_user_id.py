"""
Migration e5a9c3b71d46: input_and_output gains user_id.

No database server is needed: upgrade() and downgrade() run against a recording stand-in for alembic's op.

Venue: :7999 (unit).
"""
import importlib.util

import pytest
from alembic.script import ScriptDirectory

from cosa.rest.db.auto_migrate import build_alembic_config
from cosa.rest.db.vector_store_models import InputAndOutput

_REVISION = "e5a9c3b71d46"


class _RecordingOp:
    def __init__( self ):                  self.added, self.dropped = [], []
    def get_bind( self ):                  return self
    def add_column( self, table, column ): self.added.append( ( table, column.name, str( column.type ), column.nullable, column.server_default ) )
    def drop_column( self, table, name ):  self.dropped.append( ( table, name ) )


def _script():
    return ScriptDirectory.from_config( build_alembic_config( database_url=None ) )


def _run( monkeypatch, verb, present ):
    spec   = importlib.util.spec_from_file_location( "mig_io_user", _script().get_revision( _REVISION ).path )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    fake, asked = _RecordingOp(), []
    monkeypatch.setattr( module, "op", fake, raising=True )
    monkeypatch.setattr( module, "inspect", lambda _bind: type( "I", (), { "get_columns": lambda self, table: asked.append( table ) or [ { "name": n } for n in present ] } )() )
    getattr( module, verb )()
    assert asked == [ "input_and_output" ]
    return fake


def test_the_revision_follows_the_trust_drop_and_is_on_the_single_chain_to_head():
    script = _script()
    assert script.get_revision( _REVISION ).down_revision == "c91e4f7a2d38"
    heads = script.get_heads()
    assert len( heads ) == 1, f"the chain forked: {heads!r}"
    chain = { rev.revision for rev in script.walk_revisions( "base", heads[ 0 ] ) }
    assert _REVISION in chain and "c91e4f7a2d38" in chain


@pytest.mark.parametrize( "present, added", [ ( [ "id" ], [ ( "input_and_output", "user_id", "TEXT", True, None ) ] ), ( [ "id", "user_id" ], [] ) ] )
def test_upgrade_adds_the_column_only_when_missing( monkeypatch, present, added ):
    fake = _run( monkeypatch, "upgrade", present )
    assert ( fake.added, fake.dropped ) == ( added, [] )


@pytest.mark.parametrize( "present, dropped", [ ( [ "id", "user_id" ], [ ( "input_and_output", "user_id" ) ] ), ( [ "id" ], [] ) ] )
def test_downgrade_drops_the_column_only_when_there( monkeypatch, present, dropped ):
    fake = _run( monkeypatch, "downgrade", present )
    assert ( fake.dropped, fake.added ) == ( dropped, [] )


def test_the_model_holds_the_column_the_migration_adds():
    column = InputAndOutput.__table__.columns[ "user_id" ]
    assert ( column.nullable, str( column.type ) ) == ( True, "TEXT" )
    assert "user_email" not in InputAndOutput.__table__.columns
