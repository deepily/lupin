"""
The two models a self-re-spin reports: a manager's intended one and the running one.

Reporting only. A self-re-spin types `/clear` into the same Claude Code process.
There is no launch to pass `--model` to, and nothing here changes a seat's model.
"""
import sys

from cosa.rest.cc_transcript_tailer import resolve_transcript_path
from cosa.utils.transcript_tail import read_tail_bytes
from lupin_cli.claude_code.hooks.lib.manager_figure import is_manager_figure
from lupin_mcp.session_spawner import resolve_spawn_config

TRANSCRIPT_TAIL_BYTES = 262_144


def manager_respin_model( session_id, config_mgr_fn, is_manager_fn=is_manager_figure ):
    """
    Resolve the model a manager seat should be on after a self-re-spin.

    Requires:
        - session_id is this seat's own session id
        - config_mgr_fn() returns a ConfigurationManager or None

    Ensures:
        - returns None for a seat that is not a manager figure
        - otherwise returns what a spawned manager gets: the `manager` spawn model, then the
          `default` spawn model, then None
        - never raises: any failure is printed to stderr and returns None
    """
    try:
        if not is_manager_fn( session_id ): return None
        models = resolve_spawn_config( config_mgr_fn() )[ "spawn_models" ]
        return models.get( "manager" ) or models.get( "default" )
    except Exception as e:
        print( f"self-respin: could not resolve the manager model: {e}", file=sys.stderr )
        return None


def running_model( session_id, transcript_path_fn=resolve_transcript_path ):
    """
    The model that wrote the seat's latest assistant turn.

    Requires:
        - session_id is this seat's own session id
        - transcript_path_fn( session_id ) returns the transcript's path, or ""

    Ensures:
        - returns `message.model` of the last assistant record in the transcript's tail,
          skipping Claude Code's `<synthetic>` records
        - returns None when there is no transcript or no such record
        - never raises
    """
    try:
        records = read_tail_bytes( transcript_path_fn( session_id ), TRANSCRIPT_TAIL_BYTES )[ 0 ]
        for record in reversed( records ):
            if record.get( "type" ) != "assistant": continue
            model = record[ "message" ].get( "model" )
            if model and model != "<synthetic>": return model
    except Exception as e:
        print( f"self-respin: could not read the running model: {e}", file=sys.stderr )
    return None
