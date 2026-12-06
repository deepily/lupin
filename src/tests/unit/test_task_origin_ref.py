"""
Tests of task_items.origin_ref, the record of which row a copied row came from.

The VM-to-dev ticket copier writes each test-VM row into the dev store once.
These tests cover the migration, the model's unique index and the repository lookup.
They also cover the create door's refusal of a second copy, at the real HTTP door.
"""
import importlib.util
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from cosa.rest import task_priority_firewall as firewall
from cosa.rest.db.auto_migrate import build_alembic_config
from cosa.rest.db.repositories.task_repository import TaskRepository
from cosa.rest.middleware.api_key_auth import authenticated_account_email, require_api_key_or_jwt
from cosa.rest.postgres_models import ORIGIN_REF_MAX_LENGTH, ORIGIN_REF_UNIQUE_INDEX, TaskItem
from cosa.rest.routers import tasks
from tests.unit.test_the_priority_firewall_at_the_real_http_door import settings  # noqa: F401 (fixture)

REVISION      = "391755b0cda9"
DOWN_REVISION = "e5a9c3b71d46"
NOW           = datetime( 2026, 12, 5, 18, 0, tzinfo=timezone.utc )
ORIGIN        = "vm:2f6c1a8e-0000-4000-8000-000000000001"


def script_dir():
    """Ensures: returns the Alembic script directory of the repo."""
    return ScriptDirectory.from_config( build_alembic_config( database_url=None ) )


def migration():
    """Ensures: returns the migration module of this revision, loaded from its file."""
    path   = script_dir().get_revision( REVISION ).path
    spec   = importlib.util.spec_from_file_location( "task_origin_ref_migration", path )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    return module


# ── the chain and the model ─────────────────────────────────────────────────

def test_the_revision_follows_its_parent_on_the_single_chain_to_head():
    script = script_dir()
    assert script.get_revision( REVISION ).down_revision == DOWN_REVISION
    heads = list( script.get_heads() )
    assert len( heads ) == 1, f"the chain forked: {heads!r}"
    chain, node = set(), script.get_revision( heads[ 0 ] )
    while node is not None:
        chain.add( node.revision )
        node = script.get_revision( node.down_revision ) if node.down_revision else None
    assert { REVISION, DOWN_REVISION } <= chain


def test_the_model_and_the_migration_agree_on_the_column_and_the_partial_unique_index():
    module = migration()
    column = TaskItem.__table__.columns[ "origin_ref" ]
    assert column.nullable is True
    assert column.type.length == ORIGIN_REF_MAX_LENGTH == module.COLUMN_LENGTH
    index = next( i for i in TaskItem.__table__.indexes if i.name == ORIGIN_REF_UNIQUE_INDEX )
    assert index.unique is True
    assert [ c.name for c in index.columns ] == [ "origin_ref" ]
    assert str( index.dialect_options[ "postgresql" ][ "where" ] ) == module.ORIGIN_REF_INDEX_WHERE
    assert str( index.dialect_options[ "sqlite" ][ "where" ] ) == module.ORIGIN_REF_INDEX_WHERE
    assert module.INDEX_NAME == ORIGIN_REF_UNIQUE_INDEX


# ── the migration against a live table ──────────────────────────────────────

@pytest.fixture
def scratch( monkeypatch ):
    """Ensures: a scratch SQLite task_items with two rows, and the migration bound to it."""
    engine     = create_engine( "sqlite://" )
    connection = engine.connect()
    connection.execute( text( "CREATE TABLE task_items ( id TEXT PRIMARY KEY, status TEXT )" ) )
    connection.execute( text( "INSERT INTO task_items VALUES ( 'a', 'queued' ), ( 'b', 'done' )" ) )
    connection.commit()
    module = migration()
    monkeypatch.setattr( module, "op", Operations( MigrationContext.configure( connection ) ) )
    yield module, connection
    connection.close()


def present( connection ):
    """Ensures: returns ( has the column, has the index ) for the scratch table."""
    columns = { c[ "name" ] for c in inspect( connection ).get_columns( "task_items" ) }
    indexes = { i[ "name" ] for i in inspect( connection ).get_indexes( "task_items" ) }
    return "origin_ref" in columns, ORIGIN_REF_UNIQUE_INDEX in indexes


def test_the_upgrade_adds_the_column_and_index_and_a_second_upgrade_changes_nothing( scratch ):
    module, connection = scratch
    assert present( connection ) == ( False, False ), "the fixture started dirty"
    module.upgrade()
    assert present( connection ) == ( True, True )
    rows = connection.execute( text( "SELECT id, origin_ref FROM task_items ORDER BY id" ) ).all()
    assert rows == [ ( "a", None ), ( "b", None ) ]
    module.upgrade()
    assert present( connection ) == ( True, True )


def test_the_index_refuses_a_second_copy_of_one_origin_and_ignores_null( scratch ):
    module, connection = scratch
    module.upgrade()
    connection.execute( text( "INSERT INTO task_items VALUES ( 'c', 'queued', NULL ), ( 'd', 'queued', NULL )" ) )
    connection.execute( text( f"INSERT INTO task_items VALUES ( 'e', 'queued', '{ORIGIN}' )" ) )
    with pytest.raises( IntegrityError ):
        connection.execute( text( f"INSERT INTO task_items VALUES ( 'f', 'queued', '{ORIGIN}' )" ) )


def test_the_upgrade_adds_only_the_missing_index_when_the_column_is_already_there( scratch ):
    module, connection = scratch
    connection.execute( text( "ALTER TABLE task_items ADD COLUMN origin_ref VARCHAR(64)" ) )
    module.upgrade()
    assert present( connection ) == ( True, True )


def test_the_downgrade_drops_both_and_a_second_downgrade_changes_nothing( scratch ):
    module, connection = scratch
    module.upgrade()
    module.downgrade()
    assert present( connection ) == ( False, False )
    module.downgrade()
    assert present( connection ) == ( False, False )


def test_both_directions_do_nothing_when_task_items_is_absent( monkeypatch ):
    connection = create_engine( "sqlite://" ).connect()
    module     = migration()
    monkeypatch.setattr( module, "op", Operations( MigrationContext.configure( connection ) ) )
    module.upgrade()
    module.downgrade()
    assert inspect( connection ).get_table_names() == []


# ── the repository lookup ───────────────────────────────────────────────────

def test_find_by_origin_ref_filters_on_the_column_and_asks_for_at_most_one_row():
    session = MagicMock()
    chain   = session.query.return_value.filter.return_value
    chain.one_or_none.return_value = "the row"
    assert TaskRepository( session ).find_by_origin_ref( ORIGIN ) == "the row"
    session.query.assert_called_once_with( TaskItem )
    clause = session.query.return_value.filter.call_args.args[ 0 ]
    assert clause.left.name == "origin_ref"
    assert clause.right.value == ORIGIN


# ── the create door ─────────────────────────────────────────────────────────

ITEM_FIELDS = ( "item_class", "title", "body", "project", "owner_persona", "accountable_manager", "created_by",
                "status", "blocked_by", "next_chase_ts", "gate_class", "priority", "source_qid", "correlation_key",
                "origin_ref" )


def make_item( **fields ):
    """Ensures: returns a real TaskItem built from the create's arguments."""
    values = dict( id=uuid.uuid4(), created_ts=NOW, updated_ts=NOW, title_trimmed=False, blocked_by=[] )
    values.update( { k: v for k, v in fields.items() if k in ITEM_FIELDS } )
    return TaskItem( **values )


@pytest.fixture
def repo( monkeypatch ):
    """
    Point the create door at a fake repository.

    Ensures:
        - the fake's create returns a real TaskItem, and no origin is held
    """
    fake = MagicMock()
    fake.statuses_for_ids.return_value         = {}
    fake.count_created_and_closed.return_value = { "created": 0, "closed": 0 }
    fake.find_by_origin_ref.return_value       = None
    fake.create_item.side_effect               = make_item

    @contextmanager
    def fake_get_db():
        """Ensures: yields a stand-in session."""
        yield MagicMock()

    monkeypatch.setattr( tasks, "get_db", fake_get_db )
    monkeypatch.setattr( tasks, "TaskRepository", lambda session: fake )
    monkeypatch.setattr( firewall, "caller_is_manager_by_bridge", lambda actor, account_email=None, manager_fn=None: False )
    return fake


def create( **extra ):
    """Ensures: posts one P5 create at the real router and returns the response."""
    app = FastAPI()
    app.include_router( tasks.router )
    app.dependency_overrides[ require_api_key_or_jwt ]      = lambda: "test-user"
    app.dependency_overrides[ authenticated_account_email ] = lambda: None
    body = { "item_class": "task", "title": "a copied ticket", "project": "lupin", "created_by": "john 54250c10",
             "priority": "P5", "correlation_key": "epic:unassigned" }
    body.update( extra )
    return TestClient( app, raise_server_exceptions=False ).post( "/api/tasks", json=body )


def test_a_create_with_an_origin_stores_it_and_returns_it( settings, repo ):  # noqa: F811
    r = create( origin_ref=ORIGIN )
    assert r.status_code == 201, r.text
    assert r.json()[ "origin_ref" ] == ORIGIN
    repo.find_by_origin_ref.assert_called_once_with( ORIGIN )
    assert repo.create_item.call_args.kwargs[ "origin_ref" ] == ORIGIN


def test_a_create_without_an_origin_never_looks_one_up_and_returns_null( settings, repo ):  # noqa: F811
    r = create()
    assert r.status_code == 201, r.text
    assert r.json()[ "origin_ref" ] is None
    assert not repo.find_by_origin_ref.called
    assert repo.create_item.call_args.kwargs[ "origin_ref" ] is None


def test_a_second_copy_of_one_origin_is_refused_409_naming_the_first_and_writes_nothing( settings, repo ):  # noqa: F811
    first = make_item( item_class="task", title="t", project="lupin", created_by="x", origin_ref=ORIGIN )
    repo.find_by_origin_ref.return_value = first
    r = create( origin_ref=ORIGIN )
    assert r.status_code == 409, r.text
    assert str( first.id ) in r.json()[ "detail" ]
    assert not repo.create_item.called


def test_a_racing_second_copy_refused_by_the_index_is_a_409( settings, repo ):  # noqa: F811
    message = f'duplicate key value violates unique constraint "{ORIGIN_REF_UNIQUE_INDEX}"'
    repo.create_item.side_effect = IntegrityError( "INSERT", {}, Exception( message ) )
    r = create( origin_ref=ORIGIN )
    assert r.status_code == 409, r.text
    assert "concurrent create" in r.json()[ "detail" ]


@pytest.mark.parametrize( "origin, message", [
    ( ORIGIN, 'new row violates check constraint "ck_task_items_blocked_requires_chase_ts"' ),
    ( None,   f'duplicate key value violates unique constraint "{ORIGIN_REF_UNIQUE_INDEX}"' ),
] )
def test_any_other_integrity_failure_is_not_disguised_as_a_repeat_copy( settings, repo, origin, message ):  # noqa: F811
    repo.create_item.side_effect = IntegrityError( "INSERT", {}, Exception( message ) )
    r = create( origin_ref=origin )
    assert r.status_code == 500


@pytest.mark.parametrize( "origin", [ "", "v" * ( ORIGIN_REF_MAX_LENGTH + 1 ) ] )
def test_an_empty_or_overlong_origin_is_refused_422_before_any_read( settings, repo, origin ):  # noqa: F811
    r = create( origin_ref=origin )
    assert r.status_code == 422, r.text
    assert not repo.find_by_origin_ref.called


# ── step 7.1: the query filters ─────────────────────────────────────────────

def where_clause( **filters ):
    """Ensures: returns the Postgres filter clause the shared helper builds."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.orm import Query
    query = TaskRepository._apply_scalar_filters( Query( TaskItem ), *( [ None ] * 9 ), **filters )
    sql   = str( query.statement.compile( dialect=postgresql.dialect(), compile_kwargs={ "literal_binds": True } ) )
    return sql.split( "WHERE", 1 )[ 1 ] if "WHERE" in sql else ""


def test_origin_ref_is_an_exact_match_on_the_column_never_a_prefix():
    assert where_clause( origin_ref=ORIGIN ).strip() == f"task_items.origin_ref = '{ORIGIN}'"


def test_created_since_bounds_created_ts_inclusively_and_not_updated_ts():
    assert where_clause( created_since=NOW ).strip() == "task_items.created_ts >= '2026-12-05 18:00:00+00:00'"


def test_neither_filter_adds_a_clause_when_absent():
    assert where_clause() == ""


@pytest.mark.parametrize( "method", [ "query_tasks", "count_tasks", "count_tasks_by_status", "count_tasks_by_priority", "count_tasks_by_project" ] )
def test_every_public_query_and_count_forwards_both_filters_to_the_shared_helper( monkeypatch, method ):
    seen = {}
    def helper( query, *args, **kwargs ):
        """Ensures: records the filters it was given and returns the query."""
        seen.update( kwargs )
        return query
    monkeypatch.setattr( TaskRepository, "_apply_scalar_filters", staticmethod( helper ) )
    monkeypatch.setattr( TaskRepository, "_apply_owed_filter", staticmethod( lambda q, *a: q ) )
    session = MagicMock()
    getattr( TaskRepository( session ), method )( owner_persona="mr radio", origin_ref=ORIGIN, created_since=NOW )
    assert ( seen[ "origin_ref" ], seen[ "created_since" ] ) == ( ORIGIN, NOW )


def test_the_unscoped_guard_counts_with_both_filters_so_it_measures_the_payload_it_guards( monkeypatch ):
    counted = {}
    monkeypatch.setattr( TaskRepository, "count_tasks", lambda self, **kw: counted.update( kw ) or 0 )
    monkeypatch.setattr( TaskRepository, "_apply_owed_filter", staticmethod( lambda q, *a: q ) )
    TaskRepository( MagicMock() ).query_tasks( origin_ref=ORIGIN, created_since=NOW )
    assert ( counted[ "origin_ref" ], counted[ "created_since" ] ) == ( ORIGIN, NOW )
