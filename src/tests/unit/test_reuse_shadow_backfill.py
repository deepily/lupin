"""
Tests for the shadow audit backfill, which queues a seeded draw of recent lookups.

Rick ruled it on 4 December 2026: 60 lookups from the last 7 days, a fixed seed, the picks written to a file.
"""
import datetime
import io
import json

import pytest

from cosa.repo.symindex.candidates import shadow_audit as sa
from lupin_mcp import reuse_ledger
from lupin_mcp import reuse_shadow as rs
from lupin_mcp import reuse_shadow_backfill as bf
from lupin_mcp import reuse_tools

UTC   = datetime.timezone.utc
NOW   = datetime.datetime( 2026, 12, 4, 19, 0, tzinfo=UTC )
WEEK  = NOW - datetime.timedelta( days=7 )


def call( rid, ts, tool="check_exists", **extra ):
    """One call-log record."""
    return { "tool": tool, "receipt_id": rid, "ts": ts, **extra }


def at( days_ago ):
    """An ISO time stamp days_ago before the fixed clock."""
    return ( NOW - datetime.timedelta( days=days_ago ) ).isoformat()


def shortlist_receipt( need, manifest="gen-1", index="idx-1", **extra ):
    """A stored check_exists receipt that reuse_shadow.audit_inputs accepts."""
    return { "tool": "check_exists", "query": need, "language": "py", "index_sha": index, "verdict": "NEW",
             "candidate_stage": { "manifest_hash": manifest, "ids": [ "a", "b" ] }, **extra }


def loader_of( receipts ):
    """A receipt loader over a dict; an id it lacks loads as None."""
    return lambda rid: receipts.get( rid )


def pending_needs( data ):
    """The needs in the audit queue, sorted, with their known-miss marker."""
    return sorted( ( item[ "need" ], item[ "known_miss" ] ) for item in ( json.loads( p.read_text() ) for p in ( data / "shadow-pending" ).glob( "*.json" ) ) )


class TestWindow:
    """Which call-log records count as a lookup inside the window."""

    def test_only_check_exists_calls_with_a_receipt_no_error_and_an_aware_ts_in_the_window_count( self ):
        records = [
            call( "keep-b", at( 1 ) ), call( "keep-a", at( 6.9 ) ), call( "keep-b", at( 2 ) ),
            call( "edge-since", WEEK.isoformat() ), call( "edge-until", NOW.isoformat() ),
            call( "too-old", at( 7.1 ) ), call( "future", ( NOW + datetime.timedelta( seconds=1 ) ).isoformat() ),
            call( "other-tool", at( 1 ), tool="fetch_similar" ), call( None, at( 1 ) ), call( "errored", at( 1 ), error="UNKNOWN_ENTRY" ),
            { "tool": "check_exists", "receipt_id": "no-ts" }, call( "ts-not-text", 12 ), call( "ts-garbled", "yesterday" ),
            call( "naive", "2026-12-03T12:00:00" ),
        ]
        assert bf.lookups_in_window( records, WEEK, NOW ) == [ "edge-since", "edge-until", "keep-a", "keep-b" ]

    def test_an_empty_log_gives_an_empty_window( self ):
        assert bf.lookups_in_window( [], WEEK, NOW ) == []


class TestPopulation:
    """Which lookups a backfill may draw."""

    def test_each_reason_to_leave_a_lookup_out_is_counted_and_the_rest_keep_receipt_id_order( self, tmp_path ):
        sa.enqueue_pending( tmp_path, "queued already", "py", "gen-1", "idx-1", { }, "2026-12-01" )
        receipts = {
            "r1": shortlist_receipt( "first" ), "r2": shortlist_receipt( "sweep only", sweep_only=True ),
            "r3": shortlist_receipt( "queued already" ), "r4": shortlist_receipt( "first" ),
            "r5": shortlist_receipt( "second" ), "r6": { **shortlist_receipt( "stage failed" ), "candidate_stage": { "error": "x" } },
        }
        population, skipped = bf.audit_population( tmp_path, [ "r0", "r1", "r2", "r3", "r4", "r5", "r6" ], loader_of( receipts ) )
        assert [ rid for rid, _ in population ] == [ "r1", "r5" ]
        assert population[ 0 ][ 1 ] == rs.audit_inputs( receipts[ "r1" ] ), "the queue gets the live sampler's own inputs"
        assert skipped == { "unreadable": 1, "not_a_shortlist_answer": 2, "held": 1, "repeat": 1 }

    def test_an_audited_lookup_is_held_and_left_out( self, tmp_path ):
        sa.enqueue_pending( tmp_path, "done", "py", "gen-1", "idx-1", { "verdict": "NEW", "candidate_ids": [] }, "2026-12-01" )
        sa.run_pending( tmp_path, lambda need: { "verdict": "NEW", "causal_ids": [] }, "2026-12-02" )
        assert sa.pending_count( tmp_path ) == 0
        population, skipped = bf.audit_population( tmp_path, [ "r1" ], loader_of( { "r1": shortlist_receipt( "done" ) } ) )
        assert ( population, skipped[ "held" ] ) == ( [], 1 )


class TestIsHeld:
    """shadow_audit.is_held: the queue file or the audit receipt."""

    def test_neither_queued_nor_audited_is_not_held( self, tmp_path ):
        assert sa.is_held( tmp_path, "n1", "gen-1", "idx-1" ) is False

    def test_a_queued_lookup_is_held_and_a_different_exclusion_is_a_different_lookup( self, tmp_path ):
        sa.enqueue_pending( tmp_path, "n1", "py", "gen-1", "idx-1", { }, "2026-12-01" )
        assert sa.is_held( tmp_path, "n1", "gen-1", "idx-1" ) is True
        assert sa.is_held( tmp_path, "n1", "gen-1", "idx-1", exclude_id="idx.d1" ) is False
        assert sa.is_held( tmp_path, "n1", "gen-2", "idx-1" ) is False


class TestDraw:
    """The seeded draw."""

    def test_one_seed_over_one_population_gives_one_draw( self ):
        ids = [ f"r{n:03d}" for n in range( 200 ) ]
        assert bf.draw( ids, 60, 7 ) == bf.draw( ids, 60, 7 ) and len( set( bf.draw( ids, 60, 7 ) ) ) == 60
        assert bf.draw( ids, 60, 7 ) != bf.draw( ids, 60, 8 )

    def test_a_population_smaller_than_the_count_is_drawn_whole( self ):
        assert sorted( bf.draw( [ "a", "b", "c" ], 60, 1 ) ) == [ "a", "b", "c" ]


class TestBackfill:
    """The draw file and the queue."""

    def world( self, n=10 ):
        """n lookups inside the window, each with a shortlist receipt."""
        records  = [ call( f"r{i:02d}", at( 1 + i / 10 ) ) for i in range( n ) ]
        receipts = { f"r{i:02d}": shortlist_receipt( f"need {i:02d}" ) for i in range( n ) }
        return records, loader_of( receipts )

    def test_the_draw_file_holds_the_seed_the_window_the_population_and_the_picks_and_the_picks_queue_as_random_samples( self, tmp_path ):
        records, load = self.world()
        summary = bf.backfill( tmp_path, records, NOW, 4, 7, 42, load )
        written = json.loads( open( summary[ "draw_file" ] ).read() )
        assert summary[ "draw_file" ].endswith( "shadow-audit/backfill-20261204T190000-seed42.json" )
        assert ( written[ "seed" ], written[ "count" ], written[ "days" ] ) == ( 42, 4, 7 )
        assert ( written[ "since" ], written[ "until" ] ) == ( WEEK.isoformat(), NOW.isoformat() )
        assert written[ "population_ids" ] == [ f"r{i:02d}" for i in range( 10 ) ]
        assert written[ "picks" ] == bf.draw( written[ "population_ids" ], 4, 42 ), "the file alone repeats the draw"
        picked_needs = sorted( ( f"need {rid[ 1: ]}", False ) for rid in written[ "picks" ] )
        assert pending_needs( tmp_path ) == picked_needs, "every pick queued, none as a known miss"
        assert ( summary[ "population" ], summary[ "picked" ], summary[ "queued" ], summary[ "queue_full" ] ) == ( 10, 4, 4, 0 )
        assert not list( ( tmp_path / "receipts" ).glob( "shadow-lookups-*.log" ) ), "the day's lookup count is untouched"

    def test_the_queued_on_date_is_the_run_date( self, tmp_path ):
        records, load = self.world( 1 )
        bf.backfill( tmp_path, records, NOW, 60, 7, 1, load )
        assert [ json.loads( p.read_text() )[ "queued_on" ] for p in ( tmp_path / "shadow-pending" ).glob( "*.json" ) ] == [ "2026-12-04" ]

    def test_a_second_run_draws_only_what_the_first_left_and_writes_its_own_file( self, tmp_path ):
        records, load = self.world()
        first  = bf.backfill( tmp_path, records, NOW, 4, 7, 42, load )
        second = bf.backfill( tmp_path, records, NOW + datetime.timedelta( seconds=1 ), 60, 7, 42, load )
        assert ( second[ "population" ], second[ "skipped" ][ "held" ], second[ "queued" ] ) == ( 6, 4, 6 )
        assert first[ "draw_file" ] != second[ "draw_file" ] and sa.pending_count( tmp_path ) == 10

    def test_the_queue_cap_refuses_the_rest_and_counts_them( self, tmp_path ):
        records, load = self.world()
        summary = bf.backfill( tmp_path, records, NOW, 5, 7, 3, load, max_pending=2 )
        assert ( summary[ "queued" ], summary[ "queue_full" ] ) == ( 2, 3 ) and sa.pending_count( tmp_path ) == 2

    def test_a_dry_run_writes_nothing_and_queues_nothing( self, tmp_path ):
        records, load = self.world()
        summary = bf.backfill( tmp_path, records, NOW, 4, 7, 42, load, dry_run=True )
        assert ( summary[ "picked" ], summary[ "queued" ], summary[ "draw_file" ] ) == ( 4, 0, None )
        assert not ( tmp_path / "shadow-audit" ).exists() and not ( tmp_path / "shadow-pending" ).exists()

    def test_a_draw_file_of_the_same_second_and_seed_is_never_overwritten( self, tmp_path ):
        records, load = self.world()
        bf.backfill( tmp_path, records, NOW, 1, 7, 42, load )
        with pytest.raises( FileExistsError ): bf.backfill( tmp_path, records, NOW, 1, 7, 42, load )


class TestReceiptLoader:
    """The live loader wraps reuse_tools.load_receipt."""

    def test_a_missing_receipt_loads_as_none( self, tmp_path ):
        assert bf.receipt_loader( tmp_path )( "0123456789abcdef" ) is None

    def test_a_checked_receipt_is_returned_and_the_loader_reads_the_given_data_folder( self, tmp_path, monkeypatch ):
        seen = []
        monkeypatch.setattr( reuse_tools, "load_receipt", lambda ctx, rid: seen.append( ( ctx.data, rid ) ) or { "id": rid } )
        assert bf.receipt_loader( tmp_path )( "r1" ) == { "id": "r1" } and seen == [ ( tmp_path, "r1" ) ]


class TestMain:
    """The command line."""

    @pytest.fixture
    def data( self, tmp_path, monkeypatch ):
        """The data folder is a temporary folder, and the ledger file does not exist."""
        monkeypatch.setattr( reuse_tools, "data_dir", lambda root: tmp_path / "data" )
        monkeypatch.setattr( reuse_ledger, "ledger_path", lambda root: tmp_path / "no-ledger.jsonl" )
        return tmp_path / "data"

    def run( self, argv, reader=lambda key: "true", **extra ):
        """Run main and return ( code, stdout, stderr )."""
        out, err = io.StringIO(), io.StringIO()
        code = bf.main( argv, environ={ "LUPIN_ROOT": "/repo" }, now=NOW, out=out, err=err, reader=reader, **extra )
        return code, out.getvalue(), err.getvalue()

    def log( self, data, records ):
        """Write one call-log file."""
        ( data / "call-log" ).mkdir( parents=True )
        ( data / "call-log" / "abcd1234.jsonl" ).write_text( "".join( json.dumps( r ) + "\n" for r in records ) + "not json\n" )

    def test_switched_off_reads_nothing_and_exits_3( self, data ):
        code, out, _err = self.run( [ "--seed", "1" ], reader=lambda key: "false" )
        assert ( code, json.loads( out ) ) == ( bf.EXIT_DISABLED, { "ran": False, "reason": "switched off" } ) and not data.exists()

    def test_the_switch_read_is_the_audits_own_key( self, data ):
        keys = []
        self.run( [ "--seed", "1" ], reader=lambda key: keys.append( key ) or "false" )
        assert keys == [ rs.ENABLED_KEY ]

    def test_no_call_log_exits_1_with_the_path( self, data ):
        code, _out, err = self.run( [ "--seed", "1" ] )
        assert code == bf.EXIT_FAILED and str( data / "call-log" ) in err

    def test_the_defaults_are_sixty_lookups_over_seven_days_and_the_draw_is_queued( self, data ):
        self.log( data, [ call( "r1", at( 1 ) ), call( "r2", at( 8 ) ) ] )
        code, out, _err = self.run( [ "--seed", "5" ], load=loader_of( { "r1": shortlist_receipt( "n1" ), "r2": shortlist_receipt( "n2" ) } ) )
        summary = json.loads( out )
        assert code == bf.EXIT_OK and ( summary[ "count" ], summary[ "days" ], summary[ "population" ], summary[ "queued" ] ) == ( 60, 7, 1, 1 )
        assert pending_needs( data ) == [ ( "n1", False ) ] and summary[ "draw_file" ].startswith( str( data ) )

    def test_dry_run_and_explicit_count_and_days_are_passed_through( self, data ):
        self.log( data, [ call( "r1", at( 1 ) ), call( "r2", at( 8 ) ) ] )
        code, out, _err = self.run( [ "--seed", "5", "--count", "3", "--days", "14", "--dry-run" ],
                                    load=loader_of( { "r1": shortlist_receipt( "n1" ), "r2": shortlist_receipt( "n2" ) } ) )
        summary = json.loads( out )
        assert code == bf.EXIT_OK and ( summary[ "count" ], summary[ "days" ], summary[ "population" ], summary[ "draw_file" ] ) == ( 3, 14, 2, None )
        assert not ( data / "shadow-pending" ).exists()

    def test_the_live_loader_and_the_live_queue_cap_are_used_when_none_is_given( self, data, monkeypatch ):
        self.log( data, [ call( "r1", at( 1 ) ) ] )
        caps = []
        monkeypatch.setattr( rs, "pending_cap", lambda path: caps.append( path ) or 0 )
        monkeypatch.setattr( reuse_tools, "load_receipt", lambda ctx, rid: shortlist_receipt( "n1" ) )
        summary = json.loads( self.run( [ "--seed", "5" ] )[ 1 ] )
        assert ( summary[ "queued" ], summary[ "queue_full" ] ) == ( 0, 1 ), "a cap of 0 queues nothing"
        assert caps == [ data.parent / "no-ledger.jsonl" ]

    @pytest.mark.parametrize( "argv", [ [ "--seed", "1", "--count", "0" ], [ "--seed", "1", "--days", "0" ], [ "--count", "3" ] ] )
    def test_a_missing_seed_or_a_count_or_days_below_one_is_a_usage_error( self, data, argv ):
        with pytest.raises( SystemExit ) as caught: self.run( argv )
        assert caught.value.code == 2

    def test_the_process_defaults_are_read_when_nothing_is_passed( self, data, monkeypatch ):
        monkeypatch.setenv( "LUPIN_ROOT", "/repo" )
        monkeypatch.setattr( "sys.stdout", io.StringIO() )
        assert bf.main( [ "--seed", "1" ], reader=lambda key: "false" ) == bf.EXIT_DISABLED
