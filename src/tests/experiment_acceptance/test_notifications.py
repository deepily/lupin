"""The arms' tests: session, list, live arrival, focus, deletes, answers, priority."""
import re
import threading

import pytest
from playwright.sync_api import expect

SENDER       = "exp-sender@lupin.deepily.ai"
OTHER_SENDER = "exp-other@lupin.deepily.ai"


def _open_notifications( page, server_url ):
    """Open the notifications page and wait for the live channel to connect."""
    page.goto( f"{server_url}/app/notifications" )
    expect( page.get_by_text( "Connected", exact=True ) ).to_be_visible( timeout=10000 )
    return page.get_by_role( "region", name="Claude Code Notifications" )


def _reload_notifications( page, server_url ):
    """Reload the page so the list comes from stored notifications, not live arrival."""
    page.reload()
    expect( page.get_by_text( "Connected", exact=True ) ).to_be_visible( timeout=10000 )
    return page.get_by_role( "region", name="Claude Code Notifications" )


@pytest.mark.feature( "F05" )
def test_notifications_page_also_requires_a_session( page, server_url ):
    page.goto( f"{server_url}/app/notifications" )
    expect( page ).to_have_url( re.compile( r"/app/auth/login" ), timeout=10000 )


@pytest.mark.feature( "F08" )
def test_after_a_logout_the_notifications_page_asks_for_a_login( signed_in, server_url ):
    _open_notifications( signed_in, server_url )
    signed_in.goto( f"{server_url}/app/auth/profile" )
    signed_in.get_by_role( "button", name="Logout" ).last.click()    # the nav bar has one too
    expect( signed_in ).to_have_url( re.compile( r"/app/auth/login" ), timeout=10000 )
    signed_in.goto( f"{server_url}/app/notifications" )
    expect( signed_in ).to_have_url( re.compile( r"/app/auth/login" ), timeout=10000 )


@pytest.mark.feature( "F09" )
def test_the_list_is_empty_for_a_new_user( signed_in, server_url ):
    listing = _open_notifications( signed_in, server_url )
    expect( listing.get_by_text( "No notifications yet" ) ).to_be_visible()


@pytest.mark.feature( "F09" )
def test_a_senders_card_lists_its_notifications_newest_first_with_priority( signed_in, server_url, account ):
    _open_notifications( signed_in, server_url )
    assert account.send( "first message", priority="urgent" ).status_code == 200
    assert account.send( "second message", priority="low" ).status_code == 200
    listing = _reload_notifications( signed_in, server_url )
    rows = listing.get_by_role( "group", name=SENDER ).get_by_role( "listitem" )
    expect( rows ).to_have_count( 2 )
    expect( rows.nth( 0 ) ).to_contain_text( "second message" )
    expect( rows.nth( 0 ) ).to_contain_text( "low", ignore_case=True )
    expect( rows.nth( 1 ) ).to_contain_text( "first message" )
    expect( rows.nth( 1 ) ).to_contain_text( "urgent", ignore_case=True )


@pytest.mark.feature( "F09" )
def test_the_list_has_one_card_per_sender_holding_only_that_senders_notifications( signed_in, server_url, account ):
    _open_notifications( signed_in, server_url )
    account.send( "from one a" )
    account.send( "from other", sender_id=OTHER_SENDER )
    account.send( "from one b" )
    listing = _reload_notifications( signed_in, server_url )
    expect( listing.get_by_role( "group" ) ).to_have_count( 2 )
    expect( listing.get_by_role( "group", name=SENDER ).get_by_role( "listitem" ) ).to_have_count( 2 )
    other = listing.get_by_role( "group", name=OTHER_SENDER )
    expect( other.get_by_role( "listitem" ) ).to_have_count( 1 )
    expect( other ).to_contain_text( "from other" )


@pytest.mark.feature( "F10" )
def test_a_notification_sent_while_the_page_is_open_appears_without_reload( signed_in, server_url, account ):
    listing = _open_notifications( signed_in, server_url )
    expect( listing.get_by_text( "No notifications yet" ) ).to_be_visible()
    assert account.send( "arrived live" ).status_code == 200
    expect( listing.get_by_text( "arrived live" ) ).to_be_visible( timeout=5000 )


@pytest.mark.feature( "F11" )
def test_senders_list_counts_and_filters( signed_in, server_url, account ):
    _open_notifications( signed_in, server_url )
    account.send( "from one a" )
    account.send( "from one b" )
    account.send( "from other", sender_id=OTHER_SENDER )
    listing = _reload_notifications( signed_in, server_url )
    senders = signed_in.get_by_role( "list", name="Senders" )
    expect( senders.get_by_text( OTHER_SENDER ) ).to_be_visible()
    expect( senders.get_by_role( "listitem" ).filter( has_text=OTHER_SENDER ) ).to_contain_text( re.compile( r"\b1\b" ) )
    expect( senders.get_by_role( "listitem" ).filter( has_text="exp-sender@lupin.deepily.ai" ) ).to_contain_text( re.compile( r"\b2\b" ) )
    focus = signed_in.get_by_role( "button", name="Focus" )
    focus.click()
    senders.get_by_text( OTHER_SENDER ).click()
    expect( listing.get_by_text( "from other" ) ).to_be_visible()
    expect( listing.get_by_text( "from one a" ) ).not_to_be_visible()
    focus.click()
    expect( listing.get_by_text( "from one a" ) ).to_be_visible()


@pytest.mark.feature( "F12" )
def test_delete_removes_one_notification_for_good( signed_in, server_url, account ):
    _open_notifications( signed_in, server_url )
    account.send( "keep me" )
    account.send( "delete me" )
    listing = _reload_notifications( signed_in, server_url )
    row = listing.get_by_role( "listitem" ).filter( has_text="delete me" )
    row.get_by_role( "button", name="Delete notification" ).click()
    expect( listing.get_by_text( "delete me" ) ).to_have_count( 0 )
    signed_in.reload()
    expect( _open_notifications( signed_in, server_url ).get_by_text( "keep me" ) ).to_be_visible()
    assert [ n[ "message" ] for n in account.notifications() ] == [ "keep me" ]


@pytest.mark.feature( "F12" )
def test_delete_conversation_removes_every_notification_from_that_sender( signed_in, server_url, account ):
    _open_notifications( signed_in, server_url )
    account.send( "other one", sender_id=OTHER_SENDER )
    account.send( "other two", sender_id=OTHER_SENDER )
    account.send( "stays" )
    listing = _reload_notifications( signed_in, server_url )
    asked = []
    signed_in.on( "dialog", lambda dialog: ( asked.append( dialog.message ), dialog.accept() ) )
    listing.get_by_role( "group", name=OTHER_SENDER ).get_by_role( "button", name="Delete all" ).click()
    expect( listing.get_by_text( "other one" ) ).to_have_count( 0 )
    expect( listing.get_by_text( "stays" ) ).to_be_visible()
    assert any( "Delete all 2 messages from" in message for message in asked ), asked
    assert [ n[ "message" ] for n in account.notifications() ] == [ "stays" ]


@pytest.mark.feature( "F13" )
@pytest.mark.parametrize( "label, answer", [ ( "Yes", "yes" ), ( "No", "no" ), ( "Neither", "neither" ) ] )
def test_a_yes_no_question_can_be_answered_and_stays_answered( signed_in, server_url, account, label, answer ):
    result  = {}
    listing = _open_notifications( signed_in, server_url )
    buttons = { name: listing.get_by_role( "button", name=re.compile( rf"\b{name}\b" ) ) for name in ( "Yes", "No", "Neither" ) }
    sender  = threading.Thread( target=lambda: result.update( response=account.send( "Deploy now?", response_requested="true", response_type="yes_no", timeout_seconds=60 ) ) )
    sender.start()
    expect( listing.get_by_text( "Deploy now?" ) ).to_be_visible( timeout=10000 )
    assert "Deploy now?" in account.awaiting_response(), "an unanswered card is listed as awaiting a response"
    for button in buttons.values(): expect( button ).to_be_visible()
    buttons[ label ].click()
    expect( listing.get_by_text( f"You responded: {answer}" ) ).to_be_visible()
    for button in buttons.values(): expect( button ).to_have_count( 0 )
    sender.join( timeout=30 )
    assert answer in result[ "response" ].text.lower()
    assert "Deploy now?" not in account.awaiting_response(), "an answered card is no longer awaiting"
    signed_in.reload()
    listing = _open_notifications( signed_in, server_url )
    expect( listing.get_by_role( "group", name=SENDER ).get_by_text( answer, exact=True ) ).to_be_visible()
    for name in ( "Yes", "No", "Neither" ): expect( listing.get_by_role( "button", name=re.compile( rf"\b{name}\b" ) ) ).to_have_count( 0 )


@pytest.mark.feature( "F13" )
def test_a_question_that_ran_out_with_a_default_shows_no_answer( signed_in, server_url, account ):
    listing  = _open_notifications( signed_in, server_url )
    answered = threading.Thread( target=lambda: account.send( "Keep going?", response_requested="true", response_type="yes_no", timeout_seconds=60 ) )
    answered.start()
    expect( listing.get_by_text( "Keep going?" ) ).to_be_visible( timeout=10000 )
    listing.get_by_role( "button", name=re.compile( r"\bNo\b" ) ).click()
    expect( listing.get_by_text( "You responded: no" ) ).to_be_visible()
    answered.join( timeout=30 )
    ran_out = account.send( "Proceed anyway?", response_requested="true", response_type="yes_no", response_default="yes", timeout_seconds=3 )      # returns when the 3 seconds are up
    assert ran_out.status_code == 200
    assert "Proceed anyway?" not in account.awaiting_response(), "a question that ran out is no longer awaiting"
    card = _reload_notifications( signed_in, server_url ).get_by_role( "group", name=SENDER )
    expect( card.get_by_text( "no", exact=True ) ).to_be_visible()      # the person's answer is shown, so the answers have loaded
    expect( card.get_by_text( "Proceed anyway?" ) ).to_be_visible()
    expect( card.get_by_text( "yes", exact=True ) ).to_have_count( 0 )      # the sender's default is not the person's answer
    expect( card.get_by_text( "You responded" ) ).to_have_count( 0 )
    for name in ( "Yes", "No", "Neither" ): expect( card.get_by_role( "button", name=re.compile( rf"\b{name}\b" ) ) ).to_have_count( 0 )


@pytest.mark.feature( "F14" )
def test_priority_filter_narrows_the_list_to_each_priority( signed_in, server_url, account ):
    _open_notifications( signed_in, server_url )
    for priority in ( "low", "medium", "high", "urgent" ): account.send( f"{priority} one", priority=priority )
    listing = _reload_notifications( signed_in, server_url )
    picker = signed_in.get_by_role( "combobox", name="Priority" )
    for label, priority in ( ( "Low", "low" ), ( "Medium", "medium" ), ( "High", "high" ), ( "Urgent", "urgent" ) ):
        picker.select_option( label=label )
        expect( listing.get_by_role( "listitem" ) ).to_have_count( 1 )
        expect( listing.get_by_text( f"{priority} one" ) ).to_be_visible()
    picker.select_option( label="Any priority" )
    expect( listing.get_by_role( "listitem" ) ).to_have_count( 4 )
