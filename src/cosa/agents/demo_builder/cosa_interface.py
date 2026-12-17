"""How the demo builder job sends notifications and asks: its sender identity."""

from typing import Optional

from cosa.agents.utils.agent_notification_dispatcher import AgentNotificationDispatcher, make_interface_functions

AGENT_TYPE  = "demo.builder.job"
_dispatcher = AgentNotificationDispatcher( agent_type=AGENT_TYPE )


def _get_sender_id( suffix: Optional[ str ] = None ) -> str:
    """
    The demo builder's sender id.

    Ensures:
        - returns the dispatcher's sender id, ending in "#<suffix>" when a suffix is given
    """
    return _dispatcher.build_sender_id( suffix )


SENDER_ID   = _get_sender_id()
# The job owner's address, set by the job when it runs.
TARGET_USER : Optional[ str ] = None

notify_progress, _ask_confirmation, _get_feedback, present_choices = make_interface_functions( globals(), push_session_name=False, choices_extras=( "priority", ) )


async def edit_texts( questions, message, **options ):
    """Show the owner one card of text boxes to edit, through the dispatcher's edit_texts."""
    _dispatcher.sender_id, _dispatcher.target_user = SENDER_ID, TARGET_USER
    return await _dispatcher.edit_texts( questions, message, **options )
