"""
The answer sheet settings of a run, read from a file that both arms of a pair share.

The driver adds the run's own values, and the result becomes the answer_sheet key of the run profile. Everything
is checked before the run makes anything, the freeze point included.
"""
import json
import os

from cosa.agents.answer_sheet.freeze import DEFAULT_MODE, verify
from cosa.agents.answer_sheet.sheet import AnswerSheetError
from cosa.config.app_timezone import process_config_mgr
from cosa.utils.model_spec import resolve_model
from lupin_mcp import run_profile
from lupin_mcp.reuse_harness import errors as err

# The sheet folder, beside the harness's checkout (the VM's reuse-experiment/answer-sheet), and the INI key of its judge.
DEFAULT_FOLDER  = "../answer-sheet"
JUDGE_MODEL_KEY = "reuse harness sheet judge model"
# One run holds both phases and its profile is written once.
PHASE               = "end-to-end"
FILE_KEYS           = ( "folder", "judge_model", "freeze", "mode", "learning" )


def load( path, repo_root, arm_label, config_mgr=None, freeze=None ):
    """
    Read the sheet config and return the answer_sheet object of one run, less start_commit.

    Requires:
        - path names a JSON object holding only keys of FILE_KEYS; repo_root is the harness's checkout
        - arm_label is the run's arm label, which does not name the arm
        - config_mgr reads lupin-app.ini, or is None for the process's own; it is read only when the file names no judge
        - freeze, when given, is the freeze point of the run and replaces any the file names

    Ensures:
        - folder, judge_model and mode default to DEFAULT_FOLDER, the model of JUDGE_MODEL_KEY and the sheet's default mode
        - a relative folder is taken from repo_root, so the default is beside the checkout; the result's folder is absolute
        - the result also holds arm and phase, and passes the run profile's own check
        - its freeze point verifies against the sheet as stored now

    Raises:
        - HarnessError BAD_SPEC if the file cannot be read, holds another key, lacks learning, or no freeze is named,
          holds a value the profile refuses, or names a freeze point that does not verify
        - HarnessError BAD_SPEC if the file names no judge and JUDGE_MODEL_KEY cannot be read
    """
    def refuse( why ): return err.HarnessError( err.BAD_SPEC, f"sheet config {path}: {why}" )
    try:
        with open( path, encoding="utf-8" ) as f: data = json.load( f )
    except ( OSError, ValueError ) as error:
        raise refuse( f"cannot be read: {error}" ) from error
    if not isinstance( data, dict ): raise refuse( "is not a JSON object" )
    unknown = sorted( set( data ) - set( FILE_KEYS ) )
    if unknown: raise refuse( f"holds unknown keys {unknown}" )
    if freeze is not None: data[ "freeze" ] = freeze
    if not data.get( "freeze" ): raise refuse( "names no freeze point, which both arms must share" )
    sheet = { "folder" : DEFAULT_FOLDER, "mode" : DEFAULT_MODE, **data, "arm" : arm_label, "phase" : PHASE }
    if "judge_model" not in sheet:
        try:
            config_mgr = process_config_mgr( config_mgr )
            sheet[ "judge_model" ] = resolve_model( config_mgr.get_required( JUDGE_MODEL_KEY ), config_mgr )
        except Exception as error:  # a missing variable, block or key: each must refuse the run, not crash it
            raise refuse( f"names no judge_model and {JUDGE_MODEL_KEY!r} cannot be read: {error}" ) from error
    if isinstance( sheet[ "folder" ], str ): sheet[ "folder" ] = os.path.normpath( os.path.join( os.path.abspath( repo_root ), sheet[ "folder" ] ) )
    try:
        sheet = run_profile.read_answer_sheet( { "answer_sheet" : sheet }, path )
        verify( sheet[ "folder" ], sheet[ "freeze" ] )
    except ( run_profile.RunProfileError, AnswerSheetError, OSError, ValueError ) as error:
        raise refuse( error ) from error
    return sheet
