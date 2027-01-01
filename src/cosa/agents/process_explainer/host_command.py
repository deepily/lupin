"""
The host command of the process explainer skill.

Run it as `python -m cosa.agents.process_explainer.host_command <command>`. The skill's session uses it. A scene file
then passes the same checks as in the preview job. Edited words reach git without a hand copy.

- `check <scene file> [--out FOLDER]` draws a still per scene, runs the checks and prints each result.
- `budget <length>` prints how many words a video of that length can hold.
- `copy-back <run id>` copies a run's edited scene file beside the explainer.

The exit code is 0 for success. It is 1 when a check failed or a copy was refused. It is 2 for a request it could not read.
"""

import argparse
import hashlib
import os
import stat
import sys
from pathlib import Path

import cosa.utils.util as cu
from cosa.agents.demo_builder.card import length_seconds
from cosa.agents.demo_builder.explore import spoken_seconds
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.demo_narration.job import CLOSING_KEY, TITLE_KEY
from cosa.agents.podcast_generator.state import VOICE_TYPE_BY_SPEAKER, strip_prosody_markers
from cosa.agents.process_explainer import checks, run_folder
from cosa.agents.process_explainer.job import check_with_stills
from cosa.agents.process_explainer.scenes import LINE_SPEAKERS
from cosa.agents.process_explainer.opening import read_opening
from cosa.agents.process_explainer.voices import ASKER_KEY, ASKER_SHARE_KEY, PAUSE_KEY, narrator_of, silences_of, speakers_of, voice_name, words_per_minute_of
from cosa.agents.shared.config_loader import required_non_negative_float, required_text
from cosa.config.configuration_manager import ConfigurationManager
from cosa.rest.routers._scope_registry import build_scope_registry
from cosa.utils.atomic_json import write_bytes_atomic
from cosa.utils.file_hash import file_sha256
from lupin_mcp.demo_video.compose import ComposeError
from lupin_mcp.demo_video.demo_script import ScriptError

OK, REFUSED, UNREADABLE = 0, 1, 2

SERVER_PROJECTS = "/var/external-projects"   # where the server's container sees the folder that holds every project
PROJECTS_ENV    = "LUPIN_EXTERNAL_PROJECTS"   # the same folder as this host sees it; derived from the project root when unset
WORK_DIR = "io/process-explainer"   # under the project root: a folder per scene file, holding its stills and its checks.json


class _HostConfig:
    """The configuration manager, with the server's project paths moved to the host's."""

    def __init__( self, config_mgr, projects ):
        """Wrap config_mgr; projects is the host's folder that holds the projects."""
        self._config_mgr = config_mgr
        self._projects   = projects

    def get_keys( self ):
        """Give the wrapped manager's keys."""
        return self._config_mgr.get_keys()

    def get( self, key, **options ):
        """Give the wrapped manager's value, with a server path turned into the host's."""
        value = self._config_mgr.get( key, **options )
        if isinstance( value, str ) and ( value == SERVER_PROJECTS or value.startswith( SERVER_PROJECTS + "/" ) ): return self._projects + value[ len( SERVER_PROJECTS ): ]
        return value


def host_repos( config_mgr=None, environ=None ):
    """
    Build the served repos as this host sees them.

    Requires:
        - config_mgr is a ConfigurationManager, or None for the process's own
        - environ is a mapping standing in for os.environ in tests, or None

    Ensures:
        - returns what build_scope_registry returns, with each root the server finds under SERVER_PROJECTS moved to the
          host's folder of projects: PROJECTS_ENV when set, else the folder above the main checkout of this project
        - a scope whose folder is not on this host is left out, as build_scope_registry leaves it
    """
    environ = os.environ if environ is None else environ
    config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) if config_mgr is None else config_mgr
    if environ.get( PROJECTS_ENV ): projects = environ[ PROJECTS_ENV ]
    else:
        parts    = Path( cu.get_project_root() ).parts
        projects = str( Path( *parts[ :parts.index( ".claude" ) ] ).parent if ".claude" in parts else Path( *parts ).parent )
    return build_scope_registry( _HostConfig( config_mgr, projects ) )


def word_budget( target_seconds, card_seconds, words_per_minute ):
    """
    Say how many words fill a video of a given length.

    Requires:
        - target_seconds is the video's length, card_seconds the length of its title and closing cards together
        - words_per_minute is the speaking rate, above 0

    Ensures:
        - returns the whole words that fit in the time left after the silent cards, rounded down
        - returns 0 when the cards leave no time

    Raises:
        - ValueError when the rate is not above 0
    """
    if not words_per_minute > 0: raise ValueError( f"the speaking rate must be above 0, got {words_per_minute}" )
    return max( int( ( target_seconds - card_seconds ) * words_per_minute / 60 ), 0 )


def _pair_rate( config_mgr=None ):
    """
    Give the words a minute of a video the default pair speaks.

    Requires:
        - the INI holds the asking speaker, their share of the words and the default narrator, who answers

    Ensures:
        - returns the rate at which the asker's share and the narrator's rest take the time both take together

    Raises:
        - MissingConfigKeyError or ValueError as narrator_of and words_per_minute_of raise them
        - ValueError when the asking speaker is no line speaker, or the share is not from 0 to 1
    """
    asker = required_text( ASKER_KEY, config_mgr )
    if voice_name( asker ) not in LINE_SPEAKERS: raise ValueError( f"'{ASKER_KEY}' is '{asker}'. Use one of {', '.join( LINE_SPEAKERS )}" )
    share = required_non_negative_float( ASKER_SHARE_KEY, config_mgr )
    if share > 1: raise ValueError( f"'{ASKER_SHARE_KEY}' must be from 0 to 1, got {share:g}" )
    asks    = words_per_minute_of( asker, config_mgr )
    answers = words_per_minute_of( narrator_of( {}, config_mgr ), config_mgr )
    return 1 / ( share / asks + ( 1 - share ) / answers )


TOPIC_WORDS = 10   # a topic sentence is not written yet when the budget is asked


def read_budget( length, speaker=None, config_mgr=None, scenes=0 ):
    """
    Work out the word budget for a length written as a person writes it.

    Requires:
        - length is text such as "90 seconds" or "1.5 min"
        - speaker is the one voice who will narrate, in lower case, or None for the default pair of voices
        - scenes is how many scenes the video will have, each followed by the default pause; 0 counts no pause

    Ensures:
        - returns { target_seconds, card_seconds, pause_seconds, words_per_minute, words }, with card_seconds the
          spoken opening, its topic sentence counted as TOPIC_WORDS words, and the closing card; the rate of the named speaker, or of the pair as _pair_rate blends it; the words fill what cards and pauses leave

    Raises:
        - ValueError when length_seconds cannot read the length, so the caller says the length it understood and asks
        - MissingConfigKeyError or ValueError as narrator_of and words_per_minute_of raise them, and for a bad pair setting
    """
    target = length_seconds( length )
    if target is None: raise ValueError( f"cannot read a length from '{length}'. Say it as, for example, '90 seconds' or '1.5 min'" )
    rate   = _pair_rate( config_mgr ) if speaker is None else words_per_minute_of( speaker, config_mgr )
    opened = read_opening( { "title_card": { "heading": "x", "topic": " ".join( [ "word" ] * TOPIC_WORDS ) } }, config_mgr )
    cards  = sum( spoken_seconds( line[ "text" ], words_per_minute_of( line[ "speaker" ], config_mgr ) ) for line in opened[ "lines" ] )
    cards += sum( opened[ "silences" ] ) + required_non_negative_float( CLOSING_KEY, config_mgr )
    pauses = scenes * required_non_negative_float( PAUSE_KEY, config_mgr ) if scenes else 0.0
    return { "target_seconds": target, "card_seconds": cards, "pause_seconds": pauses, "words_per_minute": rate, "words": word_budget( target, cards + pauses, rate ) }


def preview_seconds( data, config_mgr=None ):
    """
    Say how long a scene file's preview runs, cards included.

    Requires:
        - data is a scene file's data, as load_scenes returns it

    Ensures:
        - returns the title card, or the spoken opening of a file with a topic sentence, every line at its own speaker's rate, the scenes' pauses and the breaths between speakers, and the closing card,
          added up, in seconds
    """
    speakers = speakers_of( data, config_mgr )
    texts    = [ line[ "text" ] for scene in data[ "scenes" ] for line in scene[ "lines" ] ]
    said     = sum( spoken_seconds( strip_prosody_markers( text ), words_per_minute_of( speaker, config_mgr ) ) for text, speaker in zip( texts, speakers ) )
    said    += sum( silences_of( data, speakers, config_mgr ) )
    opening  = read_opening( data, config_mgr )
    if opening is None: return said + sum( required_non_negative_float( key, config_mgr ) for key in ( TITLE_KEY, CLOSING_KEY ) )
    said    += sum( spoken_seconds( line[ "text" ], words_per_minute_of( line[ "speaker" ], config_mgr ) ) for line in opening[ "lines" ] )
    return said + sum( opening[ "silences" ] ) + required_non_negative_float( CLOSING_KEY, config_mgr )


def run_checks( scene_path, repos, folder, check=None ):
    """
    Draw the stills, run the checks and print each result.

    Requires:
        - scene_path names the scene file, repos is as load_scenes takes it, and folder is where the work goes
        - check is None, or stands in for checks.check_explainer in tests

    Ensures:
        - folder holds a still per scene and checks.json; each is replaced by the next run
        - prints one line for the stills and one for every quote and narration line, with the line's result
        - returns 0 when every quote and line passed, and 1 when the check stopped, with the reason printed
        - a drawing of code or settings is also checked by architecture_check, which can stop it the same way
        - returns 2, with the fault printed, when the scene file, a still, the browser or the default narrator cannot be used
    """
    check  = checks.check_explainer if check is None else check
    folder = Path( folder )
    folder.mkdir( parents=True, exist_ok=True )
    try:
        result = check_with_stills( scene_path, repos, folder, folder, check, on_stills=lambda stills: print( f"stills: {len( stills )} written to {folder}" ) )
    except checks.ChecksFailed as stopped:
        _print_checks( stopped.checks )
        print( f"STOPPED:\n{stopped}" )
        return REFUSED
    except ( ScriptError, ComposeError, ValueError ) as error:
        print( f"cannot check: {error}" )
        return UNREADABLE
    _print_checks( result )
    return OK


def _print_checks( found ):
    """Print the result of a check, then one line for each quote and each narration line."""
    print( f"checks: {found[ 'result' ]}" )
    for quote in found[ "quotes" ]: print( f"  quote of scene '{quote[ 'scene' ]}': {quote[ 'fault' ]}" )
    for line in found[ "lines" ]:
        shown = "accepted" if checks.is_accepted( line ) else "advice" if checks.is_advice( line ) and line[ "result" ] == checks.REFUSED else line[ "result" ]
        print( f"  scene '{line[ 'scene' ]}' line {line[ 'line' ]}: {shown}" + ( f" ({line[ 'fault' ]}: {line[ 'reason' ]})" if line[ "fault" ] else "" ) )


def copy_back( run_id, repos, project_root=None ):
    """
    Copy a run's edited scene file to where it came from, beside the explainer.

    Requires:
        - run_id names a process explainer run; repos is as find_run_folder takes it

    Ensures:
        - the file at the run's source gets the run's scene copy, byte for byte, in one move
        - run.json records the copy's hash as copied_back_sha256
        - nothing is written, and the reason is returned, when a run is busy with the folder, when the file at the source is
          not the one the run started from, when the source or a link in its folder leads out of its repo, or when the run was never edited
        - a second call after a copy finds the file already holding the copy and changes nothing
        - returns ( True, message ) when the file holds the run's words afterwards, and ( False, reason ) otherwise

    Raises:
        - RunNotFound for an id that names no run
        - OSError when the file cannot be written
    """
    directory, run, _ = run_folder.find_run_folder( run_id, repos, project_root )
    repo, _, relative = ( run.get( "source" ) or "" ).partition( "/" )
    if repo not in repos or not relative: return False, f"the run's source '{run.get( 'source' )}' is not in a served repo"
    root   = Path( repos[ repo ].root ).resolve()
    target = root / relative
    if os.path.commonpath( [ root, os.path.normpath( target ) ] ) != str( root ): return False, f"the run's source '{run[ 'source' ]}' leaves its repo"
    if os.path.commonpath( [ root, target.parent.resolve() ] ) != str( root ): return False, f"the folder of {target} is a link that leads out of its repo"
    try:
        if not stat.S_ISREG( target.lstat().st_mode ): return False, f"{target} is not a plain file"
    except OSError as error:
        return False, f"cannot read {target}: {error}"
    wanted = file_sha256( directory / run_folder.SCENES_NAME )
    with folders._folder_lock( directory ):
        here = file_sha256( target )
        if folders.is_narrating( directory ): outcome = ( False, "a run is busy with this folder, so nothing was copied. Try again when it ends" )
        elif here == wanted and run.get( "copied_back_sha256" ) == wanted: outcome = ( True, f"{target} already holds this run's words" )
        elif here != run[ "source_sha256" ]: outcome = ( False, f"{target} has changed since the run started, so it was not replaced" )
        elif wanted == run[ "source_sha256" ]: outcome = ( False, "this run's words are the ones it started with, so there is nothing to copy" )
        else:
            write_bytes_atomic( target, ( directory / run_folder.SCENES_NAME ).read_bytes(), keep_mode=True )
            run_folder.update_run( directory, copied_back_sha256=wanted )
            outcome = ( True, f"copied the run's words to {target}" )
    return outcome


def pin_narrated( run_id, repos, project_root=None, config=None ):
    """
    Pin the drawing of a run that was narrated before the Narrate click wrote pins.

    Requires:
        - run_id names a process explainer run; repos and config are as pin_approved takes them

    Ensures:
        - only a run with a narrated video is pinned, because its Narrate click is the approval
        - returns ( True, message ) when the scene copy holds its pins afterwards, or has no code source
        - returns ( False, reason ) with nothing written when the run was never narrated, is busy, or cannot be pinned

    Raises:
        - RunNotFound for an id that names no run
        - OSError when a file cannot be written
    """
    directory, _, _ = run_folder.find_run_folder( run_id, repos, project_root )
    if not ( directory / folders.NARRATED_NAME ).is_file(): return False, "this run was never narrated, so nothing has approved its drawing. Press Narrate on its page instead"
    owner = f"pin-{run_id}"
    if not folders.claim_narration( directory, owner ): return False, "a run is busy with this folder, so nothing was pinned. Try again when it ends"
    try:
        changed = run_folder.pin_approved( directory, repos, config )
    except ( ValueError, ScriptError ) as error:
        return False, str( error )
    finally:
        folders.release_narration( directory, owner )
    if not changed: return True, "there is nothing to pin: the drawing has no code source, or already holds these pins"
    return True, f"pinned the run's scene copy. Now copy it beside the explainer with: copy-back {run_id}"


def main( argv=None, repos=None ):
    """
    Run one command of the host command.

    Requires:
        - argv is the command line after the program's name, or None for sys.argv
        - repos is the served repos, or None for host_repos()

    Ensures:
        - returns the exit code named at the top of this module
    """
    parser = argparse.ArgumentParser( prog="process_explainer.host_command", description="Stills, checks, word budget, pins and copy-back for a process explainer." )
    sub    = parser.add_subparsers( dest="command", required=True )
    check  = sub.add_parser( "check", help="draw a still per scene and run the checks" )
    check.add_argument( "scene_file" )
    check.add_argument( "--out", help="where the stills and checks.json go; default is a folder under io/process-explainer" )
    budget = sub.add_parser( "budget", help="how many words a video of this length can hold" )
    budget.add_argument( "length", help="for example '90 seconds' or '1.5 min'" )
    budget.add_argument( "--speaker", choices=sorted( VOICE_TYPE_BY_SPEAKER ), type=str.lower, help="the one voice that narrates; left out, the default pair" )
    budget.add_argument( "--scenes", type=int, default=0, help="how many scenes, so their pauses come off the words" )
    back   = sub.add_parser( "copy-back", help="copy a run's edited scene file beside the explainer" )
    back.add_argument( "run_id" )
    pins   = sub.add_parser( "pin", help="write the pins of a run narrated before the Narrate click wrote them" )
    pins.add_argument( "run_id" )
    try:
        args = parser.parse_args( argv )
    except SystemExit as stop:
        return UNREADABLE if stop.code else OK
    repos = host_repos() if repos is None else repos
    if args.command == "budget":
        try:
            found = read_budget( args.length, args.speaker, scenes=args.scenes )
        except ValueError as error:
            print( f"cannot work out the budget: {error}" )
            return UNREADABLE
        print( f"{found[ 'words' ]} words: {found[ 'target_seconds' ]} s, less {round( found[ 'card_seconds' ], 1 ):g} s of cards and {found[ 'pause_seconds' ]:g} s of pauses, at {found[ 'words_per_minute' ]:g} words a minute" )
        return OK
    if args.command == "check":
        path = Path( args.scene_file ).resolve()
        out  = Path( args.out ) if args.out else Path( cu.get_project_root() ) / WORK_DIR / f"{path.stem}-{hashlib.sha256( str( path ).encode( 'utf-8' ) ).hexdigest()[ :8 ]}"
        return run_checks( path, repos, out )
    try:
        done, message = { "copy-back": copy_back, "pin": pin_narrated }[ args.command ]( args.run_id, repos )
    except run_folder.RunNotFound as error:
        print( str( error ) )
        return UNREADABLE
    print( message )
    return OK if done else REFUSED


if __name__ == "__main__":
    sys.exit( main() )
