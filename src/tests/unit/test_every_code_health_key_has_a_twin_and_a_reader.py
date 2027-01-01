"""Census of the code-health keys: each has a splainer twin and a known reader."""
import re
import subprocess

import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs

KINDS    = "|".join( re.escape( k ) for k in chs.PER_REPO_KINDS )
KEY_LINE = re.compile( rf"^external repo (\S+) ({KINDS})\s*=", re.MULTILINE )
GLOBAL   = re.compile( rf"^{re.escape( chs.DATA_SUBDIR_KEY )}\s*=", re.MULTILINE )


def read( path ):
    with open( cu.get_project_root() + path, encoding="utf-8" ) as handle: return handle.read()


def keys( text ):
    return sorted( f"external repo {m.group( 1 )} {m.group( 2 )}" for m in KEY_LINE.finditer( text ) ) + [ chs.DATA_SUBDIR_KEY ] * len( GLOBAL.findall( text ) )


def test_the_ini_holds_twenty_seven_per_repo_keys_for_lupin_and_one_global_key():
    """The literal counts come from the INI text, not from the table."""
    second = sorted( f"external repo {repo} {kind}" for repo in ( "lupin-mobile", "planning-is-prompting", "lupin-workbench", "unified-headless-wrapper-builder", "unified-headless-wrapper-trust-gate-builder" ) for kind in (          # the mobile app, the workbench copy, the kernel builder, the trust-gate clone and planning-is-prompting set every per-repo kind
        "index languages", "index source dirs", "index test dirs", "index exclude", "index exclude files", "index module base", "wiki dir", "filed title prefix", "duplicate check ceiling",
        "jev token limit", "triage owner", "accountable manager", "duplicate check daily cap", "duplicate check languages", "duplicate check same language only", "purpose jobs per hour",
        "merge gates", "merge gate command", "markdown scope file", "reuse merge gate since", "reuse shortlist since",
        "reuse shadow audit enabled", "reuse shadow audit max tokens per drain", "reuse shadow audit lifetime token limit", "reuse shadow audit weekly cap",
        "reuse shadow audit budgets enabled", "model transport" ) )
    design = sorted( f"external repo unified-headless-wrapper index {kind}" for kind in ( "languages", "source dirs", "test dirs", "exclude", "module base" ) )          # the design repo sets only the five index kinds
    second = sorted( second + design )
    found  = keys( read( "/src/conf/lupin-app.ini" ) )
    assert len( found ) == 28 + len( second )
    assert [ k for k in found[ :-1 ] if not k.startswith( "external repo lupin " ) ] == second
    assert [ k for k in found[ :-1 ] if k.startswith( "external repo lupin " ) ] == sorted( chs.repo_key( "lupin", k ) for k in chs.PER_REPO_KINDS )
    assert found[ -1 ] == chs.DATA_SUBDIR_KEY


def test_every_ini_key_has_a_splainer_twin():
    assert keys( read( "/src/conf/lupin-app.ini" ) ) == keys( read( "/src/conf/lupin-app-splainer.ini" ) )


def test_the_census_goes_red_when_a_twin_is_deleted():
    twin    = read( "/src/conf/lupin-app-splainer.ini" )
    cut     = "\n".join( l for l in twin.split( "\n" ) if not l.startswith( "external repo lupin jev token limit" ) )
    assert keys( read( "/src/conf/lupin-app.ini" ) ) != keys( cut )


def tracked_code():
    out = subprocess.run( [ "git", "ls-files", "--cached", "--others", "--exclude-standard", "src" ], cwd=cu.get_project_root(), capture_output=True, text=True, check=True ).stdout.split()
    return [ p for p in out if p.endswith( ".py" ) and "/tests/" not in p and "/.venv/" not in p ]


def test_every_code_health_key_read_in_code_is_in_the_table():
    """Scan every non-test python file for f-string `external repo {name} <kind>` keys."""
    code = tracked_code()
    assert code
    known, seen, readers = set( chs.PER_REPO_KINDS ) | { "path", "allowed prefixes" }, set(), []
    for rel in code:
        text = read( "/" + rel )
        found = re.findall( r'f"external repo \{[a-z_]+\} ([a-z ]+?)"', text )
        seen.update( found )
        if re.search( r"^DATA_SUBDIR_KEY\s*=", text, re.MULTILINE ): readers.append( rel )
    assert seen and seen <= known, f"unlisted kind: {seen - known}"
    assert readers == [ "src/cosa/repo/code_health_settings.py" ]
    assert len( re.findall( r'^[A-Z_]+_KIND\s*= "', read( "/" + readers[ 0 ] ), re.MULTILINE ) ) == 27


# kind -> the texts one production module holds when it acts on the setting. Matched outside code_health_settings.py.
READER_OF = {
    chs.LANGUAGES_KIND       : ( '[ "index_languages" ]', ),
    chs.SOURCE_DIRS_KIND     : ( '[ "index_source_dirs" ]', ),
    chs.TEST_DIRS_KIND       : ( '[ "index_test_dirs" ]', ),
    chs.EXCLUDE_KIND         : ( '[ "index_exclude" ]', ),
    chs.EXCLUDE_FILES_KIND   : ( '[ "index_exclude_files" ]', ),
    chs.MODULE_BASE_KIND     : ( '[ "index_module_base" ]', ),
    chs.WIKI_DIR_KIND        : ( "chs.wiki_dir(", ),
    chs.TITLE_KIND           : ( "def triage_payload(", '[ "title_prefix" ]' ),
    chs.CEILING_KIND         : ( "chs.duplicate_check_ceiling(", ),
    chs.JEV_LIMIT_KIND       : ( "chs.jev_token_limit(", ),
    chs.OWNER_KIND           : ( "repo_context(", '[ "triage_owner" ]' ),
    chs.MANAGER_KIND         : ( "repo_context(", '[ "accountable_manager" ]' ),
    chs.DAILY_CAP_KIND       : ( "chs.duplicate_check_daily_cap(", ),
    chs.CHECK_LANGUAGES_KIND : ( "chs.duplicate_check_languages(", ),
    chs.SAME_LANGUAGE_KIND   : ( "chs.duplicate_check_same_language_only(", ),
    chs.PURPOSE_RATE_KIND    : ( "chs.purpose_jobs_per_hour(", ),
    chs.MERGE_GATES_KIND     : ( "chs.merge_gates(", ),
    chs.MERGE_COMMAND_KIND   : ( "chs.merge_gate_command(", ),
    chs.MARKDOWN_SCOPE_KIND  : ( "chs.markdown_scope_file(", ),
    chs.REUSE_SINCE_KIND     : ( "chs.reuse_merge_gate_since(", ),
    chs.SHORTLIST_SINCE_KIND : ( "chs.reuse_shortlist_since(", ),
    chs.SHADOW_ENABLED_KIND  : ( "chs.repo_key( repo, chs.SHADOW_ENABLED_KIND", ),     # lupin_mcp.reuse_shadow reads these five through chs.repo_key
    chs.SHADOW_CEILING_KIND  : ( "chs.repo_key( repo, chs.SHADOW_CEILING_KIND", ),
    chs.SHADOW_LIFETIME_KIND : ( "chs.repo_key( repo, chs.SHADOW_LIFETIME_KIND", ),
    chs.SHADOW_WEEKLY_KIND   : ( "chs.repo_key( repo, chs.SHADOW_WEEKLY_KIND", ),
    chs.SHADOW_BUDGETS_KIND  : ( "chs.repo_key( repo, chs.SHADOW_BUDGETS_KIND", ),
    chs.MODEL_TRANSPORT_KIND : ( "chs.repo_model_transport(", ),
}
# Settings whose production reader lands with another step of the plan. A kind leaves this set when its reader merges.
PENDING = set()


def kinds_with_a_reader( sources ):
    """Ensures: returns the kinds with all reader texts in one other source."""
    return { kind for kind, tokens in READER_OF.items() if any( all( token in text for token in tokens ) for rel, text in sources.items() if rel != "src/cosa/repo/code_health_settings.py" ) }


def test_every_per_repo_kind_has_a_production_reader():
    """A pending kind that gains its reader turns this red, so the set cannot go stale."""
    sources = { rel: read( "/" + rel ) for rel in tracked_code() }
    assert set( READER_OF ) == set( chs.PER_REPO_KINDS )
    assert kinds_with_a_reader( sources ) == set( chs.PER_REPO_KINDS ) - PENDING


def test_the_reader_census_ignores_the_settings_module_and_finds_a_planted_reader():
    assert kinds_with_a_reader( { "src/cosa/repo/code_health_settings.py": "chs.jev_token_limit(" } ) == set()
    assert kinds_with_a_reader( { "src/x.py": "n = chs.jev_token_limit( config, name )" } ) == { chs.JEV_LIMIT_KIND }
