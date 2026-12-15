#!/usr/bin/env python3
"""
Unit tests for the job `interactive` flag, per Rick's ruling of 14 Dec 2026.

A job Rick starts himself keeps interactive True and may ask him mid-run. A job a seat
starts from an approved request card arrives with interactive False and asks nobody.
Each section tests one link of the chain. An approved card start submits interactive False.
The factory sets job.interactive, True when the key is absent. The podcast job turns the
flag into the review mode it hands to the orchestrator config.

The last link, one_shot asking nobody and ask reaching the Script Review gate, is
proved by test_podcast_one_shot.py, which this file does not repeat.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from cosa.agents.podcast_generator import voice_io as pg_voice_io
from cosa.agents.podcast_generator.job import PodcastGeneratorJob
from cosa.agents.podcast_generator.script_types import REVIEW_ASK, REVIEW_ONE_SHOT, effective_review
from cosa.rest.agentic_job_factory import create_agentic_job

PG = "agent router go to podcast generator"


def _job( **args ):
    """Build a podcast job through the real factory, as every submit door does."""
    return create_agentic_job( PG, dict( { "research": "io/tmp/r.md" }, **args ), "u", "u@t.com", "s" )


# --- the base class and the factory ----------------------------------------------------------

def test_a_job_built_outside_the_factory_is_interactive_by_default():
    job = PodcastGeneratorJob( research_path="io/tmp/r.md", user_id="u", user_email="u@t.com", session_id="s" )
    assert job.interactive is True


def test_the_factory_leaves_a_job_interactive_when_the_submit_names_no_flag():
    assert _job().interactive is True


@pytest.mark.parametrize( "value", [ False, "false", "no", "0" ] )
def test_the_factory_turns_interactive_off_when_the_submit_says_false( value ):
    assert _job( interactive=value ).interactive is False


@pytest.mark.parametrize( "value", [ True, "true", "yes" ] )
def test_the_factory_keeps_interactive_on_when_the_submit_says_true( value ):
    assert _job( interactive=value ).interactive is True


def test_the_flag_survives_in_the_original_args_so_a_resubmit_rebuilds_the_same_job():
    assert _job( interactive=False ).original_args[ "interactive" ] is False


# --- the podcast job's review request -------------------------------------------------------

@pytest.mark.parametrize( "review", [ None, REVIEW_ASK, REVIEW_ONE_SHOT ] )
def test_a_non_interactive_podcast_always_asks_for_one_shot( review ):
    job = _job( interactive=False, **( { } if review is None else { "review": review } ) )
    assert job.effective_review_request() == REVIEW_ONE_SHOT


@pytest.mark.parametrize( "review", [ None, REVIEW_ASK, REVIEW_ONE_SHOT ] )
def test_an_interactive_podcast_asks_for_exactly_the_review_it_was_given( review ):
    job = _job( **( { } if review is None else { "review": review } ) )
    assert job.effective_review_request() == review


def _config_the_orchestrator_receives( job, tmp_path ):
    """
    Run the job's real _execute up to the orchestrator and return its config.

    The orchestrator is a stub whose do_all_async returns None, the cancelled path.
    Nothing past config assembly runs, so no model or person is reached.
    """
    doc              = tmp_path / "r.md"
    doc.write_text( "research" )
    job.research_path = str( doc )
    seen             = { }

    class _Orchestrator:
        def __init__( self, **kwargs ):
            seen[ "config" ] = kwargs[ "config" ]

        async def do_all_async( self ):
            return None

    with patch( "cosa.agents.podcast_generator.orchestrator.PodcastOrchestratorAgent", _Orchestrator ), \
         patch.object( pg_voice_io, "reconfigure" ), \
         patch.object( pg_voice_io, "set_job_id" ), \
         patch.object( pg_voice_io, "notify", new=AsyncMock() ), \
         patch.object( PodcastGeneratorJob, "_set_chain_identity" ):
        answer = asyncio.run( job._execute() )
    assert answer == "Podcast generation was cancelled by the user."
    return seen[ "config" ]


def test_a_card_started_podcast_reaches_the_orchestrator_as_one_shot( tmp_path ):
    config = _config_the_orchestrator_receives( _job( interactive=False ), tmp_path )
    assert effective_review( config ) == REVIEW_ONE_SHOT


def test_a_voice_started_podcast_reaches_the_orchestrator_with_its_profiles_ask( tmp_path ):
    # No script_type means research_critical, whose own default is ask: the Script Review card still comes.
    config = _config_the_orchestrator_receives( _job(), tmp_path )
    assert effective_review( config ) == REVIEW_ASK
