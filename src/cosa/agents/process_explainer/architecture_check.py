"""
The one check function for an architecture drawing, and the tool that pins its code.

check_architecture runs the code check and the settings check on a scene file.
It saves the result and the commit read in the checks file.
A drawing with no code or setting is left alone.

pin_architecture writes the pins of the code names into the scene file. A person approves the stills first.

The scene file must be one scenes.load_scenes takes. checks.json must already hold the quote check and the judge.
"""

import os

from cosa.agents.process_explainer import checks, code_check, scenes, settings_check
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from lupin_mcp.demo_video.demo_script import ScriptError


def is_architecture( data ):
    """
    Say whether a scene file rests on code or settings.

    Requires:
        - data is a scene file that passed scenes.check_scenes

    Ensures:
        - returns True when some element or arrow has a `code` or a `setting` in its source
    """
    return bool( code_check.read_code_sources( data ) or settings_check.read_setting_sources( data ) )


def read_architecture( data, repos, config=None ):
    """
    Run the code check and the settings check on a scene file.

    Requires:
        - data is a scene file that passed scenes.check_scenes
        - repos and config are as code_check.check_code takes them

    Ensures:
        - returns a dict with result, code and settings, each of the last two as its check returned it
        - code is checked against the pins the file holds, and settings carries its matches as lists
        - result is "refused" when a code name is made up or a setting disagrees with the file
        - result is "could not check" when nothing is refused and a repo could not be read, and otherwise "pass"
        - a function that changed since it was pinned is listed under code, and does not change the result
    """
    code    = code_check.check_code( data, repos, data.get( "pins" ), config )
    setting = settings_check.check_settings( data, config )
    result  = checks.REFUSED if code[ "refused" ] or setting[ "refused" ] else checks.COULD_NOT_CHECK if code[ "could_not_check" ] else checks.PASS
    return { "result": result, "code": code, "settings": { **setting, "checked": [ list( pair ) for pair in setting[ "checked" ] ] } }


def check_architecture( scene_path, repos, folder, config=None ):
    """
    Check the code and the settings of a scene file, and record the result in checks.json.

    Requires:
        - scene_path names the scene file, repos is as scenes.load_scenes takes it, and folder holds the checks.json of
          checks.check_explainer
        - config is None for the process's own ConfigurationManager, or the one holding the settings and the index keys

    Ensures:
        - returns None, and writes nothing, for a scene file with no code or setting source
        - otherwise checks.json gains an `architecture` field: the result, what the code check found with the commit and
          whether the checkout was clean, and what the settings check found
        - returns the content of checks.json when the result is "pass"
        - a later check_explainer judges as before, ignoring this field, and this function writes it again
        - may_be_narrated says no to a checks.json whose architecture result is not "pass"

    Raises:
        - ChecksFailed when the result is "refused" or "could not check"; its checks holds the content of checks.json with
          that result on top, and its message gives each fault on a line
        - ScriptError as scenes.load_scenes raises it, and when folder has no usable checks.json
    """
    data = scenes.load_scenes( scene_path, repos )
    if not is_architecture( data ): return None
    saved = checks._read_saved( folder )
    if saved is None: raise ScriptError( f"there is no usable {checks.CHECKS_NAME} in {folder} to record the architecture check in: run the quote check and the judge first" )
    found = read_architecture( data, repos, config )
    saved[ "architecture" ] = found
    write_json_atomic( os.path.join( folder, checks.CHECKS_NAME ), saved, indent=2, trailing_newline=True )
    if found[ "result" ] == checks.PASS: return saved
    faults  = [ message for message in found[ "code" ][ "refused" ] + found[ "settings" ][ "refused" ] ]
    faults += [ entry[ "message" ] for entry in found[ "code" ][ "could_not_check" ] ]
    failure        = checks.ChecksFailed( "\n".join( faults ) )
    failure.checks = { **saved, "result": found[ "result" ] }
    raise failure


def pin_architecture( scene_path, repos, folder, config=None ):
    """
    Write the pins of a drawing's code names into its scene file, at approval.

    Requires:
        - scene_path names the scene file to pin, as scenes.load_scenes takes it; folder and config are as check_architecture takes them
        - the scene file has a `code` source, and checks.json holds the quote check and the judge

    Ensures:
        - the scene file gains `pins`, each code name it holds with the pin the index gives now, replacing any pins it had
        - the file is rewritten whole with its keys in the order they had, two spaces of indent and a newline at the end
        - checks.json keeps its judged result: its scene file hash is moved to the new file's, because pins reach no judged line
        - checks.json holds the architecture record of the pinned file, as check_architecture writes it
        - returns the content of checks.json

    Raises:
        - ValueError, with nothing written, when there is no code source, a code name is made up, a repo could not be read, or a setting disagrees with the settings file
        - ScriptError as check_architecture raises it
    """
    data = scenes.load_scenes( scene_path, repos )
    if not code_check.read_code_sources( data ): raise ValueError( "the scene file has no code source, so there is nothing to pin" )
    saved = checks._read_saved( folder )
    if saved is None: raise ScriptError( f"there is no usable {checks.CHECKS_NAME} in {folder} to record the pins in: run the quote check and the judge first" )
    found = read_architecture( data, repos, config )
    if found[ "result" ] != checks.PASS:
        raise ValueError( "the drawing cannot be pinned until it passes:\n" + "\n".join( found[ "code" ][ "refused" ] + found[ "settings" ][ "refused" ] + [ entry[ "message" ] for entry in found[ "code" ][ "could_not_check" ] ] ) )
    checks.settle_saved( scene_path, data, folder )   # an older result takes the content hash and the speakers first
    saved, held = checks._read_saved( folder ), checks.hash_content( data )
    write_json_atomic( scene_path, { **load_json_dict( scene_path ), "pins": dict( sorted( found[ "code" ][ "pins" ].items() ) ) }, indent=2, trailing_newline=True )
    if saved[ "judged" ][ "scene_file" ] == held:
        saved[ "judged" ][ "scene_file" ] = checks.hash_content( load_json_dict( scene_path ) )
        write_json_atomic( os.path.join( folder, checks.CHECKS_NAME ), saved, indent=2, trailing_newline=True )
    return check_architecture( scene_path, repos, folder, config )
