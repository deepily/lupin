"""Tests for the job queue area: lists, live movement, remove, pause, history."""
import re

import pytest
from playwright.sync_api import expect

from .conftest import Account, job_description

QUEUES = ( "TODO", "Running", "Done", "Dead" )
LATER  = 3600      # seconds: a job scheduled this far ahead stays in the to-do queue for the whole test


def _open_queues( page, server_url ):
    """Open the notifications page, wait for the live channel and return the queue region."""
    page.goto( f"{server_url}/app/notifications" )
    expect( page.get_by_text( "Connected", exact=True ) ).to_be_visible( timeout=10000 )
    return page.get_by_role( "region", name="Cosa Jobs Flow: Current States" )


def _queue( region, name ):
    """Return one queue's group: its list, its empty line and its buttons."""
    return region.get_by_role( "group", name=name, exact=True )


def _jobs( group, description ):
    """Return the rows of one queue or list that name the job."""
    return group.get_by_role( "listitem" ).filter( has_text=description )


def _accept_dialogs( page ):
    """Answer yes to every confirm dialog; return the list the questions are recorded in."""
    asked = []
    page.on( "dialog", lambda dialog: ( asked.append( dialog.message ), dialog.accept() ) )
    return asked


def _finished_job( account, fails=False ):
    """Run one mock job to its end; return its description and id."""
    description = job_description()
    job_id      = account.submit_job( description, seconds=0.5, fails=fails )
    account.wait_for_job( job_id, "dead" if fails else "done" )
    return description, job_id


@pytest.mark.feature( "F15" )
def test_the_queues_are_empty_for_a_new_user( signed_in, server_url ):
    region = _open_queues( signed_in, server_url )
    for name in QUEUES:
        queue = _queue( region, name )
        expect( queue.get_by_role( "heading", name=name ) ).to_be_visible()
        expect( queue.get_by_text( "No jobs in this queue" ) ).to_be_visible()


@pytest.mark.feature( "F15" )
def test_each_job_is_listed_under_the_queue_it_is_in( signed_in, server_url, account ):
    done, _    = _finished_job( account )
    dead, _    = _finished_job( account, fails=True )
    waiting    = job_description()
    running    = job_description()
    account.submit_job( waiting, start_in=LATER )
    running_id = account.submit_job( running, seconds=20 )
    account.wait_for_job( running_id, "run" )
    region = _open_queues( signed_in, server_url )
    for name, description in ( ( "TODO", waiting ), ( "Running", running ), ( "Done", done ), ( "Dead", dead ) ):
        expect( _jobs( _queue( region, name ), description ) ).to_have_count( 1 )
    for name, description in ( ( "Running", waiting ), ( "Done", running ), ( "Dead", done ), ( "TODO", dead ) ):
        expect( _jobs( _queue( region, name ), description ) ).to_have_count( 0 )


@pytest.mark.feature( "F15" )
def test_another_users_jobs_are_not_listed( signed_in, server_url, account, notify_api_key ):
    theirs = job_description()
    mine   = job_description()
    Account( server_url, notify_api_key ).submit_job( theirs, start_in=LATER )
    account.submit_job( mine, start_in=LATER )
    region = _open_queues( signed_in, server_url )
    expect( _jobs( _queue( region, "TODO" ), mine ) ).to_have_count( 1 )     # the list has loaded
    expect( region.get_by_text( theirs ) ).to_have_count( 0 )


@pytest.mark.feature( "F16" )
def test_a_job_moves_from_todo_to_done_without_reload( signed_in, server_url, account ):
    region = _open_queues( signed_in, server_url )
    expect( _queue( region, "TODO" ).get_by_text( "No jobs in this queue" ) ).to_be_visible()
    signed_in.evaluate( "() => { window.pageWasNotReloaded = true }" )
    description = job_description()
    account.submit_job( description, seconds=6, start_in=8 )
    expect( _jobs( _queue( region, "TODO" ), description ) ).to_have_count( 1, timeout=5000 )
    expect( _jobs( _queue( region, "Running" ), description ) ).to_have_count( 1, timeout=30000 )
    expect( _jobs( _queue( region, "TODO" ), description ) ).to_have_count( 0 )
    expect( _jobs( _queue( region, "Done" ), description ) ).to_have_count( 1, timeout=30000 )
    expect( _jobs( _queue( region, "Running" ), description ) ).to_have_count( 0 )
    assert signed_in.evaluate( "() => window.pageWasNotReloaded === true" )


@pytest.mark.feature( "F17" )
def test_a_failed_job_is_listed_under_dead_with_its_error( signed_in, server_url, account ):
    region = _open_queues( signed_in, server_url )
    description, _ = _finished_job( account, fails=True )
    row = _jobs( _queue( region, "Dead" ), description )
    expect( row ).to_have_count( 1, timeout=10000 )
    expect( row ).to_contain_text( "Simulated failure at iteration 1 of 1" )
    expect( _jobs( _queue( region, "Done" ), description ) ).to_have_count( 0 )


@pytest.mark.feature( "F18" )
def test_removing_a_queued_job_removes_it_for_good( signed_in, server_url, account ):
    kept    = job_description()
    removed = job_description()
    kept_id    = account.submit_job( kept, start_in=LATER )
    account.submit_job( removed, start_in=LATER )
    region = _open_queues( signed_in, server_url )
    asked  = _accept_dialogs( signed_in )
    _jobs( _queue( region, "TODO" ), removed ).get_by_role( "button", name="Remove this job" ).click()
    expect( _jobs( _queue( region, "TODO" ), removed ) ).to_have_count( 0 )
    assert any( "Remove this job from the todo queue?" in message for message in asked ), asked
    region = _open_queues( signed_in, server_url )
    expect( _jobs( _queue( region, "TODO" ), kept ) ).to_have_count( 1 )
    expect( _jobs( _queue( region, "TODO" ), removed ) ).to_have_count( 0 )
    assert account.queue_ids( "todo" ) == [ kept_id ]


@pytest.mark.feature( "F19" )
def test_a_paused_job_says_so_and_stays_queued( signed_in, server_url, account ):
    description = job_description()
    job_id      = account.submit_job( description, start_in=LATER )
    region = _open_queues( signed_in, server_url )
    row    = _jobs( _queue( region, "TODO" ), description )
    expect( row.get_by_text( "Paused", exact=True ) ).to_have_count( 0 )
    row.get_by_role( "button", name="Pause this job", exact=True ).click()
    expect( row.get_by_text( "Paused", exact=True ) ).to_be_visible()
    region = _open_queues( signed_in, server_url )
    row    = _jobs( _queue( region, "TODO" ), description )
    expect( row.get_by_text( "Paused", exact=True ) ).to_be_visible()
    assert [ ( job[ "job_id" ], job[ "paused" ] ) for job in account.queue( "todo" ) ] == [ ( job_id, True ) ]


@pytest.mark.feature( "F19" )
def test_a_resumed_job_runs( signed_in, server_url, account ):
    description = job_description()
    job_id      = account.submit_job( description, start_in=15 )
    region = _open_queues( signed_in, server_url )
    row    = _jobs( _queue( region, "TODO" ), description )
    row.get_by_role( "button", name="Pause this job", exact=True ).click()
    expect( row.get_by_text( "Paused", exact=True ) ).to_be_visible()
    signed_in.wait_for_timeout( 18000 )     # past its start time: only the pause holds it now
    assert account.queue_ids( "todo" ) == [ job_id ]
    expect( row ).to_have_count( 1 )
    row.get_by_role( "button", name="Resume this job", exact=True ).click()
    expect( _jobs( _queue( region, "Done" ), description ) ).to_have_count( 1, timeout=30000 )
    expect( row ).to_have_count( 0 )


@pytest.mark.feature( "F20" )
def test_one_finished_job_can_be_removed( signed_in, server_url, account ):
    kept, kept_id       = _finished_job( account )
    removed, _          = _finished_job( account )
    failed, _           = _finished_job( account, fails=True )
    region = _open_queues( signed_in, server_url )
    asked  = _accept_dialogs( signed_in )
    for name, description in ( ( "Done", removed ), ( "Dead", failed ) ):
        _jobs( _queue( region, name ), description ).get_by_role( "button", name="Remove this job" ).click()
        expect( _jobs( _queue( region, name ), description ) ).to_have_count( 0 )
        assert f"Remove this job from the {name.lower()} queue?" in asked[ -1 ], asked
    region = _open_queues( signed_in, server_url )
    expect( _jobs( _queue( region, "Done" ), kept ) ).to_have_count( 1 )
    expect( _jobs( _queue( region, "Done" ), removed ) ).to_have_count( 0 )
    expect( _jobs( _queue( region, "Dead" ), failed ) ).to_have_count( 0 )
    assert account.queue_ids( "done" ) == [ kept_id ]
    assert account.queue_ids( "dead" ) == []


@pytest.mark.feature( "F20" )
@pytest.mark.parametrize( "emptied, kept, question", [ ( "Done", "Dead", "Remove all 2 jobs from the done queue?" ),
                                                       ( "Dead", "Done", "Remove all 1 job from the dead queue?" ) ] )
def test_delete_all_empties_one_queue_and_leaves_the_others( signed_in, server_url, account, emptied, kept, question ):
    finished = { "Done": [ _finished_job( account )[ 0 ], _finished_job( account )[ 0 ] ],
                 "Dead": [ _finished_job( account, fails=True )[ 0 ] ] }
    waiting  = job_description()
    account.submit_job( waiting, start_in=LATER )
    region = _open_queues( signed_in, server_url )
    for description in finished[ emptied ]: expect( _jobs( _queue( region, emptied ), description ) ).to_have_count( 1 )
    asked = _accept_dialogs( signed_in )
    _queue( region, emptied ).get_by_role( "button", name=f"Delete all {emptied} jobs", exact=True ).click()
    expect( _queue( region, emptied ).get_by_text( "No jobs in this queue" ) ).to_be_visible()
    assert any( question in message for message in asked ), asked
    region = _open_queues( signed_in, server_url )
    for description in finished[ kept ]: expect( _jobs( _queue( region, kept ), description ) ).to_have_count( 1 )
    expect( _jobs( _queue( region, "TODO" ), waiting ) ).to_have_count( 1 )
    for description in finished[ emptied ]: expect( _jobs( _queue( region, emptied ), description ) ).to_have_count( 0 )
    assert account.queue_ids( emptied.lower() ) == []


@pytest.mark.feature( "F21" )
@pytest.mark.parametrize( "fails, state", [ ( False, "completed" ), ( True, "failed" ) ] )
def test_history_lists_a_finished_job_with_its_state( signed_in, server_url, account, fails, state ):
    description, job_id = _finished_job( account, fails=fails )
    account.remove_job( "dead" if fails else "done", job_id )     # history must hold it after it has left its queue
    _open_queues( signed_in, server_url )
    row = _jobs( signed_in.get_by_role( "list", name="Job History" ), description )
    expect( row ).to_have_count( 1 )
    expect( row ).to_contain_text( re.compile( rf"\b{state}\b", re.I ) )


@pytest.mark.feature( "F21" )
def test_a_job_removed_from_history_stays_removed( signed_in, server_url, account ):
    kept, kept_id       = _finished_job( account )
    removed, removed_id = _finished_job( account )
    for job_id in ( kept_id, removed_id ): account.remove_job( "done", job_id )
    _open_queues( signed_in, server_url )
    history = signed_in.get_by_role( "list", name="Job History" )
    asked   = _accept_dialogs( signed_in )
    _jobs( history, removed ).get_by_role( "button", name="Delete", exact=True ).click()
    expect( _jobs( history, removed ) ).to_have_count( 0 )
    assert any( "Delete this job from history?" in message for message in asked ), asked
    _open_queues( signed_in, server_url )
    history = signed_in.get_by_role( "list", name="Job History" )
    expect( _jobs( history, kept ) ).to_have_count( 1 )
    expect( _jobs( history, removed ) ).to_have_count( 0 )
    assert account.history_ids() == [ kept_id ]
