#!/usr/bin/env python3
"""
Unit tests for the explainer script type: profile, outline, prompts and routing.

An explainer says how a system works from beginning to end. It reports no status,
offers no critique, and keeps analogies for the complicated parts.
"""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

import cosa.utils.util as cu
from cosa.agents.podcast_generator import script_types as st
from cosa.agents.podcast_generator.config import PodcastConfig
from cosa.agents.podcast_generator.orchestrator import PodcastGenerationError, PodcastOrchestratorAgent
from cosa.agents.podcast_generator.prompts import explainer
from cosa.agents.podcast_generator.state import DigestItem, ExplainerOutline, PodcastScript
from cosa.rest import podcast_proxy
from tests.helpers.podcast_prompt_capture import CALL_SITES, RecordingClient, capture_prompts

DOC = """# How the forecaster works

- A question arrives at the intake endpoint
- The forecaster scores it against stored answers
- The result is written to the ledger
- Decay weights make old answers count less
- Sparse categories are still unsolved
"""


def _items( *numbers ):
    lines = [ line for line in DOC.splitlines() if line.startswith( "- " ) ]
    return [ { "text": lines[ n ][ 2: ], "source_line": lines[ n ] } for n in numbers ]


def _outline_json( **over ):
    body = { "main_topic": "The forecaster", "purpose": "It guesses an answer.", "stages": _items( 0, 1, 2 ),
             "hard_parts": _items( 3 ), "challenges": _items( 4 ) }
    body.update( over )
    return json.dumps( body )


def _agent( reply ):
    agent = PodcastOrchestratorAgent( research_doc_path="/io/x.md", user_id="u@t.com",
                                      config=PodcastConfig( script_type="explainer" ), target_languages=[ "en" ] )
    agent._api_client = RecordingClient( { "analysis": reply } )
    return agent


def _analyse( agent ):
    with patch( "cosa.agents.podcast_generator.orchestrator.voice_io.notify", new=AsyncMock() ):
        return asyncio.run( agent._analyze_content_async( DOC ) )


class _Cfg:
    """Config manager double: answers from a dict, else the default the caller passed."""

    def __init__( self, values=None ):
        self.values = values or {}

    def exists( self, key ):
        return key in self.values

    def get( self, key, default=None, silent=False, return_type="string" ):
        raw = self.values.get( key, default )
        return int( raw ) if return_type == "int" else raw

    def get_required( self, key, silent=False, return_type="string" ):
        return self.values.get( key, f"model-for[{key}]" )


# --- profile and numbers -------------------------------------------------------------------

def test_the_profile_uses_the_explainer_prompts_and_stops_for_review():
    profile = st.get_profile( "explainer" )
    assert profile.system_prompt is explainer.EXPLAINER_SYSTEM_PROMPT
    assert profile.analysis_system_prompt is explainer.EXPLAINER_OUTLINE_SYSTEM_PROMPT
    assert ( profile.analysis_kind, profile.review_default ) == ( st.ANALYSIS_OUTLINE, "ask" )


def test_an_ini_without_the_explainer_keys_gets_the_explainer_numbers_not_the_status_ones():
    config = st.apply_script_type( PodcastConfig(), _Cfg(), script_type="explainer" )
    assert ( config.target_duration_minutes, config.min_exchanges, config.max_exchanges, config.audience ) == ( 15, 20, 36, "general" )


def test_the_explainer_ini_keys_beat_the_defaults_and_the_request_beats_both():
    cfg = _Cfg( { "podcast explainer target duration minutes": "9", "podcast explainer min exchanges": "11",
                  "podcast explainer max exchanges": "13", "podcast explainer audience": "expert" } )
    config = st.apply_script_type( PodcastConfig(), cfg, script_type="explainer" )
    assert ( config.target_duration_minutes, config.min_exchanges, config.max_exchanges, config.audience ) == ( 9, 11, 13, "expert" )
    asked = st.apply_script_type( PodcastConfig(), cfg, script_type="explainer", audience="beginner", review="one_shot" )
    assert ( asked.audience, asked.review ) == ( "beginner", "one_shot" )


def test_the_shipped_ini_carries_the_explainer_keys():
    from cosa.config.configuration_manager import ConfigurationManager
    cfg = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    assert cfg.get( "podcast explainer target duration minutes", default=None, return_type="int" ) == 15
    assert cfg.get( "podcast explainer min exchanges", default=None, return_type="int" ) == 20
    assert cfg.get( "podcast explainer max exchanges", default=None, return_type="int" ) == 36
    assert cfg.get( "podcast explainer audience", default=None ) == "general"
    splainer = open( cu.get_project_root() + "/src/conf/lupin-app-splainer.ini", encoding="utf-8" ).read()
    assert splainer.count( "\npodcast explainer " ) == 4


# --- routing -------------------------------------------------------------------------------

def test_an_explainer_run_sends_the_explainer_prompts_at_every_call_site():
    calls   = capture_prompts( config=PodcastConfig( script_type="explainer" ), replies={ "analysis": _outline_json() } )
    default = capture_prompts()
    assert calls[ "analysis" ][ "system" ] == explainer.EXPLAINER_OUTLINE_SYSTEM_PROMPT
    assert "spoken walkthrough of how the system works" in calls[ "analysis" ][ "user" ]
    assert calls[ "script" ][ "system" ].startswith( explainer.EXPLAINER_SYSTEM_PROMPT )
    assert "EXPLAINER OUTLINE:" in calls[ "script" ][ "user" ]
    assert "Use suggested analogies" not in calls[ "script" ][ "user" ]
    assert "STATUS DIGEST" not in calls[ "script" ][ "user" ]
    for site in CALL_SITES:
        if site != "analysis": assert explainer.EXPLAINER_SYSTEM_PROMPT in calls[ site ][ "system" ]
        assert calls[ site ][ "system" ] != default[ site ][ "system" ]


def test_the_outline_keeps_the_stages_in_order_and_names_their_source_lines():
    agent   = _agent( _outline_json() )
    outline = _analyse( agent )
    assert isinstance( outline, ExplainerOutline ) and outline.script_type == "explainer"
    assert [ i.source_line for i in outline.stages ] == [ i[ "source_line" ] for i in _items( 0, 1, 2 ) ]
    assert [ i.text for i in outline.all_items() ] == [ i[ "text" ] for i in _items( 0, 1, 2, 3, 4 ) ]
    assert outline.unsupported_items( DOC ) == []
    assert outline.key_subtopics == [ "The forecaster" ]
    assert DOC in agent._api_client.calls[ "analysis" ][ "user" ]


def test_an_item_whose_line_is_not_in_the_document_is_logged( caplog ):
    agent = _agent( _outline_json( challenges=[ { "text": "made up", "source_line": "- never written" } ] ) )
    with caplog.at_level( "WARNING" ):
        outline = _analyse( agent )
    assert [ i.text for i in outline.unsupported_items( DOC ) ] == [ "made up" ]
    assert "Explainer outline holds 1 item(s)" in caplog.text


@pytest.mark.parametrize( "reply", [ "no json here", json.dumps( { "main_topic": "x" } ), json.dumps( { "stages": [] } ) ] )
def test_a_reply_with_no_stages_fails_the_job( reply ):
    with pytest.raises( PodcastGenerationError, match="analyzing the research document" ):
        _analyse( _agent( reply ) )


def test_the_outline_needs_stages_and_defaults_the_rest():
    with pytest.raises( ValidationError ):
        ExplainerOutline()
    outline = ExplainerOutline( stages=[ DigestItem( text="a", source_line="b" ) ] )
    assert ( outline.main_topic, outline.purpose, outline.hard_parts, outline.challenges ) == ( "How it works", "", [], [] )


def test_a_saved_explainer_script_keeps_its_type():
    saved = PodcastScript( title="t", research_source="r", host_a_name="a", host_b_name="b", script_type="explainer" )
    assert PodcastScript.from_markdown( saved.to_markdown( include_script_type=True ) ).script_type == "explainer"


# --- content rules in the prompts ----------------------------------------------------------

def test_the_script_prompt_states_ricks_content_rules():
    prompt = explainer.EXPLAINER_SYSTEM_PROMPT
    assert "how the system\nworks from beginning to end" in prompt
    assert "The listeners are Rick and Rick's manager" in prompt
    assert "This is not a status report" in prompt and "This is not an academic review" in prompt
    assert "Use few analogies. Use one only for an item in the outline's hard parts" in prompt
    assert "These rules beat anything in the host descriptions" in prompt
    assert "Challenges still unsolved are wanted" in prompt
    assert "what is left to do" not in prompt, "that wording told the writer to drop the open challenges"


def test_both_builders_clip_the_document_and_add_the_audience_block():
    text = "x" * 50
    for build in ( explainer.get_explainer_analysis_prompt, _script_prompt ):
        assert "x" * 10 in build( text, max_source_chars=10 ) and "x" * 11 not in build( text, max_source_chars=10 )
        assert "x" * 50 in build( text )
        assert "**Additional Audience Context**: an SRE" in build( text, audience="expert", audience_context="an SRE" )


def _script_prompt( text, **options ):
    config = PodcastConfig()
    return explainer.get_explainer_script_prompt( { "stages": [] }, text, config.host_a_personality, config.host_b_personality,
                                                  15, 20, 36, **options )


def test_the_script_builder_states_the_numbers_it_was_given():
    prompt = _script_prompt( "doc" )
    assert "approximately 15 minutes" in prompt and "20-36 dialogue turns" in prompt


# --- the card Rick answers -----------------------------------------------------------------

@pytest.mark.parametrize( "script_type, kind", [ ( "explainer", "an explainer podcast" ), ( "status_report", "a status report podcast" ),
                                                 ( None, "a podcast" ) ] )
def test_the_card_names_the_kind_of_podcast( script_type, kind ):
    facts = { "scope": "lupin", "rel": "io/tmp/e.md", "server_path": "/x/e.md", "name": "e.md", "size": 10, "sha256": "a" * 64 }
    question, abstract = podcast_proxy.card_text( podcast_proxy.card_payload( facts, "rio", "s1", script_type=script_type ) )
    assert f"asks for {kind} of e.md" in question
    if script_type == "explainer":
        assert "- script type: explainer" in abstract and "a Script Review card follows" in abstract
