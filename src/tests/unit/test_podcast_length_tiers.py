"""
Unit tests for the podcast length tiers.

They cover the band arithmetic, the one revise pass and the hard fail.
They also cover the measured audio line and the length setting on every door.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from cosa.agents.podcast_generator import length as ln
from cosa.agents.podcast_generator import script_types as st
from cosa.agents.podcast_generator.config import PodcastConfig
from cosa.agents.podcast_generator.orchestrator import PodcastGenerationError, PodcastOrchestratorAgent
from cosa.agents.podcast_generator.state import ContentAnalysis, PodcastScript, ScriptSegment
from tests.helpers.podcast_prompt_capture import RecordingClient

ORCH = "cosa.agents.podcast_generator.orchestrator"


# --- band arithmetic ---------------------------------------------------------------------

@pytest.mark.parametrize( "name, band, turns", [
    ( "short",  ( 600, 900 ),   ( 6, 16 ) ),
    ( "medium", ( 1350, 1650 ), ( 14, 30 ) ),
    ( "long",   ( 2250, 4500 ), ( 24, 70 ) ),
] )
def test_each_tier_holds_its_word_band_and_turn_range( name, band, turns ):
    tier = ln.get_tier( name )
    assert ( tier.min_words, tier.max_words, tier.min_turns, tier.max_turns ) == band + turns


def test_none_is_medium_and_an_unknown_length_is_refused():
    assert ln.get_tier( None ).name == "medium"
    assert ln.validate_length( None ) is None
    assert ln.validate_length( "long" ) == "long"
    with pytest.raises( ValueError, match="Unknown length 'huge'; valid lengths: short, medium, long" ):
        ln.validate_length( "huge" )


@pytest.mark.parametrize( "name, source_words, target", [
    ( "short",  100_000, 750 ),
    ( "medium", 0,       1500 ),
    ( "long",   100,     2250 ),     # under the band: the floor
    ( "long",   12_000,  3000 ),     # source / 4
    ( "long",   100_000, 4500 ),     # over the band: the ceiling
] )
def test_the_target_scales_with_the_source_only_for_long( name, source_words, target ):
    assert ln.get_tier( name ).target_words( source_words ) == target


def test_over_means_too_many_words_and_the_ceiling_itself_fits():
    tier = ln.get_tier( "medium" )
    assert not tier.is_over( 1650 )
    assert tier.is_over( 1651 )


def test_pause_tags_annotations_and_bare_punctuation_are_not_words():
    text = 'So ... - <break time="1.5s"/> the cache, 3 ms. —'
    assert ln.count_spoken_words( text ) == 5          # So, the, cache, 3, ms
    marked = PodcastScript( title="T", research_source="s", host_a_name="A", host_b_name="B",
                            segments=[ ScriptSegment( speaker="A", role="curious", text=text + " *[long pause]*" ) ] )
    assert marked.get_total_word_count() == 5


def test_the_card_line_shows_the_band_beside_what_was_made():
    tier = ln.get_tier( "medium" )
    line = ln.length_card_line( tier, 1500, 22, 588.0 )
    assert line == "**Length**: medium (9 to 11 min, 1,350 to 1,650 words); script 1,500 words, 22 turns; measured audio 9.8 min"
    assert "(under the band)" in ln.length_card_line( tier, 1000, 22, 400.0 )


# --- the config --------------------------------------------------------------------------

class _Cfg:
    def __init__( self, values=None ): self.values = values or {}
    def get( self, key, default=None, silent=False, return_type="string" ): return self.values.get( key, default )


def test_a_request_beats_the_profile_key_which_beats_the_generic_one():
    cfg = _Cfg( { "podcast status report length": "medium" } )
    assert st.apply_script_type( PodcastConfig( length="long" ), cfg, script_type="status_report" ).length == "medium"
    assert st.apply_script_type( PodcastConfig( length="long" ), cfg, script_type="status_report", length="short" ).length == "short"
    assert st.apply_script_type( PodcastConfig( length="long" ), cfg ).length == "long"


def test_an_unknown_length_is_refused_from_the_request_and_from_the_ini():
    with pytest.raises( ValueError, match="Unknown length 'huge'" ):
        st.apply_script_type( PodcastConfig(), _Cfg(), length="huge" )
    with pytest.raises( ValueError, match="Unknown length 'tiny'" ):
        st.apply_script_type( PodcastConfig(), _Cfg( { "podcast explainer length": "tiny" } ), script_type="explainer" )
    with pytest.raises( ValueError ):
        st.resolve_podcast_config( _Cfg(), length="huge" )


# --- the revise pass, against a fake model ------------------------------------------------

def _reply( words, turns=10, claimed_minutes=10.0 ):
    """A model reply of exactly `words` words in `turns` turns, claiming 10 minutes."""
    each, extra = divmod( words, turns )
    return json.dumps( { "title": "T", "estimated_duration_minutes": claimed_minutes, "segments": [
        { "speaker": "Maria", "role": "curious", "text": " ".join( [ "word" ] * ( each + ( 1 if i < extra else 0 ) ) ) }
        for i in range( turns ) ] } )


def _agent( script_words, revised_words=None, tier="medium", turns=10, revised_turns=10 ):
    agent  = PodcastOrchestratorAgent( research_doc_path="/io/r.md", user_id="u@t.com", config=PodcastConfig( length=tier ) )
    client = RecordingClient( { "script": _reply( script_words, turns ),
                                "revision": _reply( revised_words or script_words, revised_turns ) } )
    client.counts = { "revision": 0 }
    record = client.call_for_revision

    async def _counted( system_prompt, user_message, **kw ):
        client.counts[ "revision" ] += 1
        return await record( system_prompt, user_message )

    client.call_for_revision = _counted
    agent._api_client = client
    agent._podcast_state[ "research_content" ] = "source " * 400
    agent._save_script_async = AsyncMock( return_value="/io/podcasts/saved.md" )
    return agent, client


def _generate_and_fit( agent ):
    async def _go():
        analysis = ContentAnalysis( main_topic="Cache", key_subtopics=[ "reads" ], interesting_facts=[], discussion_questions=[],
                                    analogies_suggested=[], target_audience="all", complexity_level="intermediate", estimated_coverage_minutes=10.0 )
        script = await agent._generate_script_async( "source words", analysis )
        return await agent._fit_length_async( script )

    with patch( f"{ORCH}.voice_io.notify", new=AsyncMock() ) as notify:
        return asyncio.run( _go() ), [ call.args[ 0 ] for call in notify.await_args_list ]


def test_a_3000_word_medium_script_triggers_one_revise_and_returns_the_cut():
    agent, client = _agent( 3000, revised_words=1500 )
    script, said  = _generate_and_fit( agent )
    assert client.counts[ "revision" ] == 1
    assert script.get_total_word_count() == 1500
    assert "Cut it to about 1,500 words, never more than 1,650, in at most 30 turns" in client.calls[ "revision" ][ "user" ]
    assert "3,000 spoken words in 10 dialogue turns" in client.calls[ "revision" ][ "user" ]
    assert any( "3,000 words" in message for message in said )


def test_the_duration_comes_from_counted_words_not_the_models_claim():
    agent, _    = _agent( 1500 )
    script, _s  = _generate_and_fit( agent )
    assert script.estimated_duration_minutes == 10.0
    agent, _    = _agent( 3000, revised_words=1575 )
    script, _s  = _generate_and_fit( agent )
    assert script.estimated_duration_minutes == pytest.approx( 10.5 )


def test_a_script_inside_the_band_is_not_revised_or_warned_about():
    agent, client = _agent( 1650 )
    script, said  = _generate_and_fit( agent )
    assert client.counts[ "revision" ] == 0 and said == [] and script.get_total_word_count() == 1650


def test_still_over_after_the_one_revise_fails_loudly_with_the_counts_and_the_saved_path():
    agent, client = _agent( 3000, revised_words=2000 )
    with pytest.raises( PodcastGenerationError ) as failure:
        _generate_and_fit( agent )
    text = str( failure.value )
    assert "2,000 words in 10 turns" in text and "1,350 to 1,650 words" in text and "/io/podcasts/saved.md" in text
    assert client.counts[ "revision" ] == 1
    agent._save_script_async.assert_awaited_once()
    assert agent._save_script_async.await_args.args[ 0 ].get_total_word_count() == 2000     # saved whole, not trimmed


def test_too_many_turns_alone_only_logs_a_warning( caplog ):
    agent, client = _agent( 1500, turns=31 )
    script, said  = _generate_and_fit( agent )
    assert client.counts[ "revision" ] == 0 and script.get_segment_count() == 31 and said == []
    assert "31 turns, over the medium cap of 30" in caplog.text


def test_a_cut_that_still_has_too_many_turns_is_kept():
    agent, _  = _agent( 3000, revised_words=1500, turns=40, revised_turns=35 )
    script, _ = _generate_and_fit( agent )
    assert script.get_total_word_count() == 1500 and script.get_segment_count() == 35


def test_a_failed_cut_says_the_cut_failed_not_that_it_revised():
    agent, client = _agent( 3000 )
    client.replies[ "revision" ] = "not a script"
    with pytest.raises( PodcastGenerationError, match="is too long and the cut failed: 3,000 words" ):
        _generate_and_fit( agent )


def test_under_the_floor_is_kept_with_a_warning_and_no_revise():
    agent, client = _agent( 800 )
    script, said  = _generate_and_fit( agent )
    assert client.counts[ "revision" ] == 0 and script.get_total_word_count() == 800
    assert said == [ "The script is 800 words, under the medium length of 1,350. Keeping it." ]


def test_the_script_prompt_states_the_limit_and_a_long_target_follows_the_source():
    agent, client = _agent( 3000, tier="long" )

    async def _go():
        analysis = ContentAnalysis( main_topic="Cache", key_subtopics=[ "reads" ], interesting_facts=[], discussion_questions=[],
                                    analogies_suggested=[], target_audience="all", complexity_level="intermediate", estimated_coverage_minutes=10.0 )
        await agent._generate_script_async( "source " * 14_000, analysis )

    with patch( f"{ORCH}.voice_io.notify", new=AsyncMock() ):
        asyncio.run( _go() )
    user = client.calls[ "script" ][ "user" ]
    assert "Duration: approximately 23 minutes" in user and "Exchanges: 24-70 dialogue turns" in user
    assert "Write about 3,500 spoken words, never more than 4,500" in user


# --- the whole workflow: the check runs before speech --------------------------------------

def _workflow( script_words, revised_words=None, review="one_shot", reviews=() ):
    agent, client = _agent( script_words, revised_words )
    agent.config.review = review
    agent._load_research_async    = AsyncMock( return_value="source " * 400 )
    agent._analyze_content_async  = AsyncMock( return_value=SimpleNamespace( main_topic="Cache", key_subtopics=[ "reads" ], model_dump=lambda: {} ) )
    agent._generate_audio_async   = AsyncMock( side_effect=RuntimeError( "speech reached" ) )
    agent._present_script_review  = AsyncMock( side_effect=[ { "answers": { "Script Review": answer } } for answer in reviews ] )
    return agent, client


def _run_workflow( agent ):
    with patch( f"{ORCH}.voice_io.notify", new=AsyncMock() ):
        return asyncio.run( agent.do_all_async() )


def test_an_over_length_script_never_reaches_speech():
    agent, _ = _workflow( 3000, revised_words=3000 )
    with pytest.raises( PodcastGenerationError, match="still too long" ):
        _run_workflow( agent )
    agent._generate_audio_async.assert_not_awaited()


def test_speech_gets_the_revised_script_not_the_long_one():
    agent, _ = _workflow( 3000, revised_words=1500 )
    with pytest.raises( RuntimeError, match="speech reached" ):
        _run_workflow( agent )
    assert agent._generate_audio_async.await_args.args[ 0 ].get_total_word_count() == 1500


def test_a_persons_revision_at_review_is_held_to_the_same_band():
    agent, client = _workflow( 1500, revised_words=3000, review="ask", reviews=[ "add everything" ] )
    with pytest.raises( PodcastGenerationError, match="still too long" ):
        _run_workflow( agent )
    assert client.counts[ "revision" ] == 2          # the person's change, then the one cut
    agent._generate_audio_async.assert_not_awaited()


# --- the measured audio -------------------------------------------------------------------

def _fixed( words ):
    return PodcastScript( title="T", research_source="s", host_a_name="A", host_b_name="B",
                          segments=[ ScriptSegment( speaker="A", role="curious", text="word " * words ) ] )


def test_the_stitched_length_is_kept_per_language_and_the_first_one_makes_the_card_line():
    agent = PodcastOrchestratorAgent( research_doc_path="/io/r.md", user_id="u@t.com", config=PodcastConfig() )
    agent._audio_stitcher = SimpleNamespace( stitch_segments=lambda results, path: SimpleNamespace(
        success=True, output_path=path, total_duration_seconds=len( results ) * 60.0, file_size_bytes=1 ) )
    asyncio.run( agent._stitch_audio_async( [ 1 ] * 10, _fixed( 1500 ) ) )
    asyncio.run( agent._stitch_audio_async( [ 1 ] * 12, _fixed( 1800 ), language="es-MX" ) )
    assert agent._podcast_state[ "audio_seconds_by_language" ] == { "en": 600.0, "es-MX": 720.0 }
    assert agent._podcast_state[ "length_report" ].endswith( "script 1,500 words, 1 turns; measured audio 10.0 min" )


def test_the_audio_only_card_shows_the_measured_length( tmp_path ):
    agent = PodcastOrchestratorAgent( research_doc_path="edit-mode", user_id="u@t.com", config=PodcastConfig() )
    agent._podcast_state[ "draft_script" ] = _fixed( 1500 )
    agent._audio_stitcher = SimpleNamespace( stitch_segments=lambda results, path: SimpleNamespace(
        success=True, output_path=str( tmp_path / "a.mp3" ), total_duration_seconds=588.0, file_size_bytes=1 ) )
    spoken = SimpleNamespace( success=True, pcm_audio=b"x", character_count=1, error_message=None )
    agent._generate_audio_async = AsyncMock( return_value=( [ spoken ], [] ) )

    with patch( f"{ORCH}.voice_io.notify", new=AsyncMock() ) as notify:
        asyncio.run( agent.do_audio_only_async() )
    assert "measured audio 9.8 min" in notify.await_args_list[ -1 ].kwargs[ "abstract" ]


def test_the_research_to_podcast_card_shows_the_length_line():
    from cosa.agents.deep_research_to_podcast.job import DeepResearchToPodcastJob
    job    = DeepResearchToPodcastJob( query="q", user_id="u1", user_email="u@t.com", session_id="s1", length="short" )
    result = SimpleNamespace( research_path="/nowhere/r.md", audio_path=None, script_path=None, total_cost=0.0,
                              pg_artifacts={ "length_report": "**Length**: short, measured audio 5.0 min" } )
    hook   = AsyncMock( return_value={ "language_links": {}, "extra_lines": [], "folder_link": None } )
    with patch( "cosa.agents.podcast_generator.drive_hook.publish_podcast_to_drive", hook ), \
         patch.object( DeepResearchToPodcastJob, "_skipped_topic_names", return_value=[] ):
        abstract, _suffix = asyncio.run( job._chain_completion( result ) )
    assert "**Length**: short, measured audio 5.0 min" in abstract.split( "\n" )
    assert job._make_agent().length == "short"


# --- every door carries the length ----------------------------------------------------------

def test_the_submit_command_hands_length_to_both_jobs_and_refuses_an_unknown_one():
    from cosa.rest import agentic_job_factory as factory
    from cosa.rest.v2.refusal import SubmitRefused
    for command, args in ( ( "agent router go to podcast generator", { "research": "/io/r.md" } ),
                           ( "agent router go to research to podcast", { "query": "q" } ) ):
        job = factory.create_agentic_job( command, { **args, "length": "long" }, "u1", "u@t.com", "s1" )
        assert job.length == "long"
        with pytest.raises( SubmitRefused, match="Unknown length" ):
            factory.create_agentic_job( command, { **args, "length": "huge" }, "u1", "u@t.com", "s1" )


def test_the_card_records_the_length_and_shows_it_and_an_old_card_has_none():
    from cosa.rest import podcast_proxy as pp
    facts   = { "scope": "lupin", "rel": "a.md", "server_path": "/p/a.md", "name": "a.md", "size": 10, "sha256": "0" * 64 }
    payload = pp.card_payload( facts, "Rio", "s", length="short" )
    assert pp.payload_shape_ok( payload ) and pp.card_options( payload ) == ( None, None, None, "short" )
    assert "- length: short" in pp.card_text( payload )[ 1 ]
    old = pp.card_payload( facts, "Rio", "s" )
    assert "length" not in old and "- length:" not in pp.card_text( old )[ 1 ]
    with pytest.raises( ValueError ):
        pp.card_payload( facts, "Rio", "s", length="huge" )


def test_podcast_for_rick_sends_the_length_only_when_given():
    from lupin_mcp.podcast_for_rick import podcast_for_rick_impl
    sent = []

    def _request( method, path, url, key, json_body=None ):
        sent.append( json_body )
        return { "status": "error", "reason": "stop here" }

    run = lambda *a, **k: None
    for chosen in ( "long", "" ):
        with patch( "lupin_mcp.podcast_for_rick.translate_host_path", return_value={ "status": "ok", "path": "lupin/a.md" } ):
            podcast_for_rick_impl( "u", "k", "Rio s", host_path="/h/a.md", length=chosen, request_fn=_request, run_fn=run )
    assert sent[ 0 ][ "length" ] == "long" and "length" not in sent[ 1 ]


def test_the_cli_takes_length_and_refuses_an_unknown_one( monkeypatch, capsys ):
    from cosa.agents.podcast_generator import __main__ as cli
    seen = {}

    async def _fake( args ):
        seen[ "length" ] = args.length
        return 0

    monkeypatch.setattr( cli, "run_podcast_generation", _fake )
    monkeypatch.setattr( "sys.argv", [ "x", "--research", "r.md", "--user-id", "u@t.com", "--length", "short" ] )
    with pytest.raises( SystemExit ):
        cli.main()
    assert seen[ "length" ] == "short"
    monkeypatch.setattr( "sys.argv", [ "x", "--research", "r.md", "--length", "huge" ] )
    with pytest.raises( SystemExit ):
        cli.main()
    assert "invalid choice: 'huge'" in capsys.readouterr().err
