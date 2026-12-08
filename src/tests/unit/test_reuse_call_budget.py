"""
The call budget on check_exists: a hard ceiling on HTTP attempts to Jev, retries included.

Why it exists: the sweep asks Jev once per sendable index entry, about 7,700 of them.
Each entry may be tried three times, and each try retried again on a 429 or 529.
The worst case was about 92,000 HTTP calls. Rick ruled a hard cap of 8,000 for the first live run.

Every HTTP door here is a counting stand-in for jev_transport._post. No real key is used and no
network is touched.
"""
import json
import threading

import pytest

from cosa.repo.doc_lint import jev_transport
from lupin_mcp import reuse_tools as rt
from tests.unit.symindex_helpers import make_lupin_repo


NEED = "read an RSS feed and return articles"
UNRELATED = { "answers": { "fit": { "choice": "unrelated", "probabilities": { "reuse": 0.05, "extend": 0.05, "unrelated": 0.9 } } } }


@pytest.fixture( autouse=True )
def fake_key( monkeypatch ):
    """A fake key so the live transport is built, and no real sleeping between retries."""
    monkeypatch.setenv( jev_transport.KEY_VARIABLE, "fake-key-for-budget-tests" )
    monkeypatch.setattr( jev_transport.time, "sleep", lambda s: None )

    def no_real_http( *args ): raise AssertionError( "a test reached the real HTTP door; give it a counting door" )
    monkeypatch.setattr( jev_transport, "_post", no_real_http )


@pytest.fixture
def env( tmp_path ):
    root = make_lupin_repo( tmp_path )
    return root, tmp_path / "data", tmp_path / "out"


def make_ctx( env, **kw ):
    root, data, out = env
    return rt.ReuseContext( root, data, out_dir=out, **kw )


def live_ctx( env, call_budget ):
    """Ensures: returns an unpacked context holding its own live transport."""
    return make_ctx( env, call_budget=call_budget, transport=rt.LiveJevTransport( budget=jev_transport.CallBudget( call_budget ) ) )


def counting_door( monkeypatch, status=200 ):
    """Replace the one HTTP function; returns the list that records every attempt."""
    seen = []
    lock = threading.Lock()
    def door( url, headers, body, timeout ):
        with lock: seen.append( body )
        return status, json.dumps( UNRELATED ) if status == 200 else "busy"
    monkeypatch.setattr( jev_transport, "_post", door )
    return seen


def test_the_budget_counts_up_to_its_limit_then_refuses_without_counting():
    budget = jev_transport.CallBudget( 3 )
    for _ in range( 3 ): budget.take()
    assert budget.used == 3 and budget.spent
    with pytest.raises( jev_transport.JevBudgetSpent ): budget.take()
    assert budget.used == 3


def test_many_threads_never_take_more_than_the_limit():
    budget, took, lock = jev_transport.CallBudget( 50 ), [], threading.Lock()
    def grab():
        try: budget.take(); ok = True
        except jev_transport.JevBudgetSpent: ok = False
        with lock: took.append( ok )
    threads = [ threading.Thread( target=grab ) for _ in range( 200 ) ]
    for t in threads: t.start()
    for t in threads: t.join()
    assert sum( took ) == 50 and budget.used == 50


class GatedBudget( jev_transport.CallBudget ):
    """
    A budget whose every read waits for a second thread, so a missing lock shows itself.

    Both threads reach the read before either writes unless the lock keeps one of them out. The gate
    times out so the locked case does not hang: the first thread gives up waiting and carries on.
    """

    gate = None

    @property
    def used( self ):
        value = self._used
        try: self.gate.wait()
        except threading.BrokenBarrierError: pass
        return value

    @used.setter
    def used( self, value ): self._used = value


def test_the_check_and_the_count_cannot_interleave_between_two_threads():
    """Two threads forced to read together may not both take the one attempt."""
    GatedBudget.gate = threading.Barrier( 2, timeout=0.3 )
    budget, took, lock = GatedBudget( 1 ), [], threading.Lock()
    def grab():
        try: budget.take(); ok = True
        except jev_transport.JevBudgetSpent: ok = False
        with lock: took.append( ok )
    threads = [ threading.Thread( target=grab ) for _ in range( 2 ) ]
    for t in threads: t.start()
    for t in threads: t.join()
    assert sorted( took ) == [ False, True ], f"both threads took the one attempt: {took}"


@pytest.mark.parametrize( "bad", [ 0, -1, 2.5, "5", True, None ] )
def test_a_budget_that_is_not_a_positive_integer_is_refused( bad ):
    with pytest.raises( ValueError ): jev_transport.CallBudget( bad )


def test_every_retry_of_a_busy_server_takes_one_from_the_budget():
    """The retry loop inside send is counted, and an attempt over the limit makes no HTTP."""
    posted = []
    def busy( url, headers, body, timeout ): posted.append( 1 ); return 429, "busy"
    budget = jev_transport.CallBudget( 3 )
    with pytest.raises( jev_transport.JevBudgetSpent ):
        jev_transport.send( b"{}", post_fn=busy, sleep_fn=lambda s: None, environ={ jev_transport.KEY_VARIABLE: "k" }, budget=budget )
    assert len( posted ) == 3 and budget.used == 3


def test_a_send_without_a_budget_is_unchanged():
    posted = []
    def busy( url, headers, body, timeout ): posted.append( 1 ); return 429, "busy"
    with pytest.raises( jev_transport.JevCallError ):
        jev_transport.send( b"{}", post_fn=busy, sleep_fn=lambda s: None, environ={ jev_transport.KEY_VARIABLE: "k" } )
    assert len( posted ) == jev_transport.MAX_ATTEMPTS


def test_a_sweep_stops_at_the_budget_and_reports_the_rest_as_not_checked( env, monkeypatch ):
    seen = counting_door( monkeypatch )
    r = rt.check_exists_impl( NEED, live_ctx( env, 2 ), language="all" )
    assert len( seen ) == 2
    assert r[ "stats" ][ "attempts" ] == 2 and r[ "stats" ][ "call_budget" ] == 2
    assert r[ "stats" ][ "not_checked" ] == 1 and len( r[ "missing" ] ) == 1


def test_a_fetch_similar_sweep_stopped_by_its_budget_says_budget_spent_not_call_failed( env, monkeypatch ):
    """No call failed, so the cause must not say one did."""
    counting_door( monkeypatch )
    r = rt.fetch_similar_impl( "cosa.feeds.parse_feed", live_ctx( env, 1 ), language="all" )
    assert r[ "uncertain" ] == "BUDGET_SPENT" and r[ "causes" ] == [ "BUDGET_SPENT" ] and r[ "stats" ][ "failed" ] == 0 and r[ "stats" ][ "not_checked" ] >= 1


def test_an_unreached_entry_is_never_reported_as_new( env, monkeypatch ):
    """An entry left unasked makes the verdict uncertain; the control run with room says new."""
    counting_door( monkeypatch )
    cut = rt.check_exists_impl( NEED, live_ctx( env, 2 ), language="all" )
    assert ( cut[ "verdict" ], cut[ "cause" ] ) == ( "UNCERTAIN_READ_SOURCE", "BUDGET_SPENT" )
    assert cut[ "shortlist" ] == []
    full = rt.check_exists_impl( NEED + " [control]", live_ctx( env, 100 ), language="all" )
    assert full[ "verdict" ] == "UNCERTAIN_READ_SOURCE" and full[ "stats" ][ "not_checked" ] == 0


def test_when_every_call_fails_and_retries_the_attempts_still_stop_at_the_budget( env, monkeypatch ):
    """Without a budget this is 36 HTTP calls for three entries; with one it stops at the limit."""
    seen = counting_door( monkeypatch, status=429 )
    r = rt.check_exists_impl( NEED, live_ctx( env, 5 ), language="all" )
    assert len( seen ) == 5
    assert r[ "stats" ][ "attempts" ] == 5
    assert r[ "verdict" ] == "UNCERTAIN_READ_SOURCE"


def test_cache_hits_cost_nothing_and_are_still_served_after_the_budget_is_spent( env, monkeypatch ):
    counting_door( monkeypatch )
    first = rt.check_exists_impl( NEED, live_ctx( env, 100 ), language="all" )
    assert first[ "stats" ][ "attempts" ] == 3
    seen = counting_door( monkeypatch )
    again = rt.run_question( live_ctx( env, 1 ), "check_exists", NEED, NEED, write=False, language="all" )      # not stored: the same inputs would return the first receipt
    assert seen == [] and again[ "stats" ][ "attempts" ] == 0 and again[ "stats" ][ "cache_hits" ] == 3
    assert again[ "verdict" ] == "UNCERTAIN_READ_SOURCE"


def test_a_budget_above_the_hard_cap_is_refused_never_clamped( env ):
    assert rt.CALL_BUDGET_CAP == 9000 and rt.DEFAULT_CALL_BUDGET == 9000
    make_ctx( env, call_budget=9000 )
    for bad in ( 9001, 0, -5, "100", True, 2.5 ):
        with pytest.raises( rt.ReuseError ) as e: make_ctx( env, call_budget=bad )
        assert e.value.name == "BAD_BUDGET"


def test_the_environment_variable_sets_the_budget_and_a_bad_value_is_loud( env, monkeypatch ):
    monkeypatch.delenv( rt.BUDGET_VARIABLE, raising=False )
    assert rt.context_from_environment( env[ 0 ] ).call_budget == 9000
    monkeypatch.setenv( rt.BUDGET_VARIABLE, "" )
    assert rt.context_from_environment( env[ 0 ] ).call_budget == 9000
    monkeypatch.setenv( rt.BUDGET_VARIABLE, "250" )
    assert rt.context_from_environment( env[ 0 ] ).call_budget == 250
    for bad in ( "9001", "0", "-3", "many", "2.5" ):
        monkeypatch.setenv( rt.BUDGET_VARIABLE, bad )
        with pytest.raises( rt.ReuseError ) as e: rt.context_from_environment( env[ 0 ] )
        assert e.value.name == "BAD_BUDGET"


def test_a_live_transport_without_a_budget_reports_zero_attempts_and_is_not_limited( env, monkeypatch ):
    """A context builds a budget only for its own transport; an injected one is left alone."""
    seen = counting_door( monkeypatch )
    transport = rt.LiveJevTransport()
    r = rt.check_exists_impl( NEED, make_ctx( env, transport=transport, call_budget=1 ), language="all" )
    assert len( seen ) == 3 and r[ "stats" ][ "attempts" ] == 0 and r[ "stats" ][ "not_checked" ] == 0


def reconciled( stats ):
    """Every entry is answered, failed or not checked, and the attempts add up."""
    assert stats[ "entries" ] == stats[ "answered" ] + stats[ "failed" ] + stats[ "not_checked" ]
    assert stats[ "attempts" ] == stats[ "attempts_answered" ] + stats[ "attempts_failed" ]
    assert stats[ "attempts_failed" ] == sum( f[ "attempts" ] for f in stats[ "failed_attempts" ] )
    assert len( stats[ "failed_attempts" ] ) == stats[ "failed" ]


def test_the_tally_counts_one_threads_attempts_apart_from_the_others():
    budget, counts = jev_transport.CallBudget( 100 ), {}
    def work( name, n ):
        budget.begin_tally()
        for _ in range( n ): budget.take()
        counts[ name ] = budget.end_tally()
    threads = [ threading.Thread( target=work, args=( f"t{ i }", i + 1 ) ) for i in range( 5 ) ]
    for t in threads: t.start()
    for t in threads: t.join()
    assert counts == { "t0": 1, "t1": 2, "t2": 3, "t3": 4, "t4": 5 } and budget.used == 15
    budget.take()                                                                                  # outside a tally: counted in the budget only
    assert budget.used == 16 and budget.end_tally() is None


def test_when_every_call_fails_each_entry_is_either_failed_with_its_attempts_or_not_checked( env, monkeypatch ):
    seen = counting_door( monkeypatch, status=429 )
    r = rt.check_exists_impl( NEED, live_ctx( env, 5 ), language="all" )
    s = r[ "stats" ]
    reconciled( s )
    assert s[ "attempts" ] == len( seen ) == 5 and s[ "answered" ] == 0 and s[ "attempts_answered" ] == 0
    assert all( f[ "attempts" ] >= 1 for f in s[ "failed_attempts" ] ), "an entry with no attempt was reported as failed"
    assert s[ "failed" ] + s[ "not_checked" ] == 3


def test_a_mix_of_answered_cut_off_and_never_reached_reconciles( env, monkeypatch ):
    """One worker fixes the order: answered, then cut off, then never asked."""
    monkeypatch.setattr( rt, "WORKERS", 1 )
    seen = []
    def door( url, headers, body, timeout ):
        seen.append( body )
        return ( 200, json.dumps( UNRELATED ) ) if len( seen ) == 1 else ( 429, "busy" )
    monkeypatch.setattr( jev_transport, "_post", door )
    r = rt.check_exists_impl( NEED, live_ctx( env, 3 ), language="all" )
    s = r[ "stats" ]
    reconciled( s )
    assert ( s[ "entries" ], s[ "answered" ], s[ "failed" ], s[ "not_checked" ] ) == ( 3, 1, 1, 1 )
    assert ( s[ "attempts" ], s[ "attempts_answered" ], s[ "attempts_failed" ] ) == ( 3, 1, 2 ) and len( seen ) == 3
    assert [ f[ "attempts" ] for f in s[ "failed_attempts" ] ] == [ 2 ]
    assert r[ "missing" ] == [ r[ "missing" ][ 0 ] ] and r[ "missing" ][ 0 ] != s[ "failed_attempts" ][ 0 ][ "id" ]
    assert ( r[ "verdict" ], r[ "cause" ] ) == ( "UNCERTAIN_READ_SOURCE", "CALL_FAILED" )


def test_a_retry_that_succeeds_counts_its_attempts_against_the_answered_entry( env, monkeypatch ):
    seen = []
    def door( url, headers, body, timeout ):
        seen.append( body )
        return ( 429, "busy" ) if len( seen ) % 2 == 1 else ( 200, json.dumps( UNRELATED ) )     # every entry: one busy, then an answer
    monkeypatch.setattr( rt, "WORKERS", 1 )
    monkeypatch.setattr( jev_transport, "_post", door )
    s = rt.check_exists_impl( NEED, live_ctx( env, 100 ), language="all" )[ "stats" ]
    reconciled( s )
    assert ( s[ "answered" ], s[ "failed" ], s[ "not_checked" ] ) == ( 3, 0, 0 ) and s[ "attempts_answered" ] == 6 == s[ "attempts" ]


def test_a_sweep_that_never_ran_reports_every_entry_as_not_checked( env, monkeypatch ):
    monkeypatch.delenv( jev_transport.KEY_VARIABLE )
    s = rt.check_exists_impl( NEED, make_ctx( env ), language="all" )[ "stats" ]                                    # no key transport: KEY_UNREADABLE
    reconciled( s )
    assert ( s[ "answered" ], s[ "failed" ], s[ "not_checked" ], s[ "attempts" ] ) == ( 0, 0, s[ "entries" ], 0 ) and s[ "entries" ] > 0


def test_the_result_counts_the_unchecked_entries_and_names_only_a_sample( env, monkeypatch ):
    # Three entries and a budget of one call leave two unchecked; the stored receipt keeps both, for replay.
    counting_door( monkeypatch )
    monkeypatch.setattr( rt, "MISSING_IDS_SHOWN", 1 )
    ctx = live_ctx( env, 1 )
    r   = rt.check_exists_impl( NEED, ctx, language="all" )
    kept = json.loads( ( ctx.data / "receipts" / f"{r[ 'receipt_id' ]}.json" ).read_text() )[ "missing" ]
    assert r[ "missing_total" ] == 2 and len( kept ) == 2
    assert r[ "missing" ] == kept[ :1 ]


def test_a_result_with_every_test_entry_unchecked_stays_under_64_kib():
    # 86,189 is the count the bug was measured with; the full list made the result 7.7 MB.
    ids     = [ f"tests.unit.test_some_rather_long_module_name.test_a_rather_long_test_function_name_{i}" for i in range( 86_189 ) ]
    receipt = { k: [] for k in ( "verdict", "cause", "causes", "shortlist", "shortlist_total", "nearest", "doubtful", "malformed", "index_sha", "stats" ) }
    receipt.update( { "id": "r", "tool": "check_exists", "missing": ids } )
    out = rt._public( receipt )
    assert out[ "missing_total" ] == 86_189 and out[ "missing" ] == ids[ :10 ]
    assert len( json.dumps( out ) ) < 64 * 1024
    assert len( receipt[ "missing" ] ) == 86_189
