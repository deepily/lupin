"""
The code check: a drawing's `code` sources against the symbol index of the repo they name.

Venue: :7999-eligible. Every repo is built under the test's temporary folder, and nothing else is written.
"""
import json
import pathlib
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.agents.process_explainer import code_check
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo.symindex import build
from cosa.rest.routers._scope_registry import ScopeConfig

ARGS     = ( "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini "
             "config_block_id=Lupin:+Development" )
REPO     = "unified-headless-wrapper"
GATE     = f"{REPO}:uhw_kernel.gate.decide"
MATCH    = f"{REPO}:uhw_trust_gate.act_rules.match_acts"
METHOD   = f"{REPO}:uhw_kernel.gate.Gate.ask"
HIDDEN   = f"{REPO}:uhw_kernel.gate._hidden"
FIXTURE  = cu.get_project_root() + "/src/tests/unit/fixtures/process_explainer/kernel-architecture.scenes.json"
GATE_PY  = '''"""The gate."""


def decide( command ):
    """Say whether a command may run."""
    return command == "ls"


def _hidden():
    return 1


class Gate:
    """Holds the rules."""

    def ask( self, command ):
        return decide( command )
'''
MATCH_PY = 'def match_acts( line ):\n    """Match a line."""\n    return [ line ]\n'


@pytest.fixture
def config( monkeypatch ):
    """The real manager over the real INI; a fresh singleton before and after."""
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    yield mgr
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


def write( root, rel, text ):
    path = root / rel
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( text, encoding="utf-8" )


@pytest.fixture
def root( tmp_path ):
    """A design repo with the two folders the committed settings read."""
    root = tmp_path / REPO
    write( root, "src/uhw_kernel/__init__.py", "" )
    write( root, "src/uhw_kernel/gate.py", GATE_PY )
    write( root, "src/uhw_trust_gate/__init__.py", "" )
    write( root, "src/uhw_trust_gate/act_rules.py", MATCH_PY )
    write( root, "src/uhw_kernel/tests/test_gate.py", "def test_decide():\n    pass\n" )
    return root


@pytest.fixture
def repos( root ):
    return { REPO: ScopeConfig( name=REPO, root=str( root ), allowed_prefixes=() ) }


def drawing( *codes ):
    """A scene file with the first code on an arrow and the others on elements."""
    data = { "elements": {}, "arrows": { "now": [] } }
    for number, code in enumerate( codes ):
        if number == 1: data[ "arrows" ][ "now" ].append( { "name": "x", "from": "a", "to": "b", "source": { "code": code } } )
        else: data[ "elements" ][ f"box{number}" ] = { "now": { "column": 1, "row": 1, "label": "B", "kind": "service", "source": { "code": code } } }
    return data


def commit( root ):
    for args in ( [ "init", "-q" ], [ "add", "." ], [ "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x" ] ):
        subprocess.run( [ "git", *args ], cwd=root, check=True, capture_output=True )
    return subprocess.run( [ "git", "rev-parse", "HEAD" ], cwd=root, check=True, capture_output=True, text=True ).stdout.strip()


# ---- what is found


def test_a_name_in_the_index_passes_and_gives_its_pin( repos, config ):
    report = code_check.check_code( drawing( GATE, MATCH ), repos, config=config )
    assert report[ "verdict" ] == code_check.PASSED
    assert sorted( report[ "pins" ] ) == sorted( [ GATE, MATCH ] )
    assert all( len( pin ) == 10 for pin in report[ "pins" ].values() )
    assert report[ "refused" ] == report[ "changed" ] == report[ "could_not_check" ] == []


def test_a_class_a_method_and_a_private_function_are_found( repos, config ):
    report = code_check.check_code( drawing( METHOD, HIDDEN ), repos, config=config )
    assert report[ "verdict" ] == code_check.PASSED
    assert sorted( report[ "pins" ] ) == sorted( [ METHOD, HIDDEN ] )


def test_every_name_found_with_no_approved_pin_is_listed_once( repos, config ):
    report = code_check.check_code( drawing( GATE, MATCH, GATE ), repos, approved={ MATCH: "x" * 10 }, config=config )
    assert report[ "unpinned" ] == [ GATE ]


def test_a_drawing_with_no_code_passes_and_reads_no_repo( config ):
    report = code_check.check_code( { "elements": {}, "arrows": {} }, {}, config=config )
    assert report == { "verdict": "passed", "commits": {}, "clean": {}, "pins": {}, "unpinned": [], "refused": [], "changed": [], "could_not_check": [] }


def test_a_repo_is_read_once_for_all_its_names( repos, config, monkeypatch ):
    calls = []
    real  = build.collect
    monkeypatch.setattr( build, "collect", lambda spec: calls.append( spec.name ) or real( spec ) )
    code_check.check_code( drawing( GATE, MATCH, METHOD ), repos, config=config )
    assert calls == [ REPO ]


def test_the_sources_are_listed_with_the_words_the_reader_uses():
    data = drawing( GATE, MATCH, METHOD )
    data[ "elements" ][ "plain" ] = { "now": { "column": 1, "row": 1, "label": "P", "kind": "service", "source": { "quote": "q" } } }
    assert code_check.read_code_sources( data ) == [ ( "element 'box0' in state 'now'", GATE ), ( "element 'box2' in state 'now'", METHOD ), ( "arrow 1 in state 'now'", MATCH ) ]


# ---- a made-up name


def test_a_made_up_name_is_refused_naming_its_place( repos, config ):
    report = code_check.check_code( drawing( GATE, f"{REPO}:uhw_kernel.gate.make_believe" ), repos, config=config )
    assert report[ "verdict" ] == code_check.REFUSED
    assert report[ "refused" ] == [ f"arrow 1 in state 'now': the code '{REPO}:uhw_kernel.gate.make_believe' is not in the index of the repo '{REPO}'" ]
    assert list( report[ "pins" ] ) == [ GATE ]


@pytest.mark.parametrize( "name", [ "uhw_kernel.gate", "gate.decide", "src.uhw_kernel.gate.decide", "uhw_kernel.tests.test_gate.test_decide", "uhw_kernel.gate.decide.extra" ] )
def test_a_name_that_is_not_a_symbol_of_the_two_folders_is_refused( repos, config, name ):
    assert code_check.check_code( drawing( f"{REPO}:{name}" ), repos, config=config )[ "verdict" ] == code_check.REFUSED


def test_a_name_removed_from_the_code_is_refused_though_it_was_approved( root, repos, config ):
    approved = code_check.check_code( drawing( GATE ), repos, config=config )[ "pins" ]
    write( root, "src/uhw_kernel/gate.py", GATE_PY.replace( "def decide(", "def decide_now(" ) )
    report   = code_check.check_code( drawing( GATE ), repos, approved=approved, config=config )
    assert report[ "verdict" ] == code_check.REFUSED
    assert report[ "changed" ] == []


# ---- a changed function


def test_a_changed_body_is_reported_with_both_pins( root, repos, config ):
    approved = code_check.check_code( drawing( GATE, MATCH ), repos, config=config )[ "pins" ]
    write( root, "src/uhw_kernel/gate.py", GATE_PY.replace( 'command == "ls"', 'command == "pwd"' ) )
    report   = code_check.check_code( drawing( GATE, MATCH ), repos, approved=approved, config=config )
    assert report[ "verdict" ] == code_check.REPORTED
    assert [ entry[ "code" ] for entry in report[ "changed" ] ] == [ GATE ]
    assert report[ "changed" ][ 0 ][ "approved" ] == approved[ GATE ] != report[ "changed" ][ 0 ][ "now" ] == report[ "pins" ][ GATE ]
    assert report[ "changed" ][ 0 ][ "message" ] == f"element 'box0' in state 'now': the code '{GATE}' changed since it was approved, from pin {approved[ GATE ]} to {report[ 'pins' ][ GATE ]}"
    assert report[ "pins" ][ MATCH ] == approved[ MATCH ]


def test_a_changed_signature_is_reported( root, repos, config ):
    approved = code_check.check_code( drawing( GATE ), repos, config=config )[ "pins" ]
    write( root, "src/uhw_kernel/gate.py", GATE_PY.replace( "def decide( command ):", "def decide( command, strict=False ):" ) )
    assert code_check.check_code( drawing( GATE ), repos, approved=approved, config=config )[ "verdict" ] == code_check.REPORTED


@pytest.mark.parametrize( "edit", [ lambda text: text.replace( "    return command", "    # a note for the reader\n    return command" ),
                                    lambda text: text.replace( "return command == \"ls\"", "return command == \"ls\"  # same test" ),
                                    lambda text: text.replace( "\n\n\ndef _hidden", "\n\n\n# another comment\n\n\ndef _hidden" ) ],
                         ids=[ "own line", "end of line", "between functions" ] )
def test_a_comment_added_changes_nothing( root, repos, config, edit ):
    approved = code_check.check_code( drawing( GATE, METHOD ), repos, config=config )[ "pins" ]
    write( root, "src/uhw_kernel/gate.py", edit( GATE_PY ) )
    assert ( root / "src/uhw_kernel/gate.py" ).read_text() != GATE_PY
    report   = code_check.check_code( drawing( GATE, METHOD ), repos, approved=approved, config=config )
    assert report[ "verdict" ] == code_check.PASSED
    assert report[ "pins" ] == approved


def test_a_pin_that_matches_passes_and_is_not_listed_as_unpinned( repos, config ):
    approved = code_check.check_code( drawing( GATE ), repos, config=config )[ "pins" ]
    report   = code_check.check_code( drawing( GATE ), repos, approved=approved, config=config )
    assert ( report[ "verdict" ], report[ "unpinned" ], report[ "changed" ] ) == ( "passed", [], [] )


# ---- a repo the server cannot see


def test_a_repo_the_server_does_not_serve_gives_could_not_check( config ):
    report = code_check.check_code( drawing( GATE ), {}, config=config )
    assert report[ "verdict" ] == code_check.COULD_NOT_CHECK
    assert report[ "could_not_check" ] == [ { "repo": REPO, "message": f"{REPO}: could not check, the server does not serve the repo '{REPO}'" } ]
    assert report[ "pins" ] == {} and report[ "refused" ] == []


def test_a_repo_whose_folder_is_not_here_gives_could_not_check( tmp_path, config ):
    repos = { REPO: ScopeConfig( name=REPO, root=str( tmp_path / "nowhere" ), allowed_prefixes=() ) }
    report = code_check.check_code( drawing( GATE ), repos, config=config )
    assert report[ "verdict" ] == code_check.COULD_NOT_CHECK
    assert report[ "could_not_check" ][ 0 ][ "message" ] == f"{REPO}: could not check, the folder of the repo '{REPO}' is not on this server"


def test_a_repo_whose_settings_name_a_missing_folder_gives_could_not_check( root, repos, config ):
    for path in sorted( ( root / "src/uhw_trust_gate" ).rglob( "*" ), reverse=True ): path.unlink() if path.is_file() else path.rmdir()
    ( root / "src/uhw_trust_gate" ).rmdir()
    report = code_check.check_code( drawing( GATE ), repos, config=config )
    assert report[ "verdict" ] == code_check.COULD_NOT_CHECK
    assert report[ "could_not_check" ][ 0 ][ "message" ].startswith( f"{REPO}: could not check, the index of the repo '{REPO}' could not be built: external repo {REPO} index source dirs" )


def test_a_folder_that_is_not_a_git_tree_for_the_index_gives_could_not_check( repos, config, monkeypatch ):
    def refuse( *args, **kwargs ): raise code_check.sp.NotARepo( "not a git working tree: x" )
    monkeypatch.setattr( code_check.sp, "spec_for", refuse )
    report = code_check.check_code( drawing( GATE ), repos, config=config )
    assert report[ "verdict" ] == code_check.COULD_NOT_CHECK
    assert report[ "could_not_check" ][ 0 ][ "message" ] == f"{REPO}: could not check, the index of the repo '{REPO}' could not be built: not a git working tree: x"


def test_an_unseen_repo_is_said_once_however_many_names_it_holds( config ):
    report = code_check.check_code( drawing( GATE, MATCH, METHOD ), {}, config=config )
    assert len( report[ "could_not_check" ] ) == 1


def test_one_repo_unseen_does_not_hide_another_that_is_read( repos, config ):
    report = code_check.check_code( drawing( GATE, "other-repo:pkg.fn" ), repos, config=config )
    assert report[ "verdict" ] == code_check.COULD_NOT_CHECK
    assert list( report[ "pins" ] ) == [ GATE ]
    assert [ entry[ "repo" ] for entry in report[ "could_not_check" ] ] == [ "other-repo" ]


def test_a_file_the_index_could_not_read_makes_a_missing_name_could_not_check_and_not_refused( root, repos, config ):
    write( root, "src/uhw_kernel/broken.py", "def (:\n" )
    report = code_check.check_code( drawing( GATE, f"{REPO}:uhw_kernel.broken.run" ), repos, config=config )
    assert report[ "verdict" ] == code_check.COULD_NOT_CHECK
    assert report[ "refused" ] == []
    assert report[ "could_not_check" ][ 0 ][ "message" ] == f"arrow 1 in state 'now': could not check '{REPO}:uhw_kernel.broken.run', because the index could not read src/uhw_kernel/broken.py"
    assert list( report[ "pins" ] ) == [ GATE ]


# ---- the commit it was read at


def test_a_checkout_in_a_folder_of_another_name_is_read_under_the_repo_name( root, config ):
    moved = root.rename( root.parent / "checkout-copy" )
    repos = { REPO: ScopeConfig( name=REPO, root=str( moved ), allowed_prefixes=() ) }
    assert code_check.check_code( drawing( GATE ), repos, config=config )[ "verdict" ] == code_check.PASSED


def test_the_commit_the_code_was_read_at_is_recorded( root, repos, config ):
    sha = commit( root )
    assert code_check.read_commit( root ) == sha
    assert code_check.check_code( drawing( GATE ), repos, config=config )[ "commits" ] == { REPO: sha }


def test_a_folder_that_is_not_a_checkout_has_no_commit( root, repos, config ):
    assert code_check.read_commit( root ) is None
    assert code_check.check_code( drawing( GATE ), repos, config=config )[ "commits" ] == { REPO: None }


def test_git_missing_gives_no_commit( root, monkeypatch ):
    def missing( *args, **kwargs ): raise FileNotFoundError( "git" )
    monkeypatch.setattr( code_check.subprocess, "run", missing )
    assert code_check.read_commit( root ) is None


def test_git_that_times_out_gives_no_commit_and_unknown_cleanliness( root, monkeypatch ):
    seen = []
    def slow( argv, **kwargs ):
        seen.append( kwargs[ "timeout" ] )
        raise subprocess.TimeoutExpired( argv, kwargs[ "timeout" ] )
    monkeypatch.setattr( code_check.subprocess, "run", slow )
    assert ( code_check.read_commit( root ), code_check.read_clean( root ) ) == ( None, None )
    assert seen == [ 10, 10 ]


# ---- which verdict wins


def test_a_refusal_outranks_could_not_check_and_a_change( root, repos, config ):
    approved = code_check.check_code( drawing( GATE ), repos, config=config )[ "pins" ]
    write( root, "src/uhw_kernel/gate.py", GATE_PY.replace( '"ls"', '"pwd"' ) )
    data     = drawing( GATE, "other-repo:pkg.fn", f"{REPO}:uhw_kernel.gate.make_believe" )
    report   = code_check.check_code( data, repos, approved=approved, config=config )
    assert ( bool( report[ "refused" ] ), bool( report[ "could_not_check" ] ), bool( report[ "changed" ] ) ) == ( True, True, True )
    assert report[ "verdict" ] == code_check.REFUSED
    del data[ "elements" ][ "box2" ]
    assert code_check.check_code( data, repos, approved=approved, config=config )[ "verdict" ] == code_check.COULD_NOT_CHECK
    del data[ "arrows" ][ "now" ][ 0 ]
    assert code_check.check_code( data, repos, approved=approved, config=config )[ "verdict" ] == code_check.REPORTED


def test_the_process_own_manager_is_used_when_none_is_given( repos, monkeypatch ):
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    assert code_check.check_code( drawing( GATE ), repos )[ "verdict" ] == code_check.PASSED
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


# ---- the kernel map


def test_the_kernel_map_names_four_functions_and_the_code_check_reads_them_all():
    """The names come from the committed fixture, not from this test."""
    data  = json.load( open( FIXTURE, encoding="utf-8" ) )
    found = code_check.read_code_sources( data )
    assert sorted( code for _, code in found ) == sorted( [ GATE, MATCH, f"{REPO}:uhw_kernel.shim.jetski_family_hook.run", f"{REPO}:uhw_kernel.shim.jetski_family_hook.send_over_socket" ] )
    assert pathlib.Path( FIXTURE ).is_file()
