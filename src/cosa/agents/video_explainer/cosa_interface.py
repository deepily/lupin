"""How the video explainer job sends notifications: its sender identity."""

from typing import Optional

from cosa.agents.utils.agent_notification_dispatcher import AgentNotificationDispatcher, make_interface_functions

AGENT_TYPE  = "video.explainer.job"
_dispatcher = AgentNotificationDispatcher( agent_type=AGENT_TYPE )


def _get_sender_id( suffix: Optional[ str ] = None ) -> str:
    """
    The video explainer job's sender id.

    Ensures:
        - returns the dispatcher's sender id, ending in "#<suffix>" when a suffix is given
    """
    return _dispatcher.build_sender_id( suffix )


SENDER_ID   = _get_sender_id()
# The job owner's address, set by the job when it runs.
TARGET_USER : Optional[ str ] = None

notify_progress, _ask_confirmation, _get_feedback, _present_choices = make_interface_functions( globals(), push_session_name=False )
