"""
Allowlist policy for caller-supplied pytest arguments.

The defect this closes: `POST /api/v2/submit` accepts a free-form `pytest_args` string.
It shlex-parses the string and hands the tokens to
`subprocess.Popen( [ "bash", script_path ] + args )`, with only `--bg` stripped.
There is no `shell=True`, so shell metacharacters are not the vector.
A metacharacter denylist would buy nothing.

The actual vector needs no shell at all: **pytest imports every path it is asked to
collect**. A caller who can put an arbitrary path into `pytest_args` gets that file
imported by the runner, as the server's OS user. There is no sandbox and no import
allowlist. `pytest /tmp/evil.py` is arbitrary code execution spelled as a test run.

The control is an allowlist, not a denylist. Every token must be one of three things.
It is a flag this policy recognises, or a value bound to a flag that takes one.
Otherwise it is a test path that resolves inside a permitted test root.
Anything else is refused.
A denylist has to anticipate the attack. An allowlist only has to enumerate the
legitimate surface, which is small and already known. The flag sets below come from a
census of every `pytest_args` usage in the tree.

Where this is enforced: **job build is the authoritative point**, because every path
into execution runs through it. That covers HTTP submits, jobs rehydrated from
persistence, and side channels such as capture-bounce-resubmit.py. A submit-only check
would leave all of those unguarded. The router calls the same function, so a bad request
is refused at the door with a clear 400. That is usability, not the control.
One function serves both so the two cannot drift apart.

What this policy does not do: it does not decide who may submit. That is a separate
role question. Admin is very likely the wrong grain, because every seat account holds
`['user']`, and an admin gate would lock out the only legitimate submitter.
This module is the control that holds even for a caller who is authorised and wrong.
"""

import os
import shlex
from cosa.utils.csv_text import split_csv


# ---- The legitimate surface -------------------------------------------------
# Sources: a census of every pytest_args usage in the tree, plus the per-suite
# INI keys at the `test suite <suite> extra pytest args` keys in lupin-app.ini. Adding a flag here is a deliberate act;
# a flag absent from these sets is refused, which is the point.

# Flags that stand alone and take no value.
ALLOWED_BARE_FLAGS = {
    "-v", "-vv", "-vvv", "-q", "-qq", "-x", "-s", "-l",
    "--verbose", "--quiet", "--exitfirst", "--no-header",
    "--bg",                     # stripped downstream; harmless to accept here
    "--auto-proxy", "--no-confirm", "--update-snapshots", "--include-opus",
    "--all", "--fail-fast", "--continue-on-failure", "--dry-run",
    "--collect-only", "--co", "--lf", "--ff", "--strict-markers",
}

# Flags that take a value, either as `--flag=value` or as two tokens.
# For -k / -m the value is matched against collected test NAMES and is never
# executed or opened, so free text is safe there.
ALLOWED_VALUE_FLAGS = {
    # For -k / -m the value is matched against collected test NAMES and is never
    # imported or opened, so free text is safe there.
    "-k", "-m",
    "--maxfail", "--tb",
    "--cost-cap-usd", "--group", "--scenario-id", "--durations",
    "--timeout", "--log-cli-level",
    # Path-valued, and therefore ALSO in PATH_VALUE_FLAGS below. They must be
    # listed here too or they are refused outright rather than confined — which
    # is exactly what happened on the first run of the attack probe, and would
    # have broken the two real --deselect and three real --ignore usages in the
    # tree. A flag that is confined but not recognised is not a stricter guard,
    # it is a broken one.
    "--deselect", "--ignore",
    # pytest-playwright recording. --video is limited by VALUE_CHOICES and
    # --output is a delete target, limited to OUTPUT_ROOT.
    "--video", "--output",
}

# Value flags that accept only these values.
VALUE_CHOICES = { "--video": ( "on", "retain-on-failure" ) }

# The only folder `--output` may name, or sit under, relative to project root.
# pytest-playwright runs rmtree on the --output folder at session start, so "anywhere
# under io/" would let a submit delete all of io/: tracked visual baselines, reports,
# write-ups and mementos. This folder holds recordings and nothing else.
OUTPUT_ROOT = "io/playwright-output"

# ---- Flags deliberately NOT allowed, and why ---------------------------------
# Recorded rather than merely omitted, because the next person to widen this
# allowlist needs to know these were considered and refused on purpose.
#
#   -p / --plugin  ARBITRARY CODE EXECUTION. `-p <module>` makes pytest IMPORT
#                  that module before collection. It is not a path, so path
#                  confinement never applies to it. This author originally had
#                  -p in the allowlist above; Maria found it and it was proven
#                  live — `pytest -p evil_plugin --collect-only` executed the
#                  module body and wrote a file, as uid 1001, straight through
#                  the guard that exists to prevent exactly that. There is no
#                  caller-legitimate use of -p in this repo's census.
#
#   --junit-xml    A caller-controlled WRITE path. Confining it to the test
#   --junitxml     roots does not make it safe — that is where the source lives,
#                  so a caller could overwrite src/tests/conftest.py, which
#                  pytest imports on the next run. The job appends its own
#                  --junit-xml in TestSuiteJob._run_suite (agents/test_suite/job.py) after validation, so nothing
#                  legitimate needs the caller to supply one.
#
#   --tracing      Not needed for a demo video; traces also hold DOM snapshots and
#   --screenshot   network bodies, so allow them only when something asks for them.
#
#   --rootdir      Relocates pytest's config discovery, which changes which
#                  conftest.py is imported.
#
#   -n             xdist worker count. Harmless in itself, but absent from the
#                  census; it can be added deliberately if something needs it.
#
# THE SHAPE OF BOTH REAL HOLES: a flag whose VALUE is a module name or a write
# target rather than a read path. Path confinement does not reach either one.
# Before adding any flag here, ask what its value NAMES — not whether it looks
# dangerous.

# Value-taking flags whose value IS a filesystem path and must be confined.
# NOTE these are all READ paths. --junit-xml was here and has been removed: it is
# a WRITE path, and confinement to the test roots would have licensed overwriting
# src/tests/conftest.py rather than preventing it.
PATH_VALUE_FLAGS = { "--deselect", "--ignore" }

# Test roots a caller-supplied path may resolve inside, relative to project root.
ALLOWED_TEST_ROOTS = ( "src/tests", "src/cosa/tests" )

# A single argument longer than this is refused outright. Nothing in the census
# came close; an enormous token is a smell, not a test selector.
MAX_ARG_LENGTH = 512
MAX_ARG_COUNT  = 64


class PytestArgsRejected( ValueError ):
    """Raised when caller-supplied pytest args fail the allowlist."""
    pass


def _flag_name( token ):
    """
    Ensures:
        - "--tb=short" -> "--tb";  "-k" -> "-k";  "src/tests/x.py" -> None
        - never raises
    """
    if not token.startswith( "-" ): return None
    return token.split( "=", 1 )[ 0 ]


def _path_is_confined( raw_path, project_root ):
    """
    Return True if a caller's test path resolves inside an allowed test root.

    Requires:
        - raw_path is a caller token, possibly carrying a `::nodeid` suffix
        - project_root is an absolute path to the repository root

    Ensures:
        - returns True iff the path portion resolves inside one of
          ALLOWED_TEST_ROOTS after symlink and `..` resolution
        - an absolute path outside those roots returns False
        - traversal ("../../etc/passwd") returns False, because resolution
          happens before the prefix check rather than after it
        - never raises
    """
    # A pytest node id is "<path>::<class>::<test>" — only the path half is a file.
    path_part = raw_path.split( "::", 1 )[ 0 ]
    if not path_part: return False

    candidate = path_part if os.path.isabs( path_part ) else os.path.join( project_root, path_part )
    resolved  = os.path.realpath( candidate )

    for root in ALLOWED_TEST_ROOTS:
        root_resolved = os.path.realpath( os.path.join( project_root, root ) )
        # The trailing separator matters: without it "/a/src/testsEVIL" would
        # pass a prefix check against "/a/src/tests".
        if resolved == root_resolved or resolved.startswith( root_resolved + os.sep ):
            return True
    return False


def _output_path_is_confined( raw_path, project_root ):
    """
    Return True if an `--output` value names OUTPUT_ROOT or a folder under it.

    Requires:
        - raw_path is a caller token
        - project_root is an absolute path to the repository root

    Ensures:
        - returns True iff the whole value resolves to OUTPUT_ROOT or below it,
          after symlink and `..` resolution; `::` is not treated as a node id
        - returns False when OUTPUT_ROOT itself is a symlink that leads elsewhere
        - never raises
    """
    resolved = os.path.realpath( os.path.join( project_root, raw_path ) )
    # Only io/ is resolved, not the last component: a symlink there must not move the root.
    io_dir, leaf = OUTPUT_ROOT.split( "/" )
    root         = os.path.join( os.path.realpath( os.path.join( project_root, io_dir ) ), leaf )
    return resolved == root or resolved.startswith( root + os.sep )


def _check_flag_value( flag, value, project_root ):
    """
    Refuse a value that its flag does not permit.

    Requires:
        - flag is a member of ALLOWED_VALUE_FLAGS
        - value is the caller's value for it, from either spelling

    Ensures:
        - returns None when the flag puts no limit on the value, or the value meets it

    Raises:
        - PytestArgsRejected naming the flag and the value
    """
    if flag in PATH_VALUE_FLAGS and not _path_is_confined( value, project_root ):
        raise PytestArgsRejected(
            f"path for {flag} must resolve inside {' or '.join( ALLOWED_TEST_ROOTS )}: {value!r}"
        )
    if flag in VALUE_CHOICES and value not in VALUE_CHOICES[ flag ]:
        raise PytestArgsRejected(
            f"{flag} must be {' or '.join( VALUE_CHOICES[ flag ] )}: {value!r}"
        )
    if flag == "--output" and not _output_path_is_confined( value, project_root ):
        raise PytestArgsRejected( f"path for --output must resolve inside {OUTPUT_ROOT}: {value!r}" )


def validate_pytest_args( tokens, project_root ):
    """
    Validate already-parsed pytest argument tokens against the allowlist.

    Requires:
        - tokens is a list of strings (typically the output of shlex.split)
        - project_root is an absolute path to the repository root

    Ensures:
        - returns None when every token is permitted
        - raises PytestArgsRejected naming the offending token and the reason
          when any token is not a recognised flag, a value bound to one, or a
          path confined to an allowed test root
        - `--video` takes only the VALUE_CHOICES values, and `--output` only a
          folder at or under OUTPUT_ROOT, in both spellings
        - the message echoes only the offending token, so a refusal cannot be
          used to reflect arbitrary content back to a caller

    Raises:
        - PytestArgsRejected on the first violation
    """
    if len( tokens ) > MAX_ARG_COUNT:
        raise PytestArgsRejected( f"too many pytest args: {len( tokens )} > {MAX_ARG_COUNT}" )

    expecting_value_for = None

    for token in tokens:
        if len( token ) > MAX_ARG_LENGTH:
            raise PytestArgsRejected( f"pytest arg exceeds {MAX_ARG_LENGTH} characters" )
        if "\x00" in token:
            raise PytestArgsRejected( "pytest arg contains a null byte" )

        # This token is the value of the flag seen on the previous iteration.
        if expecting_value_for is not None:
            flag                = expecting_value_for
            expecting_value_for = None
            _check_flag_value( flag, token, project_root )
            continue

        name = _flag_name( token )

        if name is None:
            # A bare token is a test path. THIS is the branch that matters:
            # pytest IMPORTS whatever it collects, so an unconfined path here
            # is arbitrary code execution.
            if not _path_is_confined( token, project_root ):
                raise PytestArgsRejected(
                    f"test path must resolve inside {' or '.join( ALLOWED_TEST_ROOTS )}: {token!r}"
                )
            continue

        if name in ALLOWED_BARE_FLAGS:
            if "=" in token:
                raise PytestArgsRejected( f"{name} takes no value" )
            continue

        if name in ALLOWED_VALUE_FLAGS:
            if "=" in token:
                value = token.split( "=", 1 )[ 1 ]
                if not value:
                    raise PytestArgsRejected( f"{name} given an empty value" )
                _check_flag_value( name, value, project_root )
            else:
                expecting_value_for = name
            continue

        raise PytestArgsRejected( f"unrecognised pytest arg: {token!r}" )

    if expecting_value_for is not None:
        raise PytestArgsRejected( f"{expecting_value_for} is missing its value" )

    return None


def parse_and_validate( pytest_args_string, project_root ):
    """
    Parse a caller's raw pytest_args string and validate it.

    Requires:
        - pytest_args_string is a string or None
        - project_root is an absolute path to the repository root

    Ensures:
        - returns [] for None / empty / whitespace-only input
        - returns the shlex-parsed token list when every token is permitted
        - raises PytestArgsRejected on unbalanced quotes or any allowlist
          violation, so a bad request is refused at the door rather than at
          run time

    Raises:
        - PytestArgsRejected
    """
    if not pytest_args_string or not pytest_args_string.strip():
        return []

    try:
        tokens = shlex.split( pytest_args_string )
    except ValueError as error:
        raise PytestArgsRejected( f"could not parse pytest_args: {error}" )

    validate_pytest_args( tokens, project_root )
    return tokens


# ═══════════════════════════════════════════════════════════════════════════════
# The per-test timeout / suite budget contradiction guard (row 64677f38)
# ═══════════════════════════════════════════════════════════════════════════════
#
# WHAT KILLED ATTEMPT 11 OF THE PAIRED RUN: the submit carried `--timeout 5400`
# as ordinary hygiene. pytest-timeout is PER TEST, so it capped the paired test
# at 90 minutes — a test the operator had deliberately granted 8.3 hours by
# raising SUITE_TIMEOUTS_SECONDS["integration"] to 30000s for exactly that run.
# ~4.8 hours of live traffic died at the 90-minute mark.
#
# 🔴 WHY NO EXISTING TEST COULD HAVE CAUGHT IT, and this is the reusable part:
# test_paired_n_fits_integration_timeout.py guards this hazard and PASSES. It
# compares the corpus size against the SUITE budget — both of which live in
# files it can read. The 90-minute cap was never in a file. It was typed into a
# submit request. The run had eight hours of permission and was handed a
# ninety-minute stopwatch at the door, with nothing watching the door.
#
# ⇒ THE GUARD BELONGS AT THE DOOR, not in a file-reading test.
#
# ⚠️ THE COST OF THIS RULE, stated rather than discovered later: it refuses a
# genuinely reasonable thing — a short per-test cap on a long suite, reached for
# to get a traceback out of one hung test instead of a killed suite. That is a
# real use and this guard costs it. It is refused anyway because the two numbers
# together state two contradictory intentions: a suite budget of N seconds says
# "some test here may legitimately run N seconds", and a per-test cap below N
# says "no test here may". Somebody must say which they meant, and the cheapest
# moment to make them say it is before the run, not four hours in.

def find_per_test_timeout( tokens ):
    """
    Return the caller's `--timeout` value in seconds, or None if absent.

    Requires:
        - tokens is a list of already-shlex-split argument strings

    Ensures:
        - handles both spellings: `--timeout 5400` and `--timeout=5400`
        - returns a float, or None when the flag is absent
        - returns None for a non-numeric value rather than raising — the
          allowlist owns argument well-formedness; this function owns only the
          budget contradiction, and two guards that both police the same thing
          drift apart
    """
    for i, token in enumerate( tokens ):
        if _flag_name( token ) != "--timeout": continue
        raw = token.split( "=", 1 )[ 1 ] if "=" in token else (
            tokens[ i + 1 ] if i + 1 < len( tokens ) else None )
        if raw is None: return None
        try:
            return float( raw )
        except ValueError:
            return None
    return None


def validate_timeout_against_suite_budget( tokens, test_types, suite_budgets, default_budget ):
    """
    Refuse a per-test timeout shorter than the budget of any suite it will run under.

    Requires:
        - tokens is a list of already-shlex-split argument strings
        - test_types is a comma-separated string or a list of suite names
        - suite_budgets maps suite name -> whole-suite timeout in seconds
        - default_budget is the seconds applied to a suite absent from the map

    Ensures:
        - returns None when there is no `--timeout`, or when it is >= every
          budget it runs under (the common case costs one dict lookup)
        - raises PytestArgsRejected naming both numbers, the suite they clash
          on, and the two ways forward — a refusal that does not say what to do
          instead just gets worked around

    Raises:
        - PytestArgsRejected
    """
    per_test = find_per_test_timeout( tokens )
    if per_test is None: return None

    if isinstance( test_types, str ):
        suites = split_csv( test_types )
    else:
        suites = [ str( s ).strip() for s in ( test_types or [] ) if str( s ).strip() ]

    for suite in suites:
        budget = suite_budgets.get( suite, default_budget )
        if per_test < budget:
            raise PytestArgsRejected(
                f"refusing this submit: --timeout {per_test:.0f} is a PER-TEST cap, and it is "
                f"shorter than the {budget:.0f}s whole-suite budget the '{suite}' suite runs "
                f"under. Those two numbers contradict each other — the suite budget says a test "
                f"here may legitimately run {budget:.0f}s, and the per-test cap says none may. "
                f"This is what killed attempt 11 of the paired eval: a 5400s cap silently "
                f"truncated a run that had been granted 30000s, ~4.8 hours in. "
                f"Either drop --timeout (the suite budget already stops a runaway run), or raise "
                f"it to at least {budget:.0f}, or lower the '{suite}' suite budget if the shorter "
                f"cap is what you actually meant."
            )
    return None
