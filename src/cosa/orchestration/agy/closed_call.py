"""
One agy call in a folder of its own, for a caller that wants text and nothing else.

run_agy sends one prompt and reads one answer. This module gives that call a new folder holding one
agent definition. It refuses the answer when agy tried a tool or left the folder different.

Each message is a verb phrase, so a caller can put `model call to <model> ` in front of it.
"""

import os
import shutil
import tempfile

from cosa.orchestration.agy import runtime


class ClosedCallError( runtime.AgyCallError ):
    """Raised when an agy call's folder could not be made ready, or its answer is refused."""


class FolderChanged( ClosedCallError ):
    """Raised when an agy call left its folder changed, or in a state that cannot be read."""


class ActionDenied( ClosedCallError ):
    """Raised when agy tried a tool action, so its answer is not a plain text answer."""


def run_closed_agy( prompt, *, model, agent, agent_text, may_hold, timeout_seconds, agy_bin, pinned_fingerprint, runner=None, parent=None, pictures=None ):
    """
    Make one agy call in a new folder that holds only the agent's definition.

    Requires:
        - agent names the agent, and agent_text is its definition, with no tools
        - may_hold is the sorted list of every file and folder the folder may hold afterwards, as paths relative to it
        - timeout_seconds, agy_bin, pinned_fingerprint and runner are as run_agy takes them
        - parent is an existing folder to make the new one in, or None for the system's temporary folder
        - pictures is None, or the list run_agy takes; then agent, agent_text and may_hold are the picture agent's own,
          runtime.PICTURE_AGENT_NAME and PICTURE_AGENT_TEXT, with the folders and file that lead to it

    Ensures:
        - with pictures, run_agy is not given the agent's name, because it writes the picture agent itself, to the same file
        - returns run_agy's AgyResult, with no denied action in it
        - the folder is removed afterwards when it can be; a removal that fails is ignored, so it cannot
          replace the answer or the failure of the call
        - an answer is refused when agy tried a tool action, left any other file or folder behind, or changed the
          agent definition. A definition replaced by a symbolic link counts as changed, whatever the link points at

    Raises:
        - ActionDenied naming the actions agy tried
        - FolderChanged when the folder holds something else, cannot be listed, or its agent definition cannot be read back
        - ClosedCallError when the folder cannot be made or the agent definition cannot be written
        - AgyCallError, AgyUnavailable and AgyBinaryChanged as run_agy raises them
    """
    def refuse( error ): raise error   # os.walk would otherwise skip a folder it cannot list, and report nothing

    try:
        folder = tempfile.mkdtemp( prefix="agy-call-", dir=parent )
    except OSError as e:
        raise ClosedCallError( f"could not make its scratch directory: {e}" ) from e
    try:
        agent_file = os.path.join( folder, ".agents", "agents", agent + ".md" )
        try:
            os.makedirs( os.path.dirname( agent_file ) )
            with open( agent_file, "w", encoding="utf-8" ) as f: f.write( agent_text )
        except OSError as e:
            raise ClosedCallError( f"could not write its agent definition: {e}" ) from e
        result = runtime.run_agy( prompt, model=model, workspace_dir=folder, timeout_seconds=timeout_seconds,
                                  agent=None if pictures is not None else agent, pictures=pictures, agy_bin=agy_bin,
                                  pinned_fingerprint=pinned_fingerprint, runner=runner )
        try:
            holds = sorted( os.path.relpath( os.path.join( where, name ), folder )
                            for where, folders, files in os.walk( folder, onerror=refuse ) for name in folders + files )
        except OSError as e:
            raise FolderChanged( f"left a scratch directory that cannot be listed: {e}" ) from e
        intact = holds == may_hold and not os.path.islink( agent_file )
        if intact:
            try:
                with open( agent_file, encoding="utf-8" ) as f: intact = f.read() == agent_text
            except ( OSError, UnicodeDecodeError ) as e:
                raise FolderChanged( f"left an agent definition that cannot be read back: {e}" ) from e
    finally:
        shutil.rmtree( folder, ignore_errors=True )
    if result.denied_actions: raise ActionDenied( f"tried tool actions and was refused them: {result.denied_actions}" )
    if not intact: raise FolderChanged( f"changed its scratch directory, which now holds: {holds}" )
    return result
