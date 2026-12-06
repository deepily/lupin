"""
No code names the retired trust system: its packages, routes, pages or two tables.

The trust system is obsolete as of v0.2.4 and was removed in v0.2.5. The walk reads every tracked source,
page, script and settings file. Migrations, history and research documents keep the old names.
"""
import re
import subprocess

import cosa.utils.util as cu
from tests.unit.test_duplicate_check_independence_census import imported_names


_ROOT     = cu.get_project_root()
_SUFFIXES = ( ".py", ".ts", ".js", ".html", ".sql", ".ini" )

# a path holding one of these segments keeps the old names as history
_EXEMPT_PARTS = ( "migrations/versions/", "/rnd/", "/history/", "/post-games/" )

# the alembic tests check the old migrations; the missing-vectors script is a dated one-off analysis
_EXEMPT_NAMES = ( "src/scripts/sql/missing-vectors-step0.sql", "src/tests/unit/test_trust_system_census.py" )
_EXEMPT_PREFIXES = ( "src/tests/unit/test_alembic_", "src/tests/smoke/test_alembic_" )

# the notification proxy's own response route, which stays
_KEPT_ROUTE = "/api/proxy/respond"

_PATTERNS = {
    "the decision proxy package" : r"agents[./]decision_proxy|from \.+decision_proxy",
    "the swe team proxy package" : r"swe_team[./]proxy\b",
    "the strategy builder"       : r"\bstrategy_builder\b",
    "the repository module"      : r"\bproxy_decision_repository\b",
    "a trust route"              : r"/api/proxy\b",
    "a trust page"               : r"/app/admin/proxy-",
    "a trust table"              : r"\b(?:proxy_decisions|trust_states)\b",
}

# the two removed packages, found again in each python import so that "from x import y" and relative forms count
_PACKAGES = {
    "the decision proxy package" : "cosa.agents.decision_proxy",
    "the swe team proxy package" : "cosa.agents.swe_team.proxy",
}


def exempt( path ):
    """
    Say whether a tracked path may keep the old names.

    Requires:
        - path is a repository-relative path with forward slashes

    Ensures:
        - returns True for migrations, history, research documents, the alembic tests, the one analysis script and this file
    """
    return path in _EXEMPT_NAMES or path.startswith( _EXEMPT_PREFIXES ) or any( part in f"/{path}" for part in _EXEMPT_PARTS )


def findings( path, text ):
    """
    List the trust system names in one file's text.

    Requires:
        - path is repository-relative; text is its content, and parses when path ends in .py and says "proxy"

    Ensures:
        - returns one "path:line: what" string for each pattern a line matches
        - for a .py file, also returns "path: what" for an import of a removed package that no line matched
        - a relative import is resolved against the package the path sits in
        - the notification proxy's response route is not a finding
    """
    found = []
    for number, line in enumerate( text.split( "\n" ), 1 ):
        line = line.replace( _KEPT_ROUTE, "" )
        found += [ f"{path}:{number}: {what}" for what, pattern in _PATTERNS.items() if re.search( pattern, line ) ]
    if path.endswith( ".py" ) and "proxy" in text:
        names = imported_names( text, ".".join( path.removeprefix( "src/" ).split( "/" )[ :-1 ] ) )
        found += [ f"{path}: {what}" for what, package in _PACKAGES.items()
                   if any( f"{name}.".startswith( f"{package}." ) for name in names ) and not any( hit.endswith( what ) for hit in found ) ]
    return found


def _tracked():
    out = subprocess.run( [ "git", "ls-files", "-z" ], cwd=_ROOT, capture_output=True, text=True, check=True, timeout=60 ).stdout
    return [ path for path in out.split( "\0" ) if path.endswith( _SUFFIXES ) and not exempt( path ) ]


def test_no_tracked_file_names_the_retired_trust_system():
    paths = _tracked()
    assert len( paths ) > 1000, f"only {len( paths )} files were walked: the walk is broken"
    found = []
    for path in paths:
        try:
            with open( f"{_ROOT}/{path}", encoding="utf-8", errors="replace" ) as handle: found += findings( path, handle.read() )
        except FileNotFoundError:
            continue   # deleted in the working tree and not yet staged
    assert found == [], "\n".join( found )


def test_the_check_finds_each_name_it_looks_for():
    specimens = [
        "from cosa.agents.decision_proxy import config", "from cosa.agents.swe_team.proxy import x", "import strategy_builder",
        "x = 'proxy_decision_repository'", "fetch( '/api/proxy/mode' )", "href='/app/admin/proxy-ratify'", "SELECT 1 FROM trust_states",
    ]
    assert [ len( findings( "f.py", line ) ) for line in specimens ] == [ 1 ] * len( specimens )


def test_the_check_finds_each_way_of_importing_a_removed_package():
    specimens = [
        ( "src/cosa/rest/routers/websocket.py", "from cosa.agents import decision_proxy" ),
        ( "src/cosa/rest/a.py",                 "from cosa.agents.swe_team import proxy" ),
        ( "src/cosa/agents/swe_team/a.py",      "from .proxy import x" ),
        ( "src/cosa/agents/swe_team/a.py",      "from . import proxy" ),
        ( "src/cosa/agents/swe_team/__init__.py", "from .proxy import x" ),
        ( "src/cosa/agents/a.py",               "from . import (\n    decision_proxy,\n)" ),
        ( "src/cosa/agents/test_suite/a.py",    "def f():\n    from ..swe_team import proxy as p" ),
    ]
    assert [ len( findings( path, text ) ) for path, text in specimens ] == [ 1 ] * len( specimens )
    lookalikes = [
        ( "src/cosa/agents/a.py",          "from . import notification_proxy" ),
        ( "src/cosa/rest/a.py",            "from .proxy import x" ),
        ( "src/cosa/agents/swe_team/a.py", "from .proxy_free import x" ),
    ]
    assert [ findings( path, text ) for path, text in lookalikes ] == [ [] ] * len( lookalikes )


def test_the_check_leaves_the_notification_proxy_and_the_forecaster_alone():
    kept = [ "endpoint='/api/proxy/respond'", "from cosa.agents.notification_proxy import x", "prediction_decisions", "proxy_decision_embeddings" ]
    assert [ findings( "f.py", line ) for line in kept ] == [ [] ] * len( kept )


def test_only_history_and_the_alembic_tests_are_exempt():
    assert exempt( "src/migrations/versions/a.py" ) and exempt( "src/rnd/a.py" ) and exempt( "src/tests/unit/test_alembic_x.py" )
    assert not exempt( "src/cosa/rest/postgres_models.py" ) and not exempt( "src/tests/unit/test_lazy_exports.py" )
