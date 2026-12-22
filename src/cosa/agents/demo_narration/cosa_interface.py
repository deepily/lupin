"""How the demo narration job sends notifications: its sender identity and notify function."""

from typing import Optional

from cosa.agents.utils.agent_notification_dispatcher import AgentNotificationDispatcher, make_interface_functions

AGENT_TYPE  = "demo.narration.job"
_dispatcher = AgentNotificationDispatcher( agent_type=AGENT_TYPE )

SENDER_ID   = _dispatcher.build_sender_id()
# The job owner's address, set by the job when it runs.
TARGET_USER : Optional[ str ] = None

notify_progress, _ask_confirmation, _get_feedback, _present_choices = make_interface_functions( globals(), notify_extras=( "progress_group_id", ), push_session_name=False )
