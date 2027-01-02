"""
The quote check and the judge a process explainer passes before any voice is bought.

check_explainer runs both and writes checks.json beside the drafts. The preview run and the narrate run call this one
function. It returns only when the video may be narrated, so a caller cannot go on after a refusal by overlooking it.
A saved result comes back from read_checks, and only for the files as they are now.

A person may accept a line the judge refused or could not check. accept_line writes that, and nothing else here does.
A quote that is not in the explainer cannot be accepted.
"""

import datetime
import difflib
import hashlib
import operator
import os
import re
import time

from cosa.agents.process_explainer import judge, scenes, typed
from cosa.agents.process_explainer.voices import list_conversation
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.utils.canonical_json import canonical_json
from cosa.utils.file_hash import file_sha256
from lupin_mcp.demo_video.demo_script import ScriptError

CHECKS_NAME = "checks.json"

PASS            = "pass"
REFUSED         = "refused"
COULD_NOT_CHECK = "could not check"

MIN_QUOTE_WORDS = 3

# What check_explainer tells its on_step callback, as the judge's part of the check begins.
STEP_JUDGE = "asking the judge"
STEP_RETRY = "waiting to ask the judge again"

# What each object in checks.json holds, as scenes._read_fields takes it: the fields it must have, then those it may have.
_NOTE          = ( lambda value: value is None or scenes._TEXT[ 0 ]( value ), "must be text or null" )
_STRING        = ( lambda value: isinstance( value, str ), "must be a string" )
_RESULT        = ( lambda value: value in ( PASS, REFUSED, COULD_NOT_CHECK ), "must be one of the three results" )
_GIVEN         = ( lambda value: value is None or isinstance( value, dict ), "must be an object or null" )
_CHECKS_FIELDS = ( { "result": _RESULT, "cause": _NOTE, "detail": _NOTE, "quotes": scenes._LIST, "lines": scenes._LIST, "judged": scenes._OBJECT,
                     "agy_path": _NOTE, "kept_calls": scenes._TEXTS }, { "architecture": scenes._OBJECT } )
_JUDGED_FIELDS = ( { "scene_file": scenes._TEXT, "explainer": scenes._TEXT, "stills": _NOTE, "model": scenes._TEXT, "agy_version": _NOTE, "prompt_version": scenes._TEXT }, {} )
_QUOTE_FIELDS  = ( { "scene": scenes._TEXT, "quote": scenes._TEXT, "fault": scenes._TEXT, "nearest": _STRING }, {} )
_LINE_FIELDS   = ( { "scene": scenes._TEXT, "line": scenes._WHOLE, "text": scenes._TEXT, "result": _RESULT, "fault": _NOTE, "reason": _NOTE,
                     "acceptance": _GIVEN, "rests_on": scenes._TEXT }, { "typed_by": scenes._TEXT } )
_GIVEN_FIELDS  = ( { "by": scenes._TEXT, "at": scenes._TEXT, "rests_on": scenes._TEXT, "fault": _NOTE }, {} )

# What makes a saved line one of the scene file's own lines, what a person was shown, and what an acceptance is bound to.
_UNJUDGED = ( "pause", "key_point", "key_point_page", "key_point_by" )   # scene settings that are no part of what a spoken line rests on
_WHICH = operator.itemgetter( "scene", "line", "text", "rests_on" )
_SHOWN = operator.itemgetter( "rests_on", "fault", "reason" )
_BOUND = operator.itemgetter( "rests_on", "fault" )


class ChecksFailed( Exception ):
    """
    Raised when an explainer did not pass. Its checks attribute is the content of checks.json.

    The message says in plain words what was wrong, one fault per line.
    """

    checks = None


def _judged_line( line ):
    """Give a line without the speaker it names."""
    return { name: value for name, value in line.items() if name != "speaker" }


def _judged_scene( scene ):
    """Give a scene without the settings no check rules on, its lines as _judged_line gives them."""
    return { **{ name: value for name, value in scene.items() if name not in _UNJUDGED }, "lines": [ _judged_line( line ) for line in scene[ "lines" ] ] }


def _judged_scenes( data, voiced ):
    """
    Give every scene as the checks rule on it, with who speaks when two voices talk.

    Requires:
        - data is a scene file's data

    Ensures:
        - returns one _judged_scene per scene, in order
        - with voiced, and more than one voice, each line also holds its speaker as list_conversation names it
        - without voiced no line names a speaker, which is how results were saved before the judge saw speakers
    """
    speaking = iter( list_conversation( data ) if voiced else [] )
    judged   = [ _judged_scene( scene ) for scene in data[ "scenes" ] ]
    for scene in judged:
        for line, speaker in zip( scene[ "lines" ], speaking ): line[ "speaker" ] = speaker
    return judged


def hash_content( data, voiced=True ):
    """
    Hash what a check rules on in a scene file's data.

    Requires:
        - data is a scene file's data

    Ensures:
        - returns a sha256 that changes with a key point's words, and does not change with a scene's pause or full-page
          choice, or with how the file is laid out
        - with one voice it does not change with a line's speaker; with two it changes with who says each line
        - voiced=False gives the hash as it was saved before speakers were part of it
    """
    shown   = lambda scene: { "key_point": scene[ "key_point" ] } if "key_point" in scene else {}
    pairs   = zip( data[ "scenes" ], _judged_scenes( data, voiced ), strict=True )
    content = canonical_json( { **data, "scenes": [ { **judged, **shown( scene ) } for scene, judged in pairs ] } )
    return hashlib.sha256( content.encode( "utf-8", "surrogatepass" ) ).hexdigest()


def carry_to_content( saved, file_hash, content_hash ):
    """
    Move a saved result that names the scene file by its bytes to the hash of its content.

    Requires:
        - saved is a checks.json content or None; file_hash and content_hash are of the same scene file

    Ensures:
        - returns True when saved named file_hash and now names content_hash, and False when nothing was changed
    """
    if saved is None or saved[ "judged" ][ "scene_file" ] != file_hash: return False
    saved[ "judged" ][ "scene_file" ] = content_hash
    return True


def _list_lines( data, explainer_sha256, voiced ):
    """
    List the lines to check, each with the hash of what its verdict rests on.

    Requires:
        - data is a scene file's data, explainer_sha256 the hash of its explainer, and voiced as _judged_scenes takes it

    Ensures:
        - returns one entry per thing list_said gives, as checks.json holds it, not checked yet
    """
    ground = { "explainer": explainer_sha256, **{ name: data[ name ] for name in ( "misreadings", "grid", "elements", "arrows" ) } }
    lines  = []
    for scene, judged in zip( data[ "scenes" ], _judged_scenes( data, voiced ), strict=True ):
        for number, line in enumerate( scenes.list_said( scene ), start=1 ):
            if "key_point" in line:
                rests_on = canonical_json( { **ground, "scene": judged, "key_point": line[ "text" ] } )
            else:
                own      = judged[ "lines" ][ number - 1 ]
                rests_on = canonical_json( { **ground, "scene": { **judged, "lines": [ own ] }, "occurrence": judged[ "lines" ][ :number ].count( own ) } )
            lines.append( { "scene": scene[ "name" ], "line": number, "text": line[ "text" ], "result": COULD_NOT_CHECK, "fault": None, "reason": None,
                            "acceptance": None, "rests_on": hashlib.sha256( rests_on.encode( "utf-8", "surrogatepass" ) ).hexdigest() } )
    return lines


def read_checked_files( scene_path, repos, voiced=True ):
    """
    Read a scene file and its explainer once, with the hash of each and the lines to check.

    Requires:
        - scene_path names the scene file
        - repos is as check_scenes takes it, and voiced as _judged_scenes takes it

    Ensures:
        - returns ( data, explainer, hashes, lines ): the scene file's data, the explainer's text, { scene_file, explainer }
          as sha256 (scene_file as hash_content gives it), and one entry per thing list_said gives, as checks.json holds
          it, not checked yet
        - a key point's rests_on covers its words, its scene with all its lines, and the same chart and explainer
        - a line's rests_on is a hash over its words, its scene with the quote, the chart, the misreadings and the explainer.
          It also covers how many identical lines of the scene came before it, so no two lines share one
        - the explainer is reached only through find_explainer, and its text and its hash come from the same bytes
        - a scene's pause and full-page choice reach neither hash, so changing them keeps the saved verdicts and
          acceptances; a key point's words are in the scene file's hash and in no line's rests_on
        - with two voices or more, who says each line is in both hashes; with one voice a line's speaker is in neither

    Raises:
        - ScriptError when either file cannot be read, or as load_scenes raises it
        - ScriptError when the explainer's repo has no list of served folders, because every file in it could then be sent
    """
    data = scenes.load_scenes( scene_path, repos )
    repo = data[ "explainer" ].partition( "/" )[ 0 ]
    if repos[ repo ].manifest is None and not repos[ repo ].allowed_prefixes:
        raise ScriptError( f"the repo '{repo}' has no list of served folders, so its explainer is not sent to the judge. Add allowed_prefixes to "
                           f"{repos[ repo ].root}/.docview.yml, or set 'external repo {repo} allowed prefixes' in lupin-app.ini" )
    try:
        with open( scenes.find_explainer( data[ "explainer" ], repos ), "rb" ) as f: raw = f.read()
        text = raw.decode( "utf-8" )
    except ( OSError, UnicodeDecodeError ) as error:
        raise ScriptError( f"cannot read the explainer '{data[ 'explainer' ]}': {error}" ) from error
    hashes = { "scene_file": hash_content( data, voiced ), "explainer": hashlib.sha256( raw ).hexdigest() }
    return data, text, hashes, _list_lines( data, hashes[ "explainer" ], voiced )


def hash_stills( stills ):
    """
    Hash a set of stills, in order, as one value.

    Requires:
        - stills is None, or a list of paths to the pictures the judge will be given

    Ensures:
        - returns None for None, and otherwise a sha256 over each file's own sha256, so the order counts
        - no picture is judged unless it was read here first

    Raises:
        - ScriptError naming a still that cannot be read
    """
    if stills is None: return None
    hashes = []
    for path in stills:
        try:
            hashes.append( file_sha256( path ) )
        except OSError as error:
            raise ScriptError( f"cannot read the still {path}: {error}" ) from error
    return hashlib.sha256( "\n".join( hashes ).encode( "utf-8" ) ).hexdigest()


def _read_saved( folder ):
    """
    Read checks.json, whatever files it speaks for.

    Requires:
        - folder is the folder check_explainer was given

    Ensures:
        - returns its content, or None when there is none, or when any object in it lacks a field, has one too many or
          holds the wrong sort of value
    """
    checks, problems = load_json_dict( os.path.join( folder, CHECKS_NAME ) ), []
    sound = scenes._read_fields( checks, CHECKS_NAME, _CHECKS_FIELDS, problems )
    lines = [ scenes._read_fields( line, "a line", _LINE_FIELDS, problems ) for line in sound.get( "lines", [] ) ]
    for quote in sound.get( "quotes", [] ): scenes._read_fields( quote, "a quote", _QUOTE_FIELDS, problems )
    for line in lines:
        if line.get( "acceptance" ) is not None: scenes._read_fields( line[ "acceptance" ], "an acceptance", _GIVEN_FIELDS, problems )
    scenes._read_fields( sound.get( "judged" ), "judged", _JUDGED_FIELDS, problems )
    return None if problems else checks


def read_checks( scene_path, repos, folder ):
    """
    Read the saved result of a check, when it speaks for the files as they are now.

    Requires:
        - scene_path, repos and folder are as check_explainer was given them

    Ensures:
        - returns the content of checks.json; nothing is asked and nothing is written
        - returns None when there is no such file, it is malformed, the scene file or the explainer has changed since, or
          its lines are not the scene file's own lines

    Raises:
        - ScriptError as read_checked_files raises it
    """
    data, _, hashes, lines = read_checked_files( scene_path, repos )
    found = _find_saved( scene_path, folder, hashes, lines )
    if found is None and list_conversation( data ):   # a result saved before speakers were hashed names the words alone
        _, _, hashes, lines = read_checked_files( scene_path, repos, voiced=False )
        found = _find_saved( scene_path, folder, hashes, lines )
    return found


def _find_saved( scene_path, folder, hashes, lines ):
    """
    Give the saved result when it is of these hashes and lines.

    Requires:
        - hashes and lines are what read_checked_files returned for scene_path

    Ensures:
        - returns the content of checks.json, or None, as read_checks describes; writes nothing
    """
    checks = _read_saved( folder )
    if checks is not None: carry_to_content( checks, file_sha256( scene_path ), hashes[ "scene_file" ] )
    if checks is None or not hashes.items() <= checks[ "judged" ].items(): return None
    return checks if checks[ "quotes" ] or [ *map( _WHICH, checks[ "lines" ] ) ] == [ *map( _WHICH, lines ) ] else None


def settle_saved( scene_path, data, folder ):
    """
    Before a scene file is rewritten, move its checks.json from the old bytes to the content.

    Requires:
        - scene_path is the scene file as it stands, and data is what it holds

    Ensures:
        - a saved result that named the file by its bytes now names its content, so a change of pause alone keeps it
        - a two-voice result saved without speakers now names them as they stand, its lines and acceptances with it, so a
          later change of who says a line is seen
        - writes nothing when there is no such result
    """
    saved = _read_saved( folder )
    if saved is None: return
    plain, full = hash_content( data, voiced=False ), hash_content( data )
    changed     = carry_to_content( saved, file_sha256( scene_path ), plain )
    if saved[ "judged" ][ "scene_file" ] == plain and plain != full:
        explainer = saved[ "judged" ].get( "explainer" )
        renamed   = { old[ "rests_on" ]: new[ "rests_on" ] for old, new in zip( _list_lines( data, explainer, False ), _list_lines( data, explainer, True ), strict=True ) }
        for entry in [ *saved[ "lines" ], *[ line[ "acceptance" ] for line in saved[ "lines" ] if line[ "acceptance" ] ] ]:
            entry[ "rests_on" ] = renamed.get( entry[ "rests_on" ], entry[ "rests_on" ] )
        saved[ "judged" ][ "scene_file" ] = full
        changed = True
    if changed: write_json_atomic( os.path.join( folder, CHECKS_NAME ), saved, indent=2, trailing_newline=True )


def find_false_quotes( data, explainer ):
    """
    List the scenes whose quote is too short, or is not in the explainer word for word.

    Requires:
        - data is a scene file's data, as load_scenes returns it, and explainer is the explainer's text

    Ensures:
        - returns one { scene, quote, fault, nearest } for each quote that has fewer than MIN_QUOTE_WORDS words, or that
          does not occur in explainer, character for character; fault says which, to follow the word "which"
        - nearest is the explainer's paragraph that shares the longest run of characters with the quote, as it is written
        - a line break and a run of spaces count as one space when paragraphs are compared, so a true quote broken by a
          wrapped line is listed with the paragraph it came from
    """
    paragraphs = [ part.strip() for part in re.split( r"\n\s*\n", explainer ) if part.strip() ]
    faults     = []
    for scene in data[ "scenes" ]:
        if len( [ word for word in scene[ "quote" ].split() if re.search( r"\w", word ) ] ) < MIN_QUOTE_WORDS: fault = "has fewer than three words"
        elif scene[ "quote" ] not in explainer: fault = "is not in the explainer"
        else: continue
        # ratio() would favour a short paragraph over the long one the quote came from.
        matcher = difflib.SequenceMatcher( None, b=" ".join( scene[ "quote" ].split() ), autojunk=False )
        scores  = []
        for paragraph in paragraphs:
            matcher.set_seq1( " ".join( paragraph.split() ) )
            scores.append( ( matcher.find_longest_match().size, matcher.ratio() ) )
        nearest = paragraphs[ scores.index( max( scores ) ) ] if paragraphs else ""
        faults.append( { "scene": scene[ "name" ], "quote": scene[ "quote" ], "fault": fault, "nearest": nearest } )
    return faults


def is_accepted( line ):
    """
    Say whether a person's acceptance counts for a line.

    Requires:
        - line is one entry of the lines of a checks.json

    Ensures:
        - returns True when the line has an acceptance, and the acceptance's rests_on and fault are the line's own
        - an acceptance that is kept but does not count waits for a judgement that gives its fault again
    """
    return line[ "acceptance" ] is not None and _BOUND( line[ "acceptance" ] ) == _BOUND( line )


def _without_architecture( checks ):
    """
    Give a checks.json's content without its architecture record.

    Requires:
        - checks is the content of a checks.json

    Ensures:
        - returns a copy with no `architecture` field, so the quotes and the judge are weighed alone
        - the architecture check runs after this one and writes its own record again
    """
    return { name: part for name, part in checks.items() if name != "architecture" }


def is_advice( line ):
    """
    Say whether a line that did not pass is only advice to its typist, and stops nothing.

    Requires:
        - line is one entry of the lines of a checks.json

    Ensures:
        - returns True when the judge refused the line or could not check it, the server's record holds its words as
          typed by a person, and nobody has accepted it yet
        - the line keeps its result, so a reader can tell a doubt from a sentence that was not checked
        - a line whose writer the record does not hold is not advice
    """
    return line[ "result" ] != PASS and "typed_by" in line and not is_accepted( line )


def may_be_narrated( checks ):
    """
    Say whether a checked explainer may be voiced.

    Requires:
        - checks is what read_checks returned just now, None included. A result held since an earlier check does not do,
          also one that check_explainer returned, because the files may have changed since

    Ensures:
        - returns True when there is a check with no false quote, with lines, and each one passed, has an acceptance
          that is_accepted counts, or is advice as is_advice says
        - a checks.json that records an architecture check also needs its result to be a pass
    """
    if checks is None: return False
    lines = checks[ "lines" ]
    return ( not checks[ "quotes" ] and bool( lines ) and all( line[ "result" ] == PASS or is_accepted( line ) or is_advice( line ) for line in lines )
             and checks.get( "architecture", { "result": PASS } )[ "result" ] == PASS )


def accept_line( scene_path, repos, folder, scene, line, *, rests_on, fault, reason, person ):
    """
    Record that a person accepts one line the judge refused or could not check.

    Requires:
        - scene_path, repos and folder are as check_explainer was given them
        - scene is the scene's name, and line the number of the line in it, from 1
        - rests_on, fault and reason are the line's own, from the checks.json the person was looking at
        - person names the signed-in user whose own click this is; a caller with no such user must not call this

    Ensures:
        - returns the content of checks.json after the line got its acceptance, { by, at, rests_on, fault }, with at in UTC
        - the judge's result, fault and reason stay as they were, on the line and on the whole

    Raises:
        - ValueError, with nothing written, when person is blank, read_checks gives None, a quote is false, there is no such
          line, the line passed, or its rests_on, fault or reason is no longer the one that was shown
        - ScriptError as read_checked_files raises it
    """
    if not isinstance( person, str ) or not person.strip(): raise ValueError( "an acceptance needs the name of the person who gives it" )
    checks = read_checks( scene_path, repos, folder )
    if checks is None: raise ValueError( "there is no check of the scene file and the explainer as they are now, so run the check first" )
    if checks[ "quotes" ]: raise ValueError( "a quote is false or too short, and a person cannot accept that" )
    found = [ entry for entry in checks[ "lines" ] if ( entry[ "scene" ], entry[ "line" ] ) == ( scene, line ) ]
    if not found: raise ValueError( f"scene '{scene}' has no line {line}" )
    if found[ 0 ][ "result" ] == PASS: raise ValueError( f"line {line} of scene '{scene}' passed, so there is nothing to accept" )
    if _SHOWN( found[ 0 ] ) != ( rests_on, fault, reason ): raise ValueError( f"line {line} of scene '{scene}' is not as it was shown, so show it again" )
    found[ 0 ][ "acceptance" ] = { "by": person.strip(), "at": datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" ), "rests_on": rests_on, "fault": fault }
    write_json_atomic( os.path.join( folder, CHECKS_NAME ), checks, indent=2, trailing_newline=True )
    return checks


def may_draw_first( scene_path, repos, folder ):
    """
    Say whether the preview may be drawn while the judge works: only typed words changed.

    Requires:
        - scene_path and repos are as read_checked_files takes them, and folder as check_explainer takes it

    Ensures:
        - returns True when the saved check passed as may_be_narrated says, was of the same explainer, no quote is false
          now, some sentence or key point is not among the saved ones, and the server's record holds each such one as
          typed by the person the file names for it
        - reads only, and asks no judge

    Raises:
        - ScriptError as read_checked_files raises it
    """
    saved = _read_saved( folder )
    if saved is None: return False
    data, explainer, hashes, lines = read_checked_files( scene_path, repos )
    if saved[ "judged" ].get( "explainer" ) != hashes[ "explainer" ] or find_false_quotes( data, explainer ): return False
    if not may_be_narrated( saved ): return False
    held    = { line[ "text" ] for line in saved[ "lines" ] }
    written = [ line.get( "written_by" ) for scene in data[ "scenes" ] for line in scenes.list_said( scene ) ]
    changed = [ ( line[ "text" ], person ) for line, person in zip( lines, written, strict=True ) if line[ "text" ] not in held ]
    return bool( changed ) and set( changed ) <= typed.read_typed()


def check_explainer( scene_path, repos, folder, config=None, agy_bin=None, runner=None, sleep=time.sleep, on_step=None, stills=None ):
    """
    Check a scene file's quotes and have its narration judged, and save what was found.

    Requires:
        - scene_path and repos are as read_checked_files takes them
        - folder is where the video's drafts are kept; it is made when absent
        - config is a JudgeConfig, or None to read it from lupin-app.ini
        - agy_bin is as judge.pin_agy takes it; runner and sleep stand in for subprocess.run and time.sleep in tests
        - on_step is None, or takes one of STEP_JUDGE and STEP_RETRY; a caller renews its claim and looks for a cancel there
        - stills is None, or one PNG, JPEG or WebP path per scene, in the scenes' order; the judge is then shown them

    Ensures:
        - with stills the judge sees each scene's picture as well as its chart as text, and judged holds their hash. A result
          saved without stills, or with other ones, is not used again, and a change of a still during the check is
          "could not check", as a change of the scene file is
        - the stills are read before anything is sent, so one that cannot be read stops the run with nothing written
        - on_step hears STEP_JUDGE before agy is asked its version, STEP_RETRY before the wait between two tries, and
          STEP_JUDGE again after it; a false quote stops the check before on_step is called
        - returns the content of checks.json when may_be_narrated says yes to it. The scene file and the explainer are read
          again after the judge answered, and a change is "could not check"
        - checks.json holds result, cause and detail (for "could not check"), quotes, lines, judged, agy_path and kept_calls
        - judged holds the hash of each part that was judged, the model, the agy version and the prompt's version
        - agy_path is the file that was run; a saved result is used again wherever the same version is kept
        - a saved pass or refusal, or a result whose open lines were all accepted, is used again with no call, only when
          all of judged is the same
        - a malformed checks.json, or one whose lines are not the scene file's own, counts as none
        - a line keeps its acceptance, also one given while the judge worked, while its rests_on and fault are the same. A
          new wording of the reason keeps it, and the newest reason is saved. A run that could not check carries it by its
          rests_on, and it counts again only when a later judgement gives the same fault
        - a saved result that could be used again stays as it is when this run could not check, and the run still stops
        - false quotes refuse the run before the judge is asked, so lines is empty then
        - each agy call that could not be trusted is kept beside checks.json, as agy printed it
        - a check can take 675 seconds: the version call, two judge calls and the wait between them. A caller that holds
          the folder's claim renews it right after the check

    Raises:
        - ChecksFailed when a quote is false, or a line was refused or not checked, is not advice and nobody accepted it;
          checks.json is written first, except where a saved result stays
        - ScriptError as read_checked_files raises it; nothing is written and nothing is sent then
        - whatever on_step raises, unchanged; checks.json is not written then
    """
    def step( name ):
        if on_step is not None: on_step( name )

    def pause( seconds ):
        step( STEP_RETRY )
        sleep( seconds )
        step( STEP_JUDGE )

    data, explainer, hashes, lines = read_checked_files( scene_path, repos )
    if stills is not None and len( stills ) != len( data[ "scenes" ] ):
        raise ScriptError( f"there are {len( stills )} stills for {len( data[ 'scenes' ] )} scenes: the judge needs one for each" )
    seen       = hash_stills( stills )
    file_hash  = file_sha256( scene_path )
    typed_here = typed.read_typed()
    written    = [ line.get( "written_by" ) for scene in data[ "scenes" ] for line in scenes.list_said( scene ) ]
    for line, person in zip( lines, written, strict=True ):
        if ( line[ "text" ], person ) in typed_here: line[ "typed_by" ] = person
    if config is None: config = judge.JudgeConfig()
    path   = os.path.join( folder, CHECKS_NAME )
    judged = { **hashes, "stills": seen, "model": config.model, "agy_version": None, "prompt_version": judge.PROMPT_VERSION }
    settle_saved( scene_path, data, folder )   # an older result is renamed first, so its acceptances are still found
    saved  = _read_saved( folder )
    checks = { "result": COULD_NOT_CHECK, "cause": None, "detail": None, "quotes": [], "lines": lines, "judged": judged, "agy_path": None, "kept_calls": [] }

    def keep( cause, detail, call ):
        def text_of( stream ): return stream.decode( "utf-8", errors="replace" ) if isinstance( stream, bytes ) else stream or ""
        stamp = datetime.datetime.now( datetime.timezone.utc ).strftime( "%Y%m%dT%H%M%S.%fZ" )
        name  = f"agy-untrusted-{stamp}.json"
        write_json_atomic( os.path.join( folder, name ), { "cause": cause, "detail": detail, "judged": judged, "agy_path": checks[ "agy_path" ], "returncode": call.get( "returncode" ),
                           "stdout": text_of( call.get( "stdout" ) ).splitlines(), "stderr": text_of( call.get( "stderr" ) ) }, indent=2, trailing_newline=True )
        checks[ "kept_calls" ].append( name )

    def still_stands( found ):
        """
        Say whether a saved result can stand in for a new judgement.

        Ensures:
            - returns True when its judged, where an agy version that could not be read now is no change, and its lines are
              the current ones, and it is settled
        """
        if found is None: return False
        wanted = { **judged, "agy_version": judged[ "agy_version" ] or found[ "judged" ][ "agy_version" ] }
        return ( found[ "judged" ] == wanted and [ *map( _WHICH, found[ "lines" ] ) ] == [ *map( _WHICH, lines ) ]
                 and ( found[ "result" ] != COULD_NOT_CHECK or may_be_narrated( _without_architecture( found ) )
                       and not any( line[ "result" ] == COULD_NOT_CHECK and is_advice( line ) for line in found[ "lines" ] ) ) )

    changed            = False   # an acceptance covers the words it was given for, so a change during this run stops it
    checks[ "quotes" ] = find_false_quotes( data, explainer )
    if checks[ "quotes" ]:
        checks.update( result=REFUSED, lines=[] )
    else:
        step( STEP_JUDGE )
        try:
            judged[ "agy_version" ], fingerprint = judge.pin_agy( agy_bin, runner )
            checks[ "agy_path" ] = fingerprint[ "path" ]
            rulings = None
            if not still_stands( saved ):
                rulings = judge.ask_judge( judge.build_prompt( data, explainer, stills=stills is not None ), len( lines ), config=config, agy_bin=fingerprint[ "path" ],
                                           fingerprint=fingerprint, keep=keep, runner=runner, sleep=pause, pictures=stills )
            try:
                now = read_checked_files( scene_path, repos )[ 2 ]
            except ScriptError:
                now = None
            try:
                again = hash_stills( stills )
            except ScriptError:
                again = None
            changed = now != hashes or again != seen
            if changed: raise judge.CouldNotCheck( judge.CHANGED_FILE, "the scene file, the explainer or a still changed during the check" )
            if rulings is None:
                checks = saved
            else:
                for line, ( verdict, reason ) in zip( lines, rulings, strict=True ):
                    line.update( result=PASS if verdict == judge.OK else REFUSED, fault=None if verdict == judge.OK else verdict, reason=reason )
                checks[ "result" ] = REFUSED if any( line[ "result" ] == REFUSED for line in lines ) else PASS
        except judge.CouldNotCheck as error:
            checks[ "cause" ], checks[ "detail" ] = error.args
    latest = _read_saved( folder )   # a person may have accepted a line while the judge worked
    carry_to_content( latest, file_hash, hashes[ "scene_file" ] )
    stands = still_stands( latest )
    if stands and checks is saved:
        checks = latest
    elif not ( stands and checks[ "result" ] == COULD_NOT_CHECK ):
        given = { line[ "rests_on" ]: line[ "acceptance" ] for line in latest[ "lines" ] } if latest is not None else {}
        for line in checks[ "lines" ]:
            line[ "acceptance" ] = given.get( line[ "rests_on" ] )
            if line[ "result" ] != COULD_NOT_CHECK and not is_accepted( line ): line[ "acceptance" ] = None
        write_json_atomic( path, checks, indent=2, trailing_newline=True )
    if may_be_narrated( _without_architecture( checks ) ) and not changed: return checks

    faults  = [ f"could not check: {checks[ 'cause' ]}. {checks[ 'detail' ]}" ] if checks[ "result" ] == COULD_NOT_CHECK else []
    faults += [ f"scene '{fault[ 'scene' ]}' quotes \"{fault[ 'quote' ]}\", which {fault[ 'fault' ]}. The nearest text is: {fault[ 'nearest' ]}" for fault in checks[ "quotes" ] ]
    faults += [ f"scene '{line[ 'scene' ]}', line {line[ 'line' ]}, {line[ 'fault' ]}: \"{line[ 'text' ]}\" {line[ 'reason' ]}" for line in checks[ "lines" ]
                if line[ "result" ] == REFUSED and not is_accepted( line ) and not is_advice( line ) ]
    failure        = ChecksFailed( "\n".join( faults ) )
    failure.checks = checks
    raise failure
