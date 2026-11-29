"""
The clean-up script's row conditions, run on rows in an in-memory SQLite database.

Each rule gets rows it must select and, for each condition, one row that only that condition leaves out.
Removing a condition then selects its row. SQLite is not Postgres, so two operators are rewritten:
`~` becomes `REGEXP`, and the row-value list after `IN` becomes `IN ( VALUES ... )`. A JSON boolean
is stored as the text Postgres returns for it. No test touches a real database.
"""

import dataclasses
import importlib.util
import json
import os
import re
import sys

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

SCRIPT = os.path.join( os.environ[ "LUPIN_ROOT" ], "src", "scripts", "cleanup_test_made_rows.py" )
spec   = importlib.util.spec_from_file_location( "cleanup_conditions", SCRIPT )
cl     = importlib.util.module_from_spec( spec )
sys.modules[ spec.name ] = cl   # a dataclass resolves its annotations through sys.modules
spec.loader.exec_module( cl )

RULE = { rule.table : rule for rule in cl.RULES }
UID  = "46d9bd4a-fefb-48e1-bfaa-f21806327797"


def proxy( job="swe-0a1b2c3d", meta=None, **changes ):
    """A proxy_decisions row as the dry run writes it, with the named fields changed."""
    metadata = { "dry_run" : "true", "classified" : "true", "job_id" : job, **( meta or {} ) }
    return { "domain" : "swe", "data_origin" : "synthetic_generated", "action" : "suggest", "ratification_state" : "pending",
             "ratified_by" : None, "metadata_json" : json.dumps( metadata ), "sender_id" : f"swe.lead@lupin.deepily.ai#{job}",
             "reason" : "Dry-run classifier: testing (0.95)", **changes }


def audit( **changes ):
    return { "event_type" : "admin_user_delete", "email" : "admin@test.com", "ip_address" : "127.0.0.1", "success" : 1,
             "details" : json.dumps( { "message" : f"Admin deleted user regular@test.com (ID: {UID})" } ), **changes }


def smoke( kind="task/medium", message="[LUPIN] Normal priority test message", **changes ):
    return { "input_type" : "notification", "solution_path_wo_root" : None, "input" : f"NOTIFICATION: {kind}",
             "output_raw" : message, "output_final" : f"[claude_code] {message}", **changes }


def trust( **changes ):
    return { "domain" : "swe", "user_email" : "st-0a1b2c3d@swe.deepily.ai", "total_decisions" : 1,
             "successful_decisions" : 1, "rejected_decisions" : 0, "trust_level" : 1, **changes }


# table : ( rows the rule selects, rows each left out by one condition )
ROWS = {
    "proxy_decisions" : ( { "dry" : proxy() }, {
        "domain"          : proxy( domain="devops" ),
        "origin"          : proxy( data_origin="organic" ),
        "action"          : proxy( action="shadow" ),
        "answered"        : proxy( ratification_state="approved" ),
        "ratified_by"     : proxy( ratified_by="someone@deepily.ai" ),
        "not_dry_run"     : proxy( meta={ "dry_run" : "false" } ),
        "not_classified"  : proxy( meta={ "classified" : "false" } ),
        "queued_job"      : proxy( job="swe-0a1b2c3d::50c73ba7-36dd-4eaf-a7e2-63256252c84f" ),
        "other_sender"    : proxy( sender_id="swe.lead@lupin.deepily.ai#swe-ffffffff" ),
        "other_reason"    : proxy( reason="Looks like testing" ),
        "in_job_history"  : proxy( job="swe-11111111" ),
    } ),
    "auth_audit_log" : ( { "deleted" : audit() }, {
        "event"   : audit( event_type="admin_user_update" ),
        "email"   : audit( email="admin@deepily.ai" ),
        "ip"      : audit( ip_address="172.19.0.1" ),
        "failed"  : audit( success=0 ),
        "target"  : audit( details=json.dumps( { "message" : f"Admin deleted user other@test.com (ID: {UID})" } ) ),
    } ),
    "input_and_output" : ( {
        "normal"  : smoke(),
        "urgent"  : smoke( "alert/high", "High priority urgent message" ),
        "another" : smoke( "progress/medium", "[COSA] Another normal message" ),
    }, {
        "type"     : smoke( input_type="go to math" ),
        "solution" : smoke( solution_path_wo_root="/src/conf/x.json" ),
        "pairing"  : smoke( "alert/high" ),
    } ),
    "trust_states" : ( { "approved" : trust(), "rejected" : trust( successful_decisions=0, rejected_decisions=1 ) }, {
        "domain"    : trust( domain="devops" ),
        "address"   : trust( user_email="someone@deepily.ai" ),
        "two_total" : trust( total_decisions=2 ),
        "two_sum"   : trust( rejected_decisions=1 ),
        "level"     : trust( trust_level=2 ),
        "real_user" : trust( user_email="st-99999999@swe.deepily.ai" ),
    } ),
}
OTHER_TABLES = { "job_history" : [ { "id_hash" : "swe-11111111::50c73ba7" } ], "users" : [ { "email" : "st-99999999@swe.deepily.ai" } ] }


def conditions( where ):
    """Split a condition at each `AND` outside brackets and quotes."""
    parts, depth, quoted, start = [], 0, False, 0
    for found in re.finditer( r"'|\(|\)|\bAND\b", where ):
        token = found.group()
        if token == "'": quoted = not quoted
        elif quoted: continue
        elif token == "(": depth += 1
        elif token == ")": depth -= 1
        elif depth == 0:
            parts.append( where[ start : found.start() ].strip() )
            start = found.end()
    return parts + [ where[ start: ].strip() ]


def selected( table, where ):
    """Return the names of the rows the script's own select returns for this condition."""
    engine = sa.create_engine( "sqlite://" )
    sa.event.listen( engine, "connect", lambda raw, _: raw.create_function( "regexp", 2, lambda pattern, value: re.search( pattern, value or "" ) is not None ) )
    wanted, left_out = ROWS[ table ]
    tables = { table : [ { "id" : name, **row } for name, row in { **wanted, **left_out }.items() ], **OTHER_TABLES }
    where  = where.replace( " ~ ", " REGEXP " ).replace( " IN (", " IN ( VALUES" )
    with engine.begin() as conn:
        for name, rows in tables.items():
            columns = list( rows[ 0 ] )
            conn.execute( sa.text( f"CREATE TABLE {name} ( {', '.join( columns )} )" ) )
            conn.execute( sa.text( f"INSERT INTO {name} VALUES ( {', '.join( ':' + c for c in columns )} )" ), rows )
    with Session( engine ) as session:
        return set( cl.matching_ids( session, dataclasses.replace( RULE[ table ], where=where ) ) )


def test_every_rule_has_rows_here():
    assert set( ROWS ) == set( RULE )


@pytest.mark.parametrize( "table", list( ROWS ) )
def test_a_rule_selects_its_rows_and_no_other( table ):
    assert selected( table, RULE[ table ].where ) == set( ROWS[ table ][ 0 ] )


@pytest.mark.parametrize( "table", list( ROWS ) )
def test_removing_any_one_condition_selects_a_row_it_left_out( table ):
    parts = conditions( RULE[ table ].where )
    assert len( parts ) >= 3
    unguarded = [ part for index, part in enumerate( parts )
                  if selected( table, " AND ".join( parts[ :index ] + parts[ index + 1: ] ) ) == set( ROWS[ table ][ 0 ] ) ]
    assert unguarded == []
