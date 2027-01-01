#!/usr/bin/env python3
"""
Shared factory for creating agentic jobs in CJ Flow (COSA Jobs Flow).

Extracted from TodoFifoQueue to enable both voice routing and REST endpoints
to create jobs identically. This eliminates duplicated job creation code.

Used by:
    - todo_fifo_queue.py (voice path via expeditor)
    - routers/deep_research.py (REST form submission)
    - routers/podcast_generator.py (REST form submission)
    - routers/deep_research_to_podcast.py (REST form submission)
    - v2 submit (agent router go to mock job — the retired mock-job door's two modes)
"""

import ast
import functools
import os
import shlex

from typing import Optional

from cosa.rest.v2.refusal import SubmitRefused
from cosa.utils.csv_text import split_csv

_SEMANTIC_NONE = { "default", "no limit", "none", "skip", "no", "" }


def _parse_optional_int( value, default=None ):
    """
    Safely parse a value to int, treating semantic strings as None.

    Requires:
        - value is a string, int, None, or other type

    Ensures:
        - Returns int if value is a valid numeric string or int
        - Returns default if value is None, empty, a semantic skip word, or unparseable
    """
    if not value or str( value ).strip().lower() in _SEMANTIC_NONE:
        return default
    try:
        return int( value )
    except ( ValueError, TypeError ):
        return default


def _parse_boolean( value, default=False ):
    """
    Safely parse a value to bool, treating semantic strings appropriately.

    Requires:
        - value is a string, bool, None, or other type

    Ensures:
        - Returns True for "yes", "true", "1", "enable", "enabled"
        - Returns False for all other strings including "no", "false", "0"
        - Returns default if value is None
        - Passes through bool values unchanged
    """
    if value is None: return default
    if isinstance( value, bool ): return value
    s = str( value ).lower().strip()
    return s in ( "yes", "true", "1", "enable", "enabled" )


def _parse_optional_boolean( value ):
    """
    Parse a tri-state boolean: True / False / None.

    Returns None for missing, empty, or semantic-none values (signals "use the
    INI default"). Returns bool for explicit True/False (signals "override the
    INI default for this run only").

    Args:
        value: bool, str, None, or other

    Returns:
        Optional[bool]: None if unset, True/False if explicitly set
    """
    if value is None: return None
    if isinstance( value, bool ): return value
    s = str( value ).strip().lower()
    if s in _SEMANTIC_NONE: return None
    if s in ( "yes", "true", "1", "enable", "enabled" ): return True
    if s in ( "false", "0", "disable", "disabled", "off" ): return False
    return None


def _parse_optional_float( value, default=None ):
    """
    Safely parse a value to float, treating semantic strings as None.

    Requires:
        - value is a string, float, int, None, or other type

    Ensures:
        - Returns float if value is a valid numeric string or number
        - Returns default if value is None, empty, a semantic skip word, or unparseable
    """
    if not value or str( value ).strip().lower() in _SEMANTIC_NONE:
        return default
    try:
        return float( value )
    except ( ValueError, TypeError ):
        return default


def _stamp_queue_directives( job, scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Put the caller's queue directives on a freshly-built job.

    Only a value the caller actually set is written, as every v1 door did. Writing an unset None
    or False over the constructor's defaults would let a silent submission overwrite a job class's choice.

    Requires:
        - job is a constructed AgenticJobBase subclass instance, or None

    Ensures:
        - returns None unchanged when handed None — the caller's "no such job" answer
        - a None job is a real case: `resume_job` returns None when the checkpoint read finds no
          row, or a row with no routing command, and stamping a schedule onto None would raise
          AttributeError instead of the "no such job" answer the caller can act on
        - sets job.scheduled_at only when scheduled_at is truthy
        - sets job.monopolize only when monopolize is truthy
        - sets job.spawned_by_id_hash only when spawned_by_id_hash is truthy
        - returns the same job object it was handed
    """
    if job is None:        return None
    if scheduled_at:       job.scheduled_at       = scheduled_at
    if monopolize:         job.monopolize         = monopolize
    if spawned_by_id_hash: job.spawned_by_id_hash = spawned_by_id_hash
    return job


# --------------------------------------------- the common tail, and who skips it

def _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Apply the tail every freshly-built job takes: record its origin, then stamp directives.

    Requires:
        - job is a constructed AgenticJobBase subclass instance

    Ensures:
        - sets job.routing_command and job.original_args, which job_history reads to
          reconstruct the original job faithfully (BFE's resubmit path depends on it)
        - sets job.interactive from args_dict's `interactive`, True when it is absent
        - returns the job with queue directives stamped
        - not every builder calls this; the exempt ones are named in FINISH_EXEMPT, each with its reason
    """
    job.routing_command = command
    job.original_args   = dict( args_dict )
    job.interactive     = _parse_boolean( args_dict.get( "interactive" ), default=True )
    return _stamp_queue_directives( job, scheduled_at, monopolize, spawned_by_id_hash )


# EVERY BUILDER EITHER CALLS _finish OR IS NAMED HERE WITH ITS REASON.
#
# WHY AN EXPLICIT LIST RATHER THAN "the ones that do not, do not". Ten of the eleven
# branches fell through to a common tail and one returned early -- a distinction invisible
# in the branch table, and one a reader moving eleven bodies could flatten without
# noticing. Flattening it would OVERWRITE a resumed job's original routing_command and
# args with the resume args, silently, and job_history would then describe the wrong job.
# A list a drift test can read is the difference between a decision and an omission.
FINISH_EXEMPT = {
    "_build_test_fix_expediter_resume":
        "resume_job() returns a job already carrying its ORIGINAL routing_command and "
        "args from job_history. Passing it through _finish would overwrite both with the "
        "resume args. It stamps the queue directives itself, so a caller who says "
        "'resume this one at ten in the morning' still gets what they asked for.",
}


def _build_deep_research( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to deep research`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    job = DeepResearchJob(
        query              = args_dict.get( "query", "" ),
        user_id            = user_id,
        user_email         = user_email,
        session_id         = session_id,
        budget             = _parse_optional_float( args_dict.get( "budget" ) ),
        no_confirm         = True,
        dry_run            = _parse_boolean( args_dict.get( "dry_run" ) ),
        force_failure_mode = args_dict.get( "force_failure_mode" ),
        audience           = args_dict.get( "audience" ),
        audience_context   = args_dict.get( "audience_context" ),
        # THE SEAM THE FEATURE DIED IN. The v2 door validates `source_document`,
        # resolves each path to a real absolute path and writes the list back into
        # args — and then this factory rebuilt the job WITHOUT it, so the validated
        # documents never reached DeepResearchJob and every research run silently
        # read nothing. Found by Krishna in review, not by my tests: the door test
        # uses a fake factory and the job test constructs DeepResearchJob directly,
        # so NOTHING crossed this line. That is why test_the_factory_CARRIES_
        # source_document_through_to_the_job exists — it drives this real function.
        source_document    = args_dict.get( "source_document" ),
        # Rick's tick-box topic confirm (row b6cfbf8d) — ON for a run over a local
        # document, OFF otherwise. no_confirm above stays True: this switch asks only
        # about topics, never the clarification question or the plan yes/no.
        confirm_topics     = bool( args_dict.get( "source_document" ) ),
        debug              = debug,
        verbose            = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _podcast_languages( args_dict ):
    """
    Read the requested podcast languages from a submit request.

    Both key names are accepted, because the browser clients send target_languages and the
    other doors send languages. The key languages wins when both are present.

    Requires:
        - args_dict is the request's argument dict

    Ensures:
        - returns None when no language was asked for, which means English only
        - returns the list unchanged when the value is a list
        - parses a comma string with the shared CLI parser
        - reads a string that spells a Python list, which is how the voice router writes it
    """
    from cosa.agents.podcast_generator.__main__ import parse_languages_arg
    value = args_dict.get( "languages" ) or args_dict.get( "target_languages" )
    if not value: return None
    if isinstance( value, list ): return value
    if value.strip().startswith( "[" ): return list( ast.literal_eval( value.strip() ) )
    return parse_languages_arg( value )

def _build_podcast_generator( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to podcast generator`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    languages = _podcast_languages( args_dict )

    job = PodcastGeneratorJob(
        research_path      = args_dict.get( "research", "" ),
        user_id            = user_id,
        user_email         = user_email,
        session_id         = session_id,
        target_languages   = languages,
        dry_run            = _parse_boolean( args_dict.get( "dry_run" ) ),
        force_failure_mode = args_dict.get( "force_failure_mode" ),
        audience           = args_dict.get( "audience" ),
        audience_context   = args_dict.get( "audience_context" ),
        script_type        = args_dict.get( "script_type" ),
        review             = args_dict.get( "review" ),
        length             = args_dict.get( "length" ),
        debug              = debug,
        verbose            = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_research_to_podcast( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to research to podcast`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    languages = _podcast_languages( args_dict )

    job = DeepResearchToPodcastJob(
        query            = args_dict.get( "query", "" ),
        user_id          = user_id,
        user_email       = user_email,
        session_id       = session_id,
        budget           = _parse_optional_float( args_dict.get( "budget" ) ),
        target_languages = languages,
        dry_run          = _parse_boolean( args_dict.get( "dry_run" ) ),
        audience         = args_dict.get( "audience" ),
        audience_context = args_dict.get( "audience_context" ),
        # THE SAME SEAM, TWO COMMANDS LATER (row 5726e3c5). Measured 2026-09-08:
        # `_refuse_bad_source_documents` (in v2/flow.py) never branches on `command`, so
        # the door was ALREADY validating and resolving `source_document` for this command
        # -- and this builder was already dropping it. A caller got a 200, the job ran, and
        # the research read nothing. Krishna's no-op shape, live on two more doors.
        source_document  = args_dict.get( "source_document" ),
        script_type      = args_dict.get( "script_type" ),
        review           = args_dict.get( "review" ),
        length           = args_dict.get( "length" ),
        debug            = debug,
        verbose          = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_claude_code( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to claude code`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    job = ClaudeCodeJob(
        prompt          = args_dict.get( "prompt", "" ),
        project         = args_dict.get( "project", "lupin" ),
        user_id         = user_id,
        user_email      = user_email,
        session_id      = session_id,
        task_type       = args_dict.get( "task_type", "BOUNDED" ),
        max_turns       = _parse_optional_int( args_dict.get( "max_turns" ) ),
        timeout_seconds = _parse_optional_int( args_dict.get( "timeout_seconds" ) ),
        dry_run         = _parse_boolean( args_dict.get( "dry_run" ) ),
        debug           = debug,
        verbose         = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_presentation_generator( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to presentation generator`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    job = PresentationGeneratorJob(
        source_path             = args_dict.get( "source", "" ),
        user_id                 = user_id,
        user_email              = user_email,
        session_id              = session_id,
        target_duration_minutes = _parse_optional_int( args_dict.get( "target_duration_minutes" ) ),
        target_slide_count      = _parse_optional_int( args_dict.get( "target_slide_count" ) ),
        audience                = args_dict.get( "audience" ),
        audience_context        = args_dict.get( "audience_context" ),
        theme                   = args_dict.get( "theme" ),
        content_model           = args_dict.get( "content_model" ),
        render_only             = _parse_boolean( args_dict.get( "render_only" ) ),
        dry_run                 = _parse_boolean( args_dict.get( "dry_run" ) ),
        force_failure_mode      = args_dict.get( "force_failure_mode" ),
        debug                   = debug,
        verbose                 = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_research_to_presentation( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to research to presentation`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    job = DeepResearchToPresentationJob(
        query                   = args_dict.get( "query", "" ),
        user_id                 = user_id,
        user_email              = user_email,
        session_id              = session_id,
        budget                  = _parse_optional_float( args_dict.get( "budget" ) ),
        target_duration_minutes = _parse_optional_int( args_dict.get( "target_duration_minutes" ) ),
        target_slide_count      = _parse_optional_int( args_dict.get( "target_slide_count" ) ),
        theme                   = args_dict.get( "theme" ),
        lead_model              = args_dict.get( "lead_model" ),
        dry_run                 = _parse_boolean( args_dict.get( "dry_run" ) ),
        audience                = args_dict.get( "audience" ),
        audience_context        = args_dict.get( "audience_context" ),
        # THE SAME SEAM, TWO COMMANDS LATER (row 5726e3c5). Measured 2026-09-08:
        # `_refuse_bad_source_documents` (in v2/flow.py) never branches on `command`, so
        # the door was ALREADY validating and resolving `source_document` for this command
        # -- and this builder was already dropping it. A caller got a 200, the job ran, and
        # the research read nothing. Krishna's no-op shape, live on two more doors.
        source_document         = args_dict.get( "source_document" ),
        debug                   = debug,
        verbose                 = verbose,
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_swe_team( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to swe team`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    job = SweTeamJob(
        task           = args_dict.get( "task", args_dict.get( "prompt", "" ) ),
        user_id        = user_id,
        user_email     = user_email,
        session_id     = session_id,
        dry_run        = _parse_boolean( args_dict.get( "dry_run" ) ),
        dry_run_phases = _parse_optional_int( args_dict.get( "dry_run_phases" ) ) or 10,
        dry_run_delay  = _parse_optional_float( args_dict.get( "dry_run_delay" ) ) or 1.5,
        lead_model     = args_dict.get( "lead_model" ),
        worker_model   = args_dict.get( "worker_model" ),
        budget         = _parse_optional_float( args_dict.get( "budget" ) ),
        timeout        = _parse_optional_int( args_dict.get( "timeout" ) ),
        debug          = debug,
        verbose        = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _refusing_bad_input( builder ):
    """
    Wrap a builder so bad caller input becomes a SubmitRefused.

    Requires:
        - builder is a job builder with the JOB_BUILDERS signature

    Ensures:
        - returns a builder that behaves identically except that a ValueError or TypeError
          surfaces as SubmitRefused( "submit_refused", <the message> ); a SubmitRefused the
          builder raised itself, and any other exception, pass through unchanged
        - the returned builder carries `refuses_bad_input = True`, which the registry guard
          reads to find any JOB_BUILDERS entry that was left unwrapped
        - the wrap exists because the flow degrades any other builder exception to the
          receptionist, and the queued executor then puts a real receptionist job on the todo
          queue: the caller gets status "waiting", a job id and a queue position for a submit
          that was refused. The retired doors answered 400 for the same inputs (an unregistered
          suite name, malformed or contradictory pytest_args, an inverted mock-job range), so a
          caller that reads `status` must see "failed". SubmitRefused is that: a terminal
          `failed` carrying the cause in `error`, with nothing queued
        - only ValueError (pydantic's ValidationError and PytestArgsRejected are both
          ValueErrors) and TypeError (a wrong-typed argument reaching a constructor) count as
          caller input; AttributeError, KeyError and everything else are code bugs and pass
          through, so a broken builder is not disguised as a bad request
    """
    @functools.wraps( builder )
    def wrapper( *args, **kwargs ):
        try:
            return builder( *args, **kwargs )
        except ( ValueError, TypeError ) as e:
            raise SubmitRefused( "submit_refused", str( e ) ) from e
    wrapper.refuses_bad_input = True
    return wrapper


def _build_test_suite( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to test suite`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    # Parse test_types: comma-separated string → list
    test_types_raw = args_dict.get( "test_types", "integration,e2e" )
    if isinstance( test_types_raw, str ):
        test_types = split_csv( test_types_raw )
    else:
        test_types = test_types_raw

    # Parse pytest_args: JSON list or quote-aware string → list.
    # shlex.split, NOT str.split: a quoted expression like -k "a or b" must
    # survive as ONE -k value. The naive word-split shattered it — pytest
    # read the bare `or` as a file arg and exited 4, a silent zero-test run
    # that LOOKED submitted (2026-06-11, found independently by two sessions).
    pytest_args_raw = args_dict.get( "pytest_args", "" )
    if isinstance( pytest_args_raw, list ):
        pytest_args = pytest_args_raw
    elif pytest_args_raw and pytest_args_raw.lower() not in _SEMANTIC_NONE:
        try:
            pytest_args = shlex.split( pytest_args_raw )
        except ValueError as e:
            # Unbalanced quotes must fail LOUD at submit time — the silent
            # alternative is exactly the zero-test run this fix removes.
            raise ValueError( f"Malformed pytest_args {pytest_args_raw!r}: {e}" )
    else:
        pytest_args = []

    # Refuse an unregistered suite name AT SUBMIT (row 4e8f348e), where `/api/test-suite/submit`
    # used to. A submit that cannot possibly run must not take the monopolize slot: "e2e_ui"
    # (the directory, not a suite) did exactly that five times and measured nothing. Only the
    # builder checks -- TestSuiteJob.__init__ also runs on persistence rehydration, where a
    # stale name in an old row must not stop the queue coming back.
    from cosa.agents.test_suite.job import SUITE_SCRIPTS, DEFAULT_REPO, container_refusal, unknown_suite_names, repo_suite_refusal, repo_merge_gates
    if not test_types:
        raise ValueError( f"test_types names no suite. Valid suites: {', '.join( SUITE_SCRIPTS )}" )
    # A repo other than Lupin runs its own merge gates, refused here against that repo's list.
    repo = str( args_dict.get( "repo" ) or DEFAULT_REPO ).strip()
    if repo != DEFAULT_REPO:
        refusal = repo_suite_refusal( repo, test_types, repo_merge_gates( repo ) )
        if refusal: raise ValueError( refusal )
        job = TestSuiteJob(
            test_types = test_types,
            user_id    = user_id,
            user_email = user_email,
            session_id = session_id,
            dry_run    = _parse_boolean( args_dict.get( "dry_run" ) ),
            repo       = repo,
            repo_ref   = str( args_dict.get( "repo_ref" ) or "HEAD" ),
            repo_base  = args_dict.get( "repo_base" ) or None,
            debug      = debug,
            verbose    = verbose
        )
        return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )
    bad = unknown_suite_names( test_types )
    if bad:
        raise ValueError(
            f"unknown test suite(s) {bad}. Valid suites: {', '.join( SUITE_SCRIPTS )}. "
            f"(\"e2e_ui\" is the tests' directory name, not a suite — use e2e_a, e2e_b or e2e.)"
        )
    # The unit tier is not offered by a server that runs in a container (row 2f18ad99): same refusal path,
    # same answer shape, and a dry run is refused too, because it answers what the real run would.
    refusal = container_refusal( test_types )
    if refusal: raise ValueError( refusal )

    job = TestSuiteJob(
        test_types          = test_types,
        user_id             = user_id,
        user_email          = user_email,
        session_id          = session_id,
        pytest_args         = pytest_args,
        dry_run             = _parse_boolean( args_dict.get( "dry_run" ) ),
        auto_fix_on_failure = _parse_optional_boolean( args_dict.get( "auto_fix_on_failure" ) ),
        env_vars            = args_dict.get( "env_vars" ) or None,
        debug               = debug,
        verbose             = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_mock_job( command, args_dict, user_id, user_email, session_id, debug, verbose,
                     scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to mock job`.

    The retired `/api/mock-job/submit` door's two modes, kept as one command. The logic lives in
    cosa.agents.test_harness.mock_submit; this builder only chooses between the modes.

    Ensures:
        - plain mode builds a MockAgenticJob from the door's argument names, and `_finish`
          records this command on it, because it is the job the caller asked for
        - with `voice_command` it is the expeditor test: it runs the RuntimeArgumentExpeditor on
          the voice command and builds a dry-run job of the command it matched
        - the expeditor-test job gets only the queue directives stamped. It is a job of another
          command whose own builder already stamped routing_command and original_args, and
          `_finish` would rewrite both to the mock command, so job_history would then describe
          a job that never ran

    Raises:
        - ValueError (pydantic ValidationError included) for bad args, an inverted range,
          an unmatched voice command, or a matched command the factory cannot build
        - SubmitRefused when the expeditor interview is cancelled or times out
    """
    from cosa.agents.test_harness.mock_submit import (
        MockJobArgs, validate_ranges, build_plain_mock_job, build_expeditor_test_job )
    from cosa.rest.v2.request_context import get_bearer_token

    args = MockJobArgs( **args_dict )
    validate_ranges( args )

    if args.voice_command:
        job = build_expeditor_test_job( args, user_id, user_email, get_bearer_token() )
        return _stamp_queue_directives( job, scheduled_at, monopolize, spawned_by_id_hash )

    job = build_plain_mock_job( args, user_id, user_email, session_id, debug=debug, verbose=verbose )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )


def _require_recipient( notification_id, user_id ):
    """
    Refuse a hand extraction unless the submitter is the notification's recipient.

    Requires:
        - notification_id is text naming a notification, user_id is the submitter's id

    Ensures:
        - returns None when the notification exists and its recipient id equals user_id as text

    Raises:
        - ValueError if notification_id is not a UUID, no such notification exists, or the recipient is someone else
    """
    import uuid
    from cosa.rest.db.database import get_db
    from cosa.rest.postgres_models import Notification
    with get_db() as session:
        row = session.get( Notification, uuid.UUID( str( notification_id ) ) )
        if row is None:
            raise ValueError( f"notification {notification_id} does not exist" )
        if str( row.recipient_id ) != str( user_id ):
            raise ValueError( "principle extractor may only extract the submitter's own answers" )


def _build_principle_extractor( command, args_dict, user_id, user_email, session_id, debug, verbose,
                                scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to principle extractor`.

    The server enqueues the extractor itself after an answer. This command exists for two other uses.
    The :8000 test run submits the model-door probe through /api/v2/submit with it.
    A person can also extract one answered notification by hand with it.

    Requires:
        - args_dict carries probe true, or a notification_id

    Ensures:
        - probe true builds a probe job that reads no notification
        - otherwise builds an extraction job for notification_id, only when the submitter is
          that notification's recipient, so nobody can have another owner's answer extracted
        - `_finish` records this command on the job

    Raises:
        - ValueError if probe is not true and no notification_id was given, the id is not a UUID,
          no such notification exists, or the submitter is not its recipient
    """
    from cosa.agents.principle_learner.extractor_job import PrincipleExtractorJob

    probe           = _parse_boolean( args_dict.get( "probe" ) )
    notification_id = args_dict.get( "notification_id" )
    if not probe and not notification_id: raise ValueError( "principle extractor needs a notification_id, or probe true" )
    if not probe: _require_recipient( notification_id, user_id )
    job = PrincipleExtractorJob(
        notification_id = notification_id or "probe",
        user_id         = user_id,
        user_email      = user_email,
        probe           = probe,
        debug           = debug,
        verbose         = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )


def _require_admin_person( user_email, reason="demo narration buys speech" ):
    """
    Refuse a submitter who is not a signed-in admin person.

    Requires:
        - user_email is the submitter's account address
        - reason says why the job is an admin's alone; it opens the refusal

    Ensures:
        - returns None when the account holds the admin role and not the service account role

    Raises:
        - ValueError when no such account exists, or it is not an admin person
    """
    from cosa.rest import user_service
    user  = user_service.get_user_by_email( user_email )
    roles = ( user or { } ).get( "roles" ) or [ ]
    if "admin" not in roles or "service_account" in roles:
        raise ValueError( f"{reason}, so only a signed-in admin's click may start it" )


def _build_demo_narration( command, args_dict, user_id, user_email, session_id, debug, verbose,
                           scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to demo narration`.

    Requires:
        - args_dict carries folder, relative to io/demo-videos, and may carry row_id
        - a row_id is a full row id whose first eight characters name the folder
        - args_dict may carry explainer, the demo id of a process explainer run whose folder this is; the job then voices
          the run's scene file, checks the run again under the claim, and needs no video.webm
        - args_dict may carry saved_only with explainer; the job then buys no speech

    Ensures:
        - the job is built only for an admin person
        - `_finish` records this command on the job

    Raises:
        - ValueError when the submitter is not an admin person, folder is not a demo video folder, or
          row_id does not belong to it
    """
    from cosa.agents.demo_narration.job import DemoNarrationJob
    from cosa.agents.demo_narration.video_folder import ROW_ID_RE, resolve_folder

    _require_admin_person( user_email )
    folder = args_dict.get( "folder" )
    directory = resolve_folder( folder )
    row_id    = args_dict.get( "row_id" ) or None
    if row_id is not None and ( not ROW_ID_RE.fullmatch( str( row_id ) ) or directory.name != row_id[ :8 ] ):
        raise ValueError( f"row {row_id!r} does not belong to the demo video folder {folder!r}" )
    explainer = args_dict.get( "explainer" ) or None
    options   = { }
    if explainer is not None:
        from cosa.agents.process_explainer import narrate
        from cosa.agents.process_explainer.run_folder import SCENES_NAME
        if directory.name != explainer or not ( directory / SCENES_NAME ).is_file():
            raise ValueError( f"{folder!r} is not the folder of the process explainer run {explainer!r}" )
        options = { "needs": ( SCENES_NAME, ), "spoken_fn": narrate.spoken_text, "note_fn": narrate.copy_back_note,
                    "ended_fn": functools.partial( narrate.note_job_ended, directory ) }
    job = DemoNarrationJob(
        folder     = folder,
        row_id     = row_id,
        user_id    = user_id,
        user_email = user_email,
        session_id = session_id,
        debug      = debug,
        verbose    = verbose,
        **options
    )
    if explainer is not None: job.compose_fn = narrate.make_compose( job, directory, saved_only=bool( args_dict.get( "saved_only" ) ) )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )


def _build_demo_builder( command, args_dict, user_id, user_email, session_id, debug, verbose,
                         scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to demo builder`.

    Requires:
        - args_dict carries brief, and may carry release, a `demo video release` folder name

    Ensures:
        - the job is built only for an admin person whose login is the operator's, because nobody else may answer its cards
        - `_finish` records this command on the job

    Raises:
        - ValueError when the submitter is not that person, or the brief is not a non-blank string
    """
    from cosa.agents.demo_builder.job import DemoBuilderJob
    from cosa.rest.task_promotion_gate import answer_posted_by_the_operator

    _require_admin_person( user_email )
    if not answer_posted_by_the_operator( { "method": "jwt", "account_email": user_email } ):
        raise ValueError( "only the operator may answer the demo builder's cards, so only the operator's login may start it" )
    brief = args_dict.get( "brief" )
    if not isinstance( brief, str ) or not brief.strip():
        raise ValueError( "the demo builder needs a brief: a sentence or two naming the feature to show" )
    job = DemoBuilderJob(
        brief      = brief,
        release    = args_dict.get( "release" ) or None,
        user_id    = user_id,
        user_email = user_email,
        session_id = session_id,
        debug      = debug,
        verbose    = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )


def _explainer_scene_file( args_dict ):
    """
    Find the scene file a preview run is to copy, and the `<repo>/<path>` it stands for.

    Requires:
        - args_dict may carry scene_file, either `<repo>/<path>` in a served repo or the request card's copy as an
          absolute path; a copy also carries source, the `<repo>/<path>` it was copied from

    Ensures:
        - returns ( path, source ): the real path to read, and the original's `<repo>/<path>`
        - a `<repo>/<path>` passes the same checks as a source document of the submit door

    Raises:
        - ValueError when scene_file is missing, a copy is not in the card's folder of copies or lacks its source,
          the source of a copy fails the submit door's checks, or the name does not end in .scenes.json
    """
    from cosa.rest.approved_jobs import copy_directory
    from cosa.rest.routers.docs_files import _get_scope_registry
    from cosa.rest.v2.source_document import resolve_within_root, split_scope, validate_source_documents

    scene_file, source = args_dict.get( "scene_file" ), args_dict.get( "source" )
    if not isinstance( scene_file, str ) or not scene_file.strip():
        raise ValueError( "a process explainer preview needs scene_file, the `<repo>/<path>` of a file ending in .scenes.json" )
    if os.path.isabs( scene_file ):
        path, error = resolve_within_root( copy_directory(), os.path.relpath( scene_file, copy_directory() ) )
        if error is not None or not os.path.isfile( path ):
            raise ValueError( f"scene_file {scene_file!r} is not a copy that the request card made" )
        if not isinstance( source, str ) or split_scope( source )[ 2 ] is not None or os.path.basename( source ) != os.path.basename( path ):
            raise ValueError( "a copy of a scene file needs source, the `<repo>/<path>` it was copied from" )
        error = validate_source_documents( source, _get_scope_registry() )[ 1 ]
        if error is not None: raise ValueError( f"the original it names is refused: {error}" )
    else:
        paths, error = validate_source_documents( scene_file, _get_scope_registry() )
        if error is not None: raise ValueError( error )
        path, source = paths[ 0 ], scene_file
    if not source.endswith( ".scenes.json" ): raise ValueError( f"{source} is not a scene file: its name must end in .scenes.json" )
    return path, source


def _explainer_dry_run( value ):
    """
    Read the dry_run argument of a preview run as a plain yes or no.

    Requires:
        - value is what the request carried for dry_run, or None when it carried none

    Ensures:
        - returns True for a recognised yes and False for a recognised no, None or an empty string

    Raises:
        - ValueError for any other value, so a word such as maybe never runs the real judge by default
    """
    if value is None or isinstance( value, bool ): return bool( value )
    said = value.strip().lower() if isinstance( value, str ) else None
    if said in ( "yes", "true", "1", "enable", "enabled" ): return True
    if said in ( "", "no", "false", "0", "disable", "disabled" ): return False
    raise ValueError( f"dry_run must be yes or no, not {value!r}" )


def _build_process_explainer( command, args_dict, user_id, user_email, session_id, debug, verbose,
                              scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to process explainer`.

    Requires:
        - args_dict carries scene_file, as _explainer_scene_file takes it, and may carry source, answers and dry_run
        - answers is the id of an earlier run whose notes this run answers
        - or args_dict carries redraw, the id of a run whose words the viewer's Redraw saved, and may carry claim, the
          owner id of the folder's claim; the explainers router's Redraw door is the only caller that sends redraw

    Ensures:
        - the job is built only for an admin person, because the viewer it leads to buys speech
        - a redraw job takes its scene copy, source, answers and dry run from the run; without a claim its claim is its
          own id at build time, and that is put in the args it keeps, so a job restored after a restart has the same
        - `_finish` records this command on the job

    Raises:
        - ValueError when the submitter is not an admin person, the scene file is refused, or answers or redraw names
          no run
    """
    from cosa.agents.process_explainer import run_folder
    from cosa.agents.process_explainer.job import ProcessExplainerJob

    _require_admin_person( user_email, reason="a process explainer preview leads to bought speech" )
    if args_dict.get( "redraw" ) is not None:
        directory, run, _ = run_folder.find_run_folder( args_dict[ "redraw" ], run_folder.served_repos() )
        job = ProcessExplainerJob(
            scene_path = str( directory / run_folder.SCENES_NAME ),
            source     = run[ "source" ],
            answers    = run.get( "answers" ),
            dry_run    = run.get( "dry_run" ) is not False,
            redraw     = args_dict[ "redraw" ],
            claim      = args_dict.get( "claim" ),
            user_id    = user_id,
            user_email = user_email,
            session_id = session_id,
            debug      = debug,
            verbose    = verbose
        )
        job.claim = job.owner
        return _finish( job, command, { **args_dict, "claim": job.claim }, scheduled_at, monopolize, spawned_by_id_hash )
    path, source = _explainer_scene_file( args_dict )
    answers = args_dict.get( "answers" ) or None
    if answers is not None: run_folder.find_run_folder( answers, run_folder.served_repos() )
    job = ProcessExplainerJob(
        scene_path = path,
        source     = source,
        answers    = answers,
        dry_run    = _explainer_dry_run( args_dict.get( "dry_run" ) ),
        user_id    = user_id,
        user_email = user_email,
        session_id = session_id,
        debug      = debug,
        verbose    = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )


def _build_host_run_follower( command, args_dict, user_id, user_email, session_id, debug, verbose,
                              scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to host run follower`.

    Requires:
        - args_dict carries order, a JSON run order file inside the project, or order_values, the order itself
        - order_values is what this builder keeps on the job, so a job restored after a restart needs no file

    Ensures:
        - the job is built only for an admin person, except while a restart restores a job that was running,
          which passed that check when it was first built
        - `_finish` records this command and the order's values on the job

    Raises:
        - ValueError when the submitter is not an admin person, or the order is missing or refused
    """
    from cosa.agents.host_run_follower.host_port import check_order, read_order_file
    from cosa.agents.host_run_follower.job import HostRunFollowerJob
    from cosa.rest.job_persistence import is_building_reattached_job
    from cosa.rest.v2.source_document import resolve_within_root
    import cosa.utils.util as cu

    if not is_building_reattached_job(): _require_admin_person( user_email, reason="a run on the VM host spends hours of the Max plan" )
    values = args_dict.get( "order_values" )
    if values is None:
        if not args_dict.get( "order" ): raise ValueError( "a host run needs order, the path of its run order file" )
        path, error = resolve_within_root( cu.get_project_root(), args_dict[ "order" ] )
        if error is not None: raise ValueError( error )
        order = read_order_file( path )
    else:
        order = check_order( values )
    job = HostRunFollowerJob(
        order      = order,
        user_id    = user_id,
        user_email = user_email,
        session_id = session_id,
        debug      = debug,
        verbose    = verbose
    )
    return _finish( job, command, { **args_dict, "order_values": order }, scheduled_at, monopolize, spawned_by_id_hash )


def _build_video_explainer( command, args_dict, user_id, user_email, session_id, debug, verbose,
                            scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to video process explainer`.

    Requires:
        - args_dict carries topic

    Ensures:
        - the job is built only for an admin person, because its session writes files in the repos
        - `_finish` records this command on the job

    Raises:
        - ValueError when the submitter is not an admin person or the topic is blank
    """
    from cosa.agents.video_explainer.job import VideoExplainerJob

    _require_admin_person( user_email, reason="a video explainer runs a Claude session that writes files" )
    topic = str( args_dict.get( "topic" ) or "" ).strip()
    if not topic: raise ValueError( "a video explainer needs a topic" )
    job = VideoExplainerJob( topic=topic, user_id=user_id, user_email=user_email, session_id=session_id,
                             debug=debug, verbose=verbose )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )


def _build_bug_fix_expediter( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to bug fix expediter`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    job = BugFixExpediterJob(
        dead_job_id           = args_dict.get( "dead_job_id", "" ),
        user_id               = user_id,
        user_email            = user_email,
        session_id            = session_id,
        extra_context         = args_dict.get( "extra_context", "" ),
        dry_run               = _parse_boolean( args_dict.get( "dry_run" ) ),
        lead_model_override   = args_dict.get( "lead_model_override" )   or None,
        worker_model_override = args_dict.get( "worker_model_override" ) or None,
        thinking_effort       = args_dict.get( "thinking_effort" )       or None,
        debug                 = debug,
        verbose               = verbose
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_test_fix_expediter( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to test fix expediter`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    # Parse optional original_test_types / original_pytest_args (comma-separated)
    test_types_arg = args_dict.get( "original_test_types", [] )
    if isinstance( test_types_arg, str ):
        test_types_arg = split_csv( test_types_arg )
    pytest_args_arg = args_dict.get( "original_pytest_args", [] )
    if isinstance( pytest_args_arg, str ):
        pytest_args_arg = [ s.strip() for s in pytest_args_arg.split( " " ) if s.strip() ]

    job = TestFixExpediterJob(
        remediation_snapshot_path = args_dict.get( "remediation_snapshot_path", "" ),
        source_test_suite_job_id  = args_dict.get( "source_test_suite_job_id", "" ),
        user_id                   = user_id,
        user_email                = user_email,
        session_id                = session_id,
        original_test_types       = test_types_arg,
        original_pytest_args      = pytest_args_arg,
        dry_run                   = _parse_boolean( args_dict.get( "dry_run" ) ),
        lead_model_override       = args_dict.get( "lead_model_override" )   or None,
        worker_model_override     = args_dict.get( "worker_model_override" ) or None,
        thinking_effort           = args_dict.get( "thinking_effort" )       or None,
        debug                     = debug,
        verbose                   = verbose,
    )
    return _finish( job, command, args_dict, scheduled_at, monopolize, spawned_by_id_hash )

def _build_test_fix_expediter_resume( command, args_dict, user_id, user_email, session_id, debug, verbose,
                        scheduled_at, monopolize, spawned_by_id_hash ):
    """
    Build the job for `agent router go to test fix expediter resume`.

    Body moved verbatim from the branch it replaces: a pure refactor with no behaviour change.

    Exempt from _finish; the reason is in FINISH_EXEMPT below.
    """
    # DEFERRED, exactly as in the branch this body came from. These imports sat inside
    # the factory function, not at module scope -- keeping them deferred preserves the
    # original import TIMING as well as the original body (phase 5 pass A, row d2e23ecb).
    from cosa.agents.bug_fix_expediter.job              import BugFixExpediterJob
    from cosa.agents.claude_code.job                     import ClaudeCodeJob
    from cosa.agents.deep_research.job                   import DeepResearchJob
    from cosa.agents.deep_research_to_podcast.job        import DeepResearchToPodcastJob
    from cosa.agents.deep_research_to_presentation.job   import DeepResearchToPresentationJob
    from cosa.agents.podcast_generator.job               import PodcastGeneratorJob
    from cosa.agents.presentation_generator.job          import PresentationGeneratorJob
    from cosa.agents.swe_team.job                        import SweTeamJob
    from cosa.agents.test_fix_expediter.job              import TestFixExpediterJob
    from cosa.agents.test_suite.job                      import TestSuiteJob
    # Voice resume — mirrors POST /api/test-fix-expediter/resume-from
    # (routers/queues.py). resume_from is already fuzzy-matched by the expeditor's
    # tfe_checkpoint_match handler; resolve it to a single stalled job, then
    # rebuild via resume_job(). No single match (not-found / still-ambiguous) →
    # return None so the flow routes to the receptionist to speak the failure
    # (the voice path has no HTTP channel for a 404/ambiguous response).
    from cosa.agents.test_fix_expediter.resume_resolver import resolve_resume_target
    target = resolve_resume_target( args_dict.get( "resume_from", "" ), user_email )
    if target.job_id is None:
        return None
    overrides = {
        "lead_model_override"   : args_dict.get( "lead_model_override" ),
        "worker_model_override" : args_dict.get( "worker_model_override" ),
        "thinking_effort"       : args_dict.get( "thinking_effort" ),
    }
    overrides = { k: v for k, v in overrides.items() if v is not None }
    # resume_job() returns a fully-formed job carrying its ORIGINAL routing_command
    # and args from job_history; return it directly rather than falling through to
    # the common tail, which would overwrite those with the resume args.
    # The resume path skips the common tail below, so it stamps here — a caller
    # who says "resume this one at ten in the morning" means it just as much as a
    # caller starting fresh work.
    return _stamp_queue_directives(
        resume_job( target.job_id, args_overrides=overrides or None ),
        scheduled_at, monopolize, spawned_by_id_hash
    )


# ── The command → builder table (row d2e23ecb, phase 5 step 2) ────────────────
# The ONE place a command is bound to the function that builds its job. The registry
# reads this to populate `AgentSpec.job_factory`, and `create_agentic_job` dispatches
# by that lookup — so a new agentic command is added by adding a builder and an entry
# here, never by hand-editing a branch chain.
#
# WHY THE TABLE LIVES HERE AND NOT IN THE REGISTRY. The builders are defined in this
# module, and the registry does not import this module today. Putting the table in the
# registry would make the registry import the factory AND the factory import the
# registry — a cycle. This direction has none: registry → factory, one way.
# `create_agentic_job`'s own registry lookup imports INSIDE the function for the same
# reason.
#
# Keys are exactly the eleven `command ==` strings the branch chain used to test,
# copied from it rather than retyped.
_UNWRAPPED_JOB_BUILDERS = {
    "agent router go to deep research"             : _build_deep_research,
    "agent router go to podcast generator"         : _build_podcast_generator,
    "agent router go to research to podcast"       : _build_research_to_podcast,
    "agent router go to claude code"               : _build_claude_code,
    "agent router go to presentation generator"    : _build_presentation_generator,
    "agent router go to research to presentation"  : _build_research_to_presentation,
    "agent router go to swe team"                  : _build_swe_team,
    "agent router go to test suite"                : _build_test_suite,
    "agent router go to mock job"                  : _build_mock_job,
    "agent router go to principle extractor"       : _build_principle_extractor,
    "agent router go to demo narration"            : _build_demo_narration,
    "agent router go to demo builder"              : _build_demo_builder,
    "agent router go to process explainer"         : _build_process_explainer,
    "agent router go to host run follower"         : _build_host_run_follower,
    "agent router go to video process explainer"   : _build_video_explainer,
    "agent router go to bug fix expediter"         : _build_bug_fix_expediter,
    "agent router go to test fix expediter"        : _build_test_fix_expediter,
    "agent router go to test fix expediter resume" : _build_test_fix_expediter_resume,
}

# Every builder is wrapped, here, once (row a4014235). A builder added to the dict above is
# covered without anyone remembering to wrap it: two of twelve were wrapped by hand and ten
# were not, so a bad-input error from any of the ten reported "waiting" for a refused submit.
JOB_BUILDERS = { command: _refusing_bad_input( builder ) for command, builder in _UNWRAPPED_JOB_BUILDERS.items() }


def create_agentic_job( command, args_dict, user_id, user_email, session_id, debug=False, verbose=False,
                        scheduled_at=None, monopolize=False, spawned_by_id_hash=None ):
    """
    Build the agentic job for `command`, or None if nothing owns that command.

    Dispatch is a registry lookup. A new agentic command needs a builder, a JOB_BUILDERS entry
    and a registry listing; `test_1b2` fails if only two of the three are done.

    Requires:
        - command is a routing command string; args_dict carries that job's required args
        - user_id, user_email, session_id are non-empty strings

    Ensures:
        - returns the Job the registry's job_factory builds for `command`
        - returns None, and prints, if no registry entry owns `command` or its entry has
          no job_factory — the same observable behaviour the old if/elif chain had
        - the None return is a contract callers rely on: `todo_fifo_queue` treats None as "not an
          agentic command" and routes on. A dict lookup that raised KeyError on a miss would
          change that behaviour, so the miss path is spelled out rather than left to `[]`
        - queue directives (scheduled_at / monopolize / spawned_by_id_hash) are stamped by
          the builder, via _finish for ten of them and directly for the exempt one
    """
    # Deferred: the registry imports THIS module for JOB_BUILDERS, so a module-level
    # import here would be a cycle. Same reason as registry._agentic_spec's own import.
    from cosa.rest.v2.registry import JOB_COMMANDS

    spec = JOB_COMMANDS.get( command )
    if spec is None or spec.job_factory is None:
        print( f"[agentic_job_factory] Unknown command: {command}" )
        return None

    return spec.job_factory( command, args_dict, user_id, user_email, session_id, debug, verbose,
                             scheduled_at, monopolize, spawned_by_id_hash )


def resume_job( job_id_hash, config_mgr=None, args_overrides=None ):
    """
    Reconstruct a stalled job from its checkpoint and original args.

    Reads the checkpoint and original submission args from job_history and reconstructs
    the job via the normal factory path. It then attaches the checkpoint for the
    orchestrator to load on execution.

    Requires:
        - job_id_hash references a stalled job with checkpoint data in DB
        - args_overrides is None or a dict of keys to merge into original_args

    Ensures:
        - Returns a fully constructed job with _resume_checkpoint attached
        - Returns None if job cannot be resumed (not found, not stalled, etc.)
        - Overrides with value None are ignored (preserve original_args entry);
          any non-None override replaces the corresponding key
    """
    from cosa.rest.job_persistence import get_checkpoint_for_job, get_original_args_for_job

    checkpoint = get_checkpoint_for_job( job_id_hash )
    if not checkpoint:
        print( f"[agentic_job_factory] No checkpoint found for {job_id_hash}" )
        return None

    job_info = get_original_args_for_job( job_id_hash )
    if not job_info or not job_info.get( "routing_command" ):
        print( f"[agentic_job_factory] No original args found for {job_id_hash}" )
        return None

    # Merge args_overrides into original_args (None values skipped so the caller
    # can pass a model dump without clobbering existing keys).
    merged_args = dict( job_info[ "original_args" ] )
    if args_overrides:
        for k, v in args_overrides.items():
            if v is not None:
                merged_args[ k ] = v

    # Reconstruct via normal factory path. config_mgr is accepted as a parameter
    # for forward-compat but create_agentic_job does not (yet) take it — drop here.
    job = create_agentic_job(
        command    = job_info[ "routing_command" ],
        args_dict  = merged_args,
        user_id    = job_info[ "user_id" ],
        user_email = job_info[ "user_email" ],
        session_id = job_info[ "session_id" ],
    )

    if job is None:
        print( f"[agentic_job_factory] Factory returned None for {job_id_hash}" )
        return None

    # Attach checkpoint for _execute() to pick up
    job._resume_checkpoint = checkpoint
    job._resume_checkpoint[ "resume_count" ] = checkpoint.get( "resume_count", 0 ) + 1

    return job
