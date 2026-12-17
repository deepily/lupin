"""
The quote check and the judge a process explainer passes before any voice is bought.

check_explainer runs both and writes checks.json beside the drafts. The preview run and the narrate run call this one
function. It returns only when the video may be narrated, so a caller cannot go on after a refusal by overlooking it.

A person may accept a line the judge refused or could not check. accept_line writes that, and nothing else here does.
A quote that is not in the explainer cannot be accepted.
"""

import datetime
import difflib
import hashlib
import os
import re
import time

from cosa.agents.process_explainer import judge, scenes
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.utils.canonical_json import canonical_json
from cosa.utils.file_hash import file_sha256
from lupin_mcp.demo_video.demo_script import ScriptError

CHECKS_NAME = "checks.json"

PASS            = "pass"
REFUSED         = "refused"
COULD_NOT_CHECK = "could not check"


class ChecksFailed( Exception ):
    """
    Raised when an explainer did not pass. Its checks attribute is the content of checks.json.

    The message says in plain words what was wrong, one fault per line.
    """

    checks = None


def read_checked_files( scene_path, repos ):
    """
    Read a scene file and its explainer once, with the hash of each.

    Requires:
        - scene_path names the scene file
        - repos is as check_scenes takes it; a ScopeConfig with no manifest and no folder list serves every folder

    Ensures:
        - returns ( data, explainer, hashes ): the scene file's data, the explainer's text, and { scene_file, explainer } as sha256
        - the explainer is reached only through find_explainer, and its text and its hash come from the same bytes
        - the scene file is hashed before it is read, so a file changed in between never matches its saved result

    Raises:
        - ScriptError when either file cannot be read, or as load_scenes raises it
    """
    try:
        scene_hash = file_sha256( scene_path )
    except OSError as error:
        raise ScriptError( f"cannot read the scene file {scene_path}: {error}" ) from error
    data = scenes.load_scenes( scene_path, repos )
    try:
        with open( scenes.find_explainer( data[ "explainer" ], repos ), "rb" ) as f: raw = f.read()
        text = raw.decode( "utf-8" )
    except ( OSError, UnicodeDecodeError ) as error:
        raise ScriptError( f"cannot read the explainer '{data[ 'explainer' ]}': {error}" ) from error
    return data, text, { "scene_file": scene_hash, "explainer": hashlib.sha256( raw ).hexdigest() }


def find_false_quotes( data, explainer ):
    """
    List the scenes whose quote is not in the explainer, word for word.

    Requires:
        - data is a scene file's data, as load_scenes returns it, and explainer is the explainer's text

    Ensures:
        - returns one { scene, quote, nearest } for each quote that does not occur in explainer, character for character
        - nearest is the explainer's paragraph that shares the longest run of characters with the quote, as it is written
        - a line break and a run of spaces count as one space when paragraphs are compared, so a true quote broken by a
          wrapped line is listed with the paragraph it came from
    """
    paragraphs = [ part.strip() for part in re.split( r"\n\s*\n", explainer ) if part.strip() ]
    faults     = []
    for scene in data[ "scenes" ]:
        if scene[ "quote" ] in explainer: continue
        # ratio() would favour a short paragraph over the long one the quote came from.
        matcher = difflib.SequenceMatcher( None, b=" ".join( scene[ "quote" ].split() ), autojunk=False )
        scores  = []
        for paragraph in paragraphs:
            matcher.set_seq1( " ".join( paragraph.split() ) )
            scores.append( ( matcher.find_longest_match().size, matcher.ratio() ) )
        nearest = paragraphs[ scores.index( max( scores ) ) ] if paragraphs else ""
        faults.append( { "scene": scene[ "name" ], "quote": scene[ "quote" ], "nearest": nearest } )
    return faults


def may_be_narrated( checks ):
    """
    Say whether a checked explainer may be voiced.

    Requires:
        - checks is the content of a checks.json. It speaks for the files whose hashes it holds, so a caller that did
          not just run check_explainer compares them with what read_checked_files returns

    Ensures:
        - returns True when no quote is false, there are lines, and each one passed or was accepted by a person
    """
    lines = checks[ "lines" ]
    return not checks[ "quotes" ] and bool( lines ) and all( line[ "result" ] == PASS or line[ "acceptance" ] is not None for line in lines )


def accept_line( scene_path, repos, folder, scene, line, *, person ):
    """
    Record that a person accepts one line the judge refused or could not check.

    Requires:
        - scene_path, repos and folder are as check_explainer was given them
        - scene is the scene's name, and line the number of the line in it, from 1
        - person names the signed-in user whose own click this is; a caller with no such user must not call this

    Ensures:
        - returns the content of checks.json after the line got its acceptance, { by, at }, with at in UTC
        - the judge's result, fault and reason stay as they were, on the line and on the whole

    Raises:
        - ValueError, with nothing written, when person is blank, a quote is false, there is no such line, the line
          passed, or the scene file or the explainer changed since the check
        - ScriptError as read_checked_files raises it
    """
    if not isinstance( person, str ) or not person.strip(): raise ValueError( "an acceptance needs the name of the person who gives it" )
    hashes = read_checked_files( scene_path, repos )[ 2 ]
    path   = os.path.join( folder, CHECKS_NAME )
    checks = load_json_dict( path )
    if not hashes.items() <= checks.get( "judged", {} ).items(): raise ValueError( "the scene file or the explainer is not the one that was checked, so run the check first" )
    if checks[ "quotes" ]: raise ValueError( "a quote is not in the explainer, and a person cannot accept that" )
    found = [ entry for entry in checks[ "lines" ] if ( entry[ "scene" ], entry[ "line" ] ) == ( scene, line ) ]
    if not found: raise ValueError( f"scene '{scene}' has no line {line}" )
    if found[ 0 ][ "result" ] == PASS: raise ValueError( f"line {line} of scene '{scene}' passed, so there is nothing to accept" )
    found[ 0 ][ "acceptance" ] = { "by": person.strip(), "at": datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" ) }
    write_json_atomic( path, checks, indent=2, trailing_newline=True )
    return checks


def check_explainer( scene_path, repos, folder, config=None, agy_bin=None, runner=None, sleep=time.sleep ):
    """
    Check a scene file's quotes and have its narration judged, and save what was found.

    Requires:
        - scene_path and repos are as read_checked_files takes them
        - folder is where the video's drafts are kept; it is made when absent
        - config is a JudgeConfig, or None to read it from lupin-app.ini
        - agy_bin is as judge.pin_agy takes it; runner and sleep stand in for subprocess.run and time.sleep in tests

    Ensures:
        - returns the content of checks.json when may_be_narrated says yes to it
        - checks.json holds result, cause and detail (for "could not check"), quotes, lines, judged, agy_path and kept_calls
        - judged holds the hash of each part that was judged, the model, the agy version and the prompt's version
        - agy_path is the file that was run; a saved result is used again wherever the same version is kept
        - a saved pass or refusal, or a result whose open lines were all accepted, is used again with no call, only when
          all of judged is the same
        - after a new judgement a line keeps its acceptance while the judge's finding on it is the same and nothing it
          rests on changed: its words, its scene with the quote, the chart, the misreadings and the explainer
        - false quotes refuse the run before the judge is asked, so lines is empty then
        - each agy call that could not be trusted is kept beside checks.json, as agy printed it

    Raises:
        - ChecksFailed when a quote is false, or a line was refused or not checked and nobody accepted it; checks.json is written first
        - ScriptError as read_checked_files raises it; nothing is written and nothing is sent then
    """
    data, explainer, hashes = read_checked_files( scene_path, repos )
    if config is None: config = judge.JudgeConfig()
    path   = os.path.join( folder, CHECKS_NAME )
    judged = { **hashes, "stills": None, "model": config.model, "agy_version": None, "prompt_version": judge.PROMPT_VERSION }
    saved  = load_json_dict( path )
    ground = { "explainer": hashes[ "explainer" ], **{ name: data[ name ] for name in ( "misreadings", "grid", "elements", "arrows" ) } }
    lines  = [ { "scene": scene[ "name" ], "line": number, "text": line[ "text" ], "result": COULD_NOT_CHECK, "fault": None, "reason": None, "acceptance": None,
                 "rests_on": hashlib.sha256( canonical_json( { **ground, "scene": { **scene, "lines": [ line ] } } ).encode( "utf-8", "surrogatepass" ) ).hexdigest() }
               for scene in data[ "scenes" ] for number, line in enumerate( scene[ "lines" ], start=1 ) ]
    checks = { "result": COULD_NOT_CHECK, "cause": None, "detail": None, "quotes": [], "lines": lines, "judged": judged, "agy_path": None, "kept_calls": [] }

    def keep( cause, detail, call ):
        def text_of( stream ): return stream.decode( "utf-8", errors="replace" ) if isinstance( stream, bytes ) else stream or ""
        stamp = datetime.datetime.now( datetime.timezone.utc ).strftime( "%Y%m%dT%H%M%S.%fZ" )
        name  = f"agy-untrusted-{stamp}.json"
        write_json_atomic( os.path.join( folder, name ), { "cause": cause, "detail": detail, "judged": judged, "agy_path": checks[ "agy_path" ], "returncode": call.get( "returncode" ),
                           "stdout": text_of( call.get( "stdout" ) ).splitlines(), "stderr": text_of( call.get( "stderr" ) ) }, indent=2, trailing_newline=True )
        checks[ "kept_calls" ].append( name )

    checks[ "quotes" ] = find_false_quotes( data, explainer )
    if checks[ "quotes" ]:
        checks.update( result=REFUSED, lines=[] )
    else:
        try:
            judged[ "agy_version" ], fingerprint = judge.pin_agy( agy_bin, runner )
            checks[ "agy_path" ] = fingerprint[ "path" ]
            if saved.get( "judged" ) == judged and ( saved[ "result" ] != COULD_NOT_CHECK or may_be_narrated( saved ) ):
                checks = saved
            else:
                rulings = judge.ask_judge( judge.build_prompt( data, explainer ), len( lines ), config=config, agy_bin=fingerprint[ "path" ], fingerprint=fingerprint,
                                           keep=keep, runner=runner, sleep=sleep )
                for line, ( verdict, reason ) in zip( lines, rulings, strict=True ):
                    line.update( result=PASS if verdict == judge.OK else REFUSED, fault=None if verdict == judge.OK else verdict, reason=reason )
                checks[ "result" ] = REFUSED if any( line[ "result" ] == REFUSED for line in lines ) else PASS
        except judge.CouldNotCheck as error:
            checks[ "cause" ], checks[ "detail" ] = error.args
    if checks is not saved:
        accepted = { ( line[ "rests_on" ], line[ "result" ], line[ "fault" ] ): line[ "acceptance" ] for line in saved.get( "lines", [] ) }
        for line in checks[ "lines" ]: line[ "acceptance" ] = accepted.get( ( line[ "rests_on" ], line[ "result" ], line[ "fault" ] ) )
        write_json_atomic( path, checks, indent=2, trailing_newline=True )
    if may_be_narrated( checks ): return checks

    faults  = [ f"could not check: {checks[ 'cause' ]}. {checks[ 'detail' ]}" ] if checks[ "result" ] == COULD_NOT_CHECK else []
    faults += [ f"scene '{fault[ 'scene' ]}' quotes \"{fault[ 'quote' ]}\", which is not in the explainer. The nearest text is: {fault[ 'nearest' ]}" for fault in checks[ "quotes" ] ]
    faults += [ f"scene '{line[ 'scene' ]}', line {line[ 'line' ]}, {line[ 'fault' ]}: \"{line[ 'text' ]}\" {line[ 'reason' ]}" for line in checks[ "lines" ]
                if line[ "result" ] == REFUSED and line[ "acceptance" ] is None ]
    failure        = ChecksFailed( "\n".join( faults ) )
    failure.checks = checks
    raise failure
