"""
A throwaway second repo for the code-health services (helper module, no tests).

It makes the repo's files, settings and job rows. The repo is added by configuration only.
The settings sit over Lupin's real INI values, and the job rows sit in a scratch registry.
"""
import hashlib
import pathlib
import shutil

from cosa.repo import code_health_settings as chs
from cosa.repo.duplicate_check import structural
from cosa.utils.csv_text import split_csv
from cosa.repo.symindex import dart_extractor
from cosa.repo.symindex.candidates import storage_paths
from tests.unit.symindex_helpers import make_repo
from tests.unit.test_duplicate_check_daily import commit
from tests.unit.test_job_registry_and_service import write_registry

NAME             = "scratch-app"
TITLE_PREFIX     = "[SCRATCH]"
OWNER            = "sam"
CHECK_JOB        = f"duplicate-check-{NAME}"
LIBRARIAN_JOB    = f"wiki-librarian-{NAME}"
CHECK_KEY        = f"epic:dupcheck-{NAME}-"
LIBRARIAN_KEY    = f"epic:wiki-librarian-{NAME}"
ROLLUP_PREFIX    = f"{TITLE_PREFIX} wiki-librarian rollup ({NAME}): "
WIKI_DIR         = "docs/wiki"
SOURCE_DIRS      = "pkg,lib"
EXCLUDED         = "tests,node_modules,generated"
DART_FILE        = '''/// Totals the marked items.
List<int> totalMarked( List<int> items ) {
  final tags = <String>[ "MARKB" ];
  final out = <int>[];
  for ( final item in items ) {
    out.add( item * 7 + tags.length );
  }
  return out;
}
'''
GENERATED_DART   = "int generatedOne() => 1;\n"


def make_scratch_repo( root ):
    """
    Turn an empty git repository into the second repo, with Python, script and Dart files.

    Requires:
        - root is an existing git repository on main with no `pkg` folder

    Ensures:
        - writes symindex_helpers.make_repo's tree into root, then Dart files under lib/ and one wiki capability page under WIKI_DIR
        - commits it all as one commit two days before the daily check's test clock
        - returns root
    """
    make_repo( root.parent, root.name )
    files = { "lib/totals.dart": DART_FILE, "lib/generated/gen.dart": GENERATED_DART, f"{WIKI_DIR}/capabilities/a.md": "# a\n", ".gitignore": ".claude/\n" }
    commit( root, files, "base", 48 )
    return root


def scratch_values( root, lupin_repos, model_id ):
    """
    Give the INI values that register the second repo.

    Requires:
        - root is the second repo's checkout; lupin_repos is Lupin's `external repos` text; model_id is the stand-in judge's model

    Ensures:
        - returns a dict of INI key to value: the repo's name added to `external repos`, its `external repo scratch-app *` keys and the stand-in model's daily budget
    """
    repo = { "path": str( root ), "index languages": "py,dart", "index source dirs": SOURCE_DIRS, "index exclude": EXCLUDED, "wiki dir": WIKI_DIR,
             "filed title prefix": TITLE_PREFIX, "duplicate check ceiling": "50", "duplicate check daily cap": "800", "duplicate check languages": "py,dart",
             "duplicate check same language only": "true", "triage owner": OWNER, "accountable manager": OWNER }
    return { "external repos": f"{lupin_repos}, {NAME}", "duplicate check daily call budget": f"{model_id}=100000",
             **{ f"external repo {NAME} {kind}": value for kind, value in repo.items() } }


class LayeredSettings:
    """A configuration that answers from the scratch values first, then from Lupin's INI."""

    def __init__( self, over, base ): self.over, self.base = over, base

    def get( self, key, default=None, silent=False, return_type="string" ):
        """
        Read one key.

        Ensures:
            - returns the scratch value when the key has one, split into a list for return_type list-string
            - else returns the answer of the base configuration
        """
        if key in self.over: return split_csv( self.over[ key ] ) if return_type == "list-string" else self.over[ key ]
        return self.base.get( key, default=default, silent=silent, return_type=return_type )

    def get_required( self, key, silent=False, return_type="string" ):
        """
        Read one key that must be set.

        Ensures:
            - returns the scratch value when the key has one, else the base configuration's required value

        Raises:
            - MissingConfigKeyError from the base configuration when neither has the key
        """
        if key in self.over: return self.over[ key ]
        return self.base.get_required( key, silent=silent, return_type=return_type )


def scratch_job_registry( home, root ):
    """
    Write a job registry that holds one row per scratch job.

    Requires:
        - home is a free folder that stands in for the code home when the registry is read; root is the second repo's checkout

    Ensures:
        - writes <home>/src/conf/job-registry.json with the two scratch rows, each with repo, repo_root, correlation_key and rollup_prefix
        - the run environment names the scratch roster
        - returns home
    """
    def row( job, module, key, summary, log ):
        """Ensures: returns one registry row of the second repo."""
        return { "job": job, "title": job, "description": "A scratch job.", "owner": OWNER, "repo": NAME, "repo_root": str( root ), "correlation_key": key,
                 "rollup_prefix": ROLLUP_PREFIX, "enabled_key": f"cron job {job} enabled", "schedule": [ { "cron": "30 10 * * *" }, { "after_boot_seconds": 600 } ],
                 "cron_managed": True, "cron_tag": job, "summary_path": summary, "cron_log": log,
                 "run": { "argv": [ "{python}", "-m", module ], "env": { "COSA_VOICE_MANAGERS__SCRATCH_APP": OWNER } } }
    jobs = [ row( CHECK_JOB, "lupin_mcp.duplicate_check_daily", CHECK_KEY, "{code_health}/duplicate-check-daily/job-summary.json", "{code_health}/duplicate-check-daily/daily.log" ),
             row( LIBRARIAN_JOB, "cosa.repo.symindex.librarian_tick", LIBRARIAN_KEY, "{data}/librarian/job-summary.json", "{data}/librarian/cron.log" ) ]
    return write_registry( home, jobs, { "run_env": { "LUPIN_ROOT": "{root}" } } )


def folder_snapshot( folder ):
    """
    Fingerprint every file under a folder.

    Ensures:
        - returns { relative path: sha256 of its bytes }, empty for a missing folder
    """
    folder = pathlib.Path( folder )
    return { p.relative_to( folder ).as_posix(): hashlib.sha256( p.read_bytes() ).hexdigest() for p in sorted( folder.rglob( "*" ) ) if p.is_file() }


def require_tools( root, dart=True ):
    """
    Stop a leg that lacks a tool, so that never reads as its expected failure.

    Requires:
        - root is the second repo's checkout

    Ensures:
        - returns None when node, the installed jscpd and, with dart, the Dart SDK and its pinned analyzer package are all found

    Raises:
        - RuntimeError naming node when it is missing
        - DuplicateCheckError DEPENDENCY_MISSING when jscpd is missing
        - DependencyMissing, with what "dart" or "analyzer", when dart is asked for and either is missing
    """
    if shutil.which( "node" ) is None: raise RuntimeError( "node is missing; this leg fails, it is not skipped" )
    structural._jscpd_script()
    if dart: dart_extractor.check_dependencies( root )


def mobile_index_keys_blank():
    """Ensures: returns each `external repo lupin-mobile index *` key mapped to blank."""
    return { chs.repo_key( "lupin-mobile", kind ): "" for kind in chs.PER_REPO_KINDS if kind.startswith( "index " ) }


def blank_mobile_index_keys( monkeypatch ):
    """
    Make the process's own configuration answer blank for the mobile index keys.

    Ensures:
        - a fixture tree named lupin-mobile is then indexed by detection, whatever the committed INI holds
        - every other key reads as committed
    """
    real = storage_paths.build_config
    monkeypatch.setattr( storage_paths, "build_config", lambda: LayeredSettings( mobile_index_keys_blank(), real() ) )
