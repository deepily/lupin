"""The demo builder's bounded Claude Code client, with read-only tools."""

import logging
from dataclasses import dataclass
from typing import Any, Optional

from cosa.agents.io_models.utils.json_object_recovery import recover_json_object
from cosa.agents.shared.bounded_cc_client import BoundedCCClientBase, BoundedCCCostEstimate

try:
    from claude_agent_sdk import ClaudeAgentOptions, AssistantMessage, TextBlock, ResultMessage, query as sdk_query
    SDK_AVAILABLE = True
except ImportError:  # pragma: no cover - claude-agent-sdk is installed in the canonical test/prod venv; this optional-dependency fallback is unreachable here
    SDK_AVAILABLE = False

logger = logging.getLogger( __name__ )

# Reading the feature's code, wiki page and tests is all the job needs. Nothing here writes, runs or browses.
DEMO_BUILDER_TOOLS      = [ "Read", "Grep", "Glob" ]
DEMO_BUILDER_PERMISSION = "default"


def _no_steer( temperature ):
    """No creativity steer: facet lists are judgments, not prose."""
    return ""


@dataclass
class APIResponse:
    """One reply: its text, usage, stop reason and the SDK's cost telemetry."""

    content       : str
    model         : str
    input_tokens  : int
    output_tokens : int
    stop_reason   : Optional[ str ]
    sdk_cost_usd  : float = 0.0
    raw_response  : Any   = None


class DemoBuilderClient( BoundedCCClientBase ):
    """
    Bounded Claude Code client for the demo builder.

    Requires:
        - claude_agent_sdk is installed
        - config is a DemoBuilderConfig

    Ensures:
        - every call may use only the read-only tools in DEMO_BUILDER_TOOLS, for at most config.max_turns turns
    """

    COST_ESTIMATE_CLASS = BoundedCCCostEstimate
    LABEL               = "DemoBuilderClient"
    BANNER_NOUN         = "Demo builder"
    BANNER_FIELD        = "model"
    JSON_MODEL_FIELD    = "model"
    _logger             = logger

    def __init__( self, config, debug=False, verbose=False ):
        """
        Build the client.

        Requires:
            - config is a DemoBuilderConfig

        Raises:
            - ImportError when claude_agent_sdk is not installed
        """
        super().__init__( config, debug, verbose, SDK_AVAILABLE )

    def _recover_json( self, text ):
        """Recover the JSON object from chatty model output."""
        return recover_json_object( text, label="demo-builder" )

    async def _call_api( self, model, system_prompt, user_message, call_type="unknown", max_tokens=4096, temperature=0.5 ):
        """
        Make one bounded call through the in-process `sdk_query`.

        Ensures:
            - runs with the read-only tools and config.max_turns
            - returns an APIResponse and records usage and cost
        """
        return await self._call_bounded(
            model, system_prompt, user_message, call_type, temperature, _no_steer,
            ( ClaudeAgentOptions, sdk_query, AssistantMessage, TextBlock, ResultMessage ),
            DEMO_BUILDER_TOOLS, DEMO_BUILDER_PERMISSION, self.config.max_turns, APIResponse,
        )

    async def ask_json( self, system_prompt, user_message ):
        """
        Ask for one JSON object.

        Ensures:
            - returns the object the model's reply holds

        Raises:
            - ValueError when the reply holds no recoverable JSON object
        """
        return await self.call_with_json_output( system_prompt, user_message )
