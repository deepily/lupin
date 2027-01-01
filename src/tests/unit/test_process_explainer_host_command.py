"""The host command: stills and checks, the word budget, and the copy-back of edited words."""

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import cosa.utils.util as cu
from cosa.agents.podcast_generator.length import count_spoken_words
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import checks, scenes
from cosa.agents.process_explainer import host_command as hc
from cosa.agents.process_explainer import job as job_mod
from cosa.agents.process_explainer import run_folder as runs
from cosa.agents.process_explainer import voices
from cosa.agents.process_explainer.voices import PacingVoice
from lupin_mcp.demo_video.compose import ComposeError
from tests.unit.test_process_explainer_checks import REPO, Looker, Site, rulings, scene_data

RUN_ID = "demo-20261221T170000Z-c1d2"
MOVED  = "The server keeps the reminder safe."


@pytest.fixture
def site( tmp_path, monkeypatch ):
    """A served repo with a scene file, and a demo video root in tmp_path holding one run of it."""
    found = Site( tmp_path )
    root  = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    monkeypatch.setattr( runs, "served_repos", lambda: found.repos )
    found.run = root / "v1" / RUN_ID
    found.run.mkdir( parents=True )
    runs.start_run( found.run, "px-1", f"{REPO}/docs/snooze.scenes.json", found.scene.read_bytes(), None, False )
    return found


def edit_words( site ):
    """Give the run's own copy new words, as the viewer's Redraw does."""
    data = json.loads( ( site.run / runs.SCENES_NAME ).read_text() )
    data[ "scenes" ][ 0 ][ "lines" ][ 1 ][ "text" ] = MOVED
    ( site.run / runs.SCENES_NAME ).write_text( json.dumps( data ) )
    return ( site.run / runs.SCENES_NAME ).read_bytes()


# ---- the word budget

PAIR_RATE = 1 / ( 0.25 / 182.9 + 0.75 / 203.9 )   # Maria asks a quarter of the words, Mr. Radio answers the rest
# The spoken opening: Maria's 10 words, Mr. Radio's 4 and a topic sentence counted as 10, a breath and a second.
CARDS     = 10 * 60 / 182.9 + ( 4 + 10 ) * 60 / 203.9 + 0.3 + 1.0 + 4.0

def test_ninety_seconds_with_two_four_second_cards_at_185_words_a_minute_holds_252_words():
    assert hc.word_budget( 90, 8, 185 ) == 252
    assert hc.read_budget( "90 seconds" ) == { "target_seconds": 90, "card_seconds": pytest.approx( CARDS, abs=0.01 ), "pause_seconds": 0.0, "words_per_minute": pytest.approx( PAIR_RATE ), "words": 255 }
    assert hc.read_budget( "90 seconds", "maria" ) == { "target_seconds": 90, "card_seconds": pytest.approx( CARDS, abs=0.01 ), "pause_seconds": 0.0, "words_per_minute": 182.9, "words": 235 }


def test_a_default_narrator_that_is_no_podcast_voice_stops_the_check_and_the_budget( site, tmp_path, monkeypatch, capsys ):
    monkeypatch.setattr( voices, "required_text", lambda key, config_mgr=None: "Morgan" )
    assert hc.run_checks( site.scene, site.repos, tmp_path / "out" ) == hc.UNREADABLE
    assert "cannot check: 'process explainer default speaker' is 'Morgan'" in capsys.readouterr().out
    assert hc.main( [ "budget", "90 seconds" ], repos={} ) == hc.UNREADABLE
    assert "cannot work out the budget: 'process explainer default speaker' is 'Morgan'" in capsys.readouterr().out


def test_the_budget_command_takes_a_narrator_in_any_case( capsys ):
    assert hc.main( [ "budget", "90 seconds", "--speaker", "Maria" ], repos={} ) == hc.OK
    assert "235 words" in capsys.readouterr().out


def test_the_budget_rounds_down_and_cards_that_fill_the_video_leave_no_words():
    assert hc.word_budget( 90, 8, 185.5 ) == 253 and hc.word_budget( 8, 8, 185 ) == 0 and hc.word_budget( 5, 8, 185 ) == 0


def test_a_speaking_rate_that_is_not_above_zero_is_refused():
    with pytest.raises( ValueError, match="must be above 0, got 0" ): hc.word_budget( 90, 8, 0 )


@pytest.mark.parametrize( "length, seconds", [ ( "1.5 min", 90 ), ( "1 minute 30 seconds", 90 ), ( "1:30", 90 ) ] )
def test_a_length_is_read_as_the_demo_builder_reads_it( length, seconds ):
    assert hc.read_budget( length )[ "target_seconds" ] == seconds


def test_a_length_that_cannot_be_read_is_refused_with_how_to_write_one():
    with pytest.raises( ValueError, match="cannot read a length from 'a minute and a half'. Say it as" ): hc.read_budget( "a minute and a half" )


def a_script_of( words, lines=3 ):
    """Scene data whose narration holds exactly this many words, in the given number of lines."""
    each = [ words // lines + ( 1 if number < words % lines else 0 ) for number in range( lines ) ]
    return { "scenes": [ { "lines": [ { "text": " ".join( [ "word" ] * count ) } for count in each ] } ] }


def test_the_preview_of_a_script_of_the_budget_comes_to_within_five_percent_of_ninety_seconds():
    data    = a_script_of( hc.read_budget( "90 seconds" )[ "words" ] )
    lines   = data[ "scenes" ][ 0 ][ "lines" ]
    assert sum( len( line[ "text" ].split() ) for line in lines ) == 255
    data[ "title_card" ] = { "heading": "A title", "topic": " ".join( [ "word" ] * 10 ) }
    for line in lines[ ::4 ]: line[ "speaker" ] = "Maria"
    seconds = hc.preview_seconds( data )
    assert abs( seconds - 90 ) / 90 < 0.05
    voice  = PacingVoice()
    spoken = [ asyncio.run( voice.generate_segment_audio( SimpleNamespace( text=line[ "text" ], speaker=line.get( "speaker", "Mr. Radio" ), role="x" ), index ) ).duration_seconds
               for index, line in enumerate( lines ) ]
    breaths = sum( voices.silences_of( data, [ line.get( "speaker", "Mr. Radio" ) for line in lines ] ) )
    assert breaths > 0
    assert sum( spoken ) + breaths + CARDS == pytest.approx( seconds, abs=0.01 )


# ---- the stills and the checks

def test_a_still_is_drawn_for_each_scene_at_the_previews_own_timing( site, tmp_path ):
    data   = scenes.load_scenes( site.scene, site.repos )
    stills = job_mod.draw_stills( data, tmp_path )
    assert [ path.name for path in stills ] == [ "scene-1.png", "scene-2.png" ]
    assert [ Image.open( path ).size for path in stills ] == [ ( 1920, 1080 ) ] * 2


def test_the_stills_are_taken_0_2_seconds_before_each_scene_ends( site, monkeypatch ):
    taken = []
    monkeypatch.setattr( job_mod, "write_stills", lambda data, times, folder, lead: taken.append( lead ) or [] )
    job_mod.draw_stills( scenes.load_scenes( site.scene, site.repos ), site.scene.parent )
    assert taken == [ 0.2 ]


def test_the_stills_are_timed_from_the_voices_own_rate_and_the_spoken_words( site, monkeypatch ):
    taken = []
    monkeypatch.setattr( job_mod, "write_stills", lambda data, times, folder, lead: taken.append( times ) or [] )
    monkeypatch.setattr( voices, "required_non_negative_float", lambda key, config_mgr=None: { voices.rate_key( "male" ): 60.0 }[ key ] )
    data = scenes.load_scenes( site.scene, site.repos )
    said = [ "one *[sighs]* two" for scene in data[ "scenes" ] for line in scene[ "lines" ] ]
    for scene in data[ "scenes" ]:
        for line in scene[ "lines" ]: line[ "text" ] = "one *[sighs]* two"
    assert count_spoken_words( said[ 0 ] ) != 2
    job_mod.draw_stills( data, site.scene.parent )
    assert taken[ 0 ][ -1 ][ "end" ] == pytest.approx( 2.0 * len( said ), abs=0.001 )


def checker( site, agy ):
    """A stand-in for check_explainer that uses the site's own agy stand-in."""
    return lambda scene_path, repos, folder, stills: checks.check_explainer( scene_path, repos, folder, config=site.config, agy_bin=str( site.agy ), runner=agy,
                                                                             sleep=site.waits.append, stills=stills )


def test_a_clean_scene_file_passes_prints_each_result_and_leaves_stills_and_checks( site, tmp_path, capsys ):
    out  = tmp_path / "out"
    agy  = Looker( json.dumps( rulings( "ok", "ok", "ok" ) ) )
    code = hc.run_checks( site.scene, site.repos, out, check=checker( site, agy ) )
    said = capsys.readouterr().out
    assert code == hc.OK
    assert "stills: 2 written to" in said and "checks: pass" in said
    assert "scene 'a-tap' line 1: pass" in said and "scene 'a-restart' line 1: pass" in said
    assert sorted( path.name for path in out.glob( "scene-*.png" ) ) == [ "scene-1.png", "scene-2.png" ] and ( out / "checks.json" ).is_file()
    assert sorted( agy.held ) == [ "picture-1.png", "picture-2.png" ]


def test_a_refused_line_stops_it_with_a_non_zero_code_and_prints_the_line_and_its_reason( site, tmp_path, capsys ):
    code = hc.run_checks( site.scene, site.repos, tmp_path / "out", check=checker( site, Looker( json.dumps( rulings( "ok", "adds", "ok" ) ) ) ) )
    said = capsys.readouterr().out
    assert code == hc.REFUSED
    assert "scene 'a-tap' line 2: refused (adds: reason 2)" in said and "STOPPED:" in said


def test_a_false_quote_stops_it_and_prints_the_quote( site, tmp_path, capsys ):
    data = scene_data()
    data[ "scenes" ][ 1 ][ "quote" ] = "everything is lost on the way"
    site.write( data )
    code = hc.run_checks( site.scene, site.repos, tmp_path / "out", check=checker( site, Looker( "unused" ) ) )
    said = capsys.readouterr().out
    assert code == hc.REFUSED and "quote of scene 'a-restart': is not in the explainer" in said


def test_an_accepted_line_is_printed_as_accepted( capsys ):
    line  = { "scene": "s", "line": 1, "result": checks.REFUSED, "fault": "adds", "reason": "r", "rests_on": "h", "acceptance": { "by": "rick", "at": "t", "rests_on": "h", "fault": "adds" } }
    hc._print_checks( { "result": "pass", "quotes": [], "lines": [ line ] } )
    assert "scene 's' line 1: accepted (adds: r)" in capsys.readouterr().out


def test_a_scene_file_that_cannot_be_read_and_a_browser_that_will_not_start_are_unreadable_requests( site, tmp_path, monkeypatch, capsys ):
    assert hc.run_checks( tmp_path / "missing.json", site.repos, tmp_path / "out" ) == hc.UNREADABLE
    assert "cannot check: " in capsys.readouterr().out
    def no_browser( *_ ): raise ComposeError( "Chromium did not start" )
    monkeypatch.setattr( job_mod, "write_stills", no_browser )
    assert hc.run_checks( site.scene, site.repos, tmp_path / "out" ) == hc.UNREADABLE
    assert "cannot check: Chromium did not start" in capsys.readouterr().out


def test_without_a_stand_in_the_real_check_is_the_one_that_runs( site, tmp_path, monkeypatch ):
    taken = []
    monkeypatch.setattr( checks, "check_explainer", lambda *args, **options: taken.append( ( args, options ) ) or { "result": "pass", "quotes": [], "lines": [] } )
    assert hc.run_checks( site.scene, site.repos, tmp_path / "out" ) == hc.OK
    assert len( taken ) == 1 and len( taken[ 0 ][ 1 ][ "stills" ] ) == 2


# ---- the copy-back

def test_edited_words_are_copied_beside_the_explainer_and_run_json_records_the_copy( site ):
    wanted = edit_words( site )
    site.scene.chmod( 0o640 )
    beside = sorted( site.scene.parent.iterdir() )
    before = site.scene.read_bytes()
    done, message = hc.copy_back( RUN_ID, site.repos )
    run = json.loads( ( site.run / runs.RUN_NAME ).read_text() )
    assert done and message.startswith( "copied the run's words to " )
    assert site.scene.read_bytes() == wanted != before
    assert run[ "copied_back_sha256" ] == checks.file_sha256( site.scene ) and run[ "source_sha256" ] != run[ "copied_back_sha256" ]
    assert oct( site.scene.stat().st_mode & 0o777 ) == "0o640" and sorted( site.scene.parent.iterdir() ) == beside


def test_a_second_copy_back_finds_the_words_already_there_and_changes_nothing( site ):
    edit_words( site )
    hc.copy_back( RUN_ID, site.repos )
    stamp = site.scene.stat().st_mtime_ns
    assert hc.copy_back( RUN_ID, site.repos ) == ( True, f"{site.scene} already holds this run's words" )
    assert site.scene.stat().st_mtime_ns == stamp


def test_a_file_that_changed_since_the_run_started_is_not_replaced( site ):
    edit_words( site )
    site.scene.write_text( site.scene.read_text() + " " )
    kept = site.scene.read_bytes()
    done, reason = hc.copy_back( RUN_ID, site.repos )
    assert ( done, "has changed since the run started" in reason, site.scene.read_bytes() ) == ( False, True, kept )
    assert json.loads( ( site.run / runs.RUN_NAME ).read_text() )[ "copied_back_sha256" ] is None


def test_a_run_that_is_busy_with_the_folder_copies_nothing( site ):
    edit_words( site )
    before = site.scene.read_bytes()
    ( site.run / folders.MARKER_NAME ).write_text( "" )
    done, reason = hc.copy_back( RUN_ID, site.repos )
    assert ( done, reason.startswith( "a run is busy with this folder" ), site.scene.read_bytes() ) == ( False, True, before )


def test_a_run_that_was_never_edited_has_nothing_to_copy( site ):
    assert hc.copy_back( RUN_ID, site.repos ) == ( False, "this run's words are the ones it started with, so there is nothing to copy" )


@pytest.mark.parametrize( "source, words", [ ( "no-such-repo/docs/x.json", "is not in a served repo" ), ( f"{REPO}", "is not in a served repo" ), ( f"{REPO}/../escape.json", "leaves its repo" ) ] )
def test_a_source_that_is_in_no_served_repo_or_leaves_its_repo_is_refused( site, source, words ):
    edit_words( site )
    runs.update_run( site.run, source=source )
    done, reason = hc.copy_back( RUN_ID, site.repos )
    assert not done and words in reason


def test_a_run_with_no_source_is_refused( site ):
    runs.update_run( site.run, source=None )
    assert hc.copy_back( RUN_ID, site.repos )[ 0 ] is False


def test_a_folder_that_is_a_link_out_of_the_repo_is_not_written_through( site, tmp_path ):
    outside = tmp_path / "outside"
    outside.mkdir()
    ( outside / "x.scenes.json" ).write_bytes( site.scene.read_bytes() )
    ( site.root / "docs" / "linked" ).symlink_to( outside )
    edit_words( site )
    runs.update_run( site.run, source=f"{REPO}/docs/linked/x.scenes.json" )
    before = ( outside / "x.scenes.json" ).read_bytes()
    done, reason = hc.copy_back( RUN_ID, site.repos )
    assert ( done, "is a link that leads out of its repo" in reason, ( outside / "x.scenes.json" ).read_bytes() ) == ( False, True, before )
    assert [ path.name for path in outside.iterdir() ] == [ "x.scenes.json" ]


def test_a_source_that_is_a_link_or_is_gone_is_refused( site, tmp_path ):
    edit_words( site )
    real = tmp_path / "real.json"
    real.write_bytes( site.scene.read_bytes() )
    site.scene.unlink()
    site.scene.symlink_to( real )
    assert "is not a plain file" in hc.copy_back( RUN_ID, site.repos )[ 1 ]
    site.scene.unlink()
    assert "cannot read " in hc.copy_back( RUN_ID, site.repos )[ 1 ]


def test_a_write_that_fails_leaves_the_file_run_json_and_no_scratch_file_as_they_were( site, monkeypatch ):
    edit_words( site )
    before = site.scene.read_bytes()
    beside = sorted( site.scene.parent.iterdir() )
    def broken( *_ ): raise OSError( "disk full" )
    monkeypatch.setattr( Path, "replace", broken )
    with pytest.raises( OSError, match="disk full" ): hc.copy_back( RUN_ID, site.repos )
    assert site.scene.read_bytes() == before and sorted( site.scene.parent.iterdir() ) == beside
    assert json.loads( ( site.run / runs.RUN_NAME ).read_text() )[ "copied_back_sha256" ] is None


def test_an_id_that_names_no_run_is_refused( site ):
    with pytest.raises( runs.RunNotFound ): hc.copy_back( "demo-20261221T170000Z-ffff", site.repos )


# ---- the command line

def test_the_budget_command_prints_the_words_and_what_they_assume( capsys ):
    assert hc.main( [ "budget", "90 seconds" ], repos={} ) == hc.OK
    assert capsys.readouterr().out == "255 words: 90 s, less 12.7 s of cards and 0 s of pauses, at 198.211 words a minute\n"


def test_a_length_the_command_cannot_read_is_an_unreadable_request( capsys ):
    assert hc.main( [ "budget", "a minute and a half" ], repos={} ) == hc.UNREADABLE
    assert "cannot work out the budget: cannot read a length from" in capsys.readouterr().out


def test_the_check_command_names_a_folder_under_io_for_its_work_unless_told_another( site, tmp_path, monkeypatch ):
    seen = []
    monkeypatch.setattr( hc, "run_checks", lambda path, repos, out: seen.append( ( path, out ) ) or hc.OK )
    monkeypatch.setattr( cu, "get_project_root", lambda: str( tmp_path ) )
    assert hc.main( [ "check", str( site.scene ) ], repos=site.repos ) == hc.OK
    assert hc.main( [ "check", str( site.scene ), "--out", str( tmp_path / "mine" ) ], repos=site.repos ) == hc.OK
    assert seen[ 0 ][ 0 ] == site.scene.resolve() and seen[ 0 ][ 1 ].parent == tmp_path / hc.WORK_DIR and seen[ 0 ][ 1 ].name.startswith( "snooze.scenes-" )
    assert seen[ 1 ][ 1 ] == tmp_path / "mine"


def test_the_copy_back_command_says_what_happened_and_exits_by_it( site, capsys ):
    assert hc.main( [ "copy-back", RUN_ID ], repos=site.repos ) == hc.REFUSED
    assert "nothing to copy" in capsys.readouterr().out
    edit_words( site )
    assert hc.main( [ "copy-back", RUN_ID ], repos=site.repos ) == hc.OK
    assert hc.main( [ "copy-back", "demo-20261221T170000Z-ffff" ], repos=site.repos ) == hc.UNREADABLE
    assert capsys.readouterr().out.endswith( runs.NOT_A_RUN + "\n" )


class FakeConfig:
    """A configuration manager holding a few external repo keys."""

    values = { "external repos": [ "planning-is-prompting", "elsewhere" ], "external repo planning-is-prompting path": "/var/external-projects/planning-is-prompting",
               "external repo planning-is-prompting allowed prefixes": [ "docs/" ], "external repo elsewhere path": "/srv/elsewhere", "external repo elsewhere allowed prefixes": [] }

    def get_keys( self ): return list( self.values )

    def get( self, key, default=None, **options ): return self.values.get( key, default )


def test_the_hosts_repos_are_the_servers_with_each_container_path_moved_to_the_hosts_folder( tmp_path ):
    ( tmp_path / "planning-is-prompting" ).mkdir()
    found = hc.host_repos( FakeConfig(), environ={ hc.PROJECTS_ENV: str( tmp_path ) } )
    assert sorted( found ) == [ "planning-is-prompting" ] and found[ "planning-is-prompting" ].root == str( tmp_path / "planning-is-prompting" )
    assert found[ "planning-is-prompting" ].allowed_prefixes == ( "docs/", )   # a path that is not under the projects' folder is left as it is, and is not there


@pytest.mark.parametrize( "root, expected", [ ( "/p/lupin/.claude/worktrees/seat-x", "/p" ), ( "/p/lupin", "/p" ) ] )
def test_without_an_environment_setting_the_projects_folder_is_the_one_above_the_main_checkout( monkeypatch, root, expected ):
    monkeypatch.setattr( cu, "get_project_root", lambda: root )
    seen = []
    monkeypatch.setattr( hc, "build_scope_registry", lambda config: seen.append( config.get( "external repo planning-is-prompting path" ) ) or {} )
    hc.host_repos( FakeConfig(), environ={} )
    assert seen == [ expected + "/planning-is-prompting" ]


def test_with_no_configuration_manager_given_the_process_own_is_read( monkeypatch ):
    made = []
    monkeypatch.setattr( hc, "ConfigurationManager", lambda env_var_name: made.append( env_var_name ) or FakeConfig() )
    monkeypatch.setattr( hc, "build_scope_registry", lambda config: {} )
    assert hc.host_repos( environ={ hc.PROJECTS_ENV: "/x" } ) == {} and made == [ "LUPIN_CONFIG_MGR_CLI_ARGS" ]


def test_the_commands_with_no_repos_given_use_the_hosts_repos( site, monkeypatch ):
    monkeypatch.setattr( hc, "host_repos", lambda: site.repos )
    assert hc.main( [ "copy-back", RUN_ID ] ) == hc.REFUSED


def test_a_missing_or_unknown_command_is_unreadable_and_help_is_not_an_error( capsys ):
    assert hc.main( [], repos={} ) == hc.UNREADABLE
    assert hc.main( [ "frobnicate" ], repos={} ) == hc.UNREADABLE
    assert hc.main( [ "--help" ], repos={} ) == hc.OK


# ---- the architecture check

def test_the_host_command_asks_the_architecture_check_after_the_judge_and_a_refusal_stops_it( site, tmp_path, capsys, monkeypatch ):
    asked = []
    def refuse( scene_path, repos, folder, config=None ):
        asked.append( ( scene_path, folder ) )
        failure        = checks.ChecksFailed( "the code 'x:y.z' is not in the index" )
        failure.checks = json.loads( ( Path( folder ) / "checks.json" ).read_text( encoding="utf-8" ) )
        raise failure
    monkeypatch.setattr( job_mod.architecture_check, "check_architecture", refuse )
    out  = tmp_path / "out"
    code = hc.run_checks( site.scene, site.repos, out, check=checker( site, Looker( json.dumps( rulings( "ok", "ok", "ok" ) ) ) ) )
    assert code == hc.REFUSED and asked == [ ( site.scene, str( out ) ) ]
    assert "STOPPED:\nthe code 'x:y.z' is not in the index" in capsys.readouterr().out


def test_the_host_command_prints_the_record_the_architecture_check_returns( site, tmp_path, capsys, monkeypatch ):
    record = { "result": "pass", "quotes": [], "lines": [], "architecture": {} }
    monkeypatch.setattr( job_mod.architecture_check, "check_architecture", lambda *args, **kwargs: record )
    code = hc.run_checks( site.scene, site.repos, tmp_path / "out", check=checker( site, Looker( json.dumps( rulings( "ok", "ok", "ok" ) ) ) ) )
    assert code == hc.OK and "checks: pass" in capsys.readouterr().out


# ---- pins for a run narrated before the click wrote them

def narrated( site ):
    ( site.run / folders.NARRATED_NAME ).write_bytes( b"mp4" )


def test_pin_refuses_a_run_that_was_never_narrated( site, monkeypatch ):
    monkeypatch.setattr( runs, "pin_approved", lambda *a: pytest.fail( "nothing may be pinned" ) )
    done, reason = hc.pin_narrated( RUN_ID, site.repos )
    assert done is False and "never narrated" in reason


def test_pin_refuses_a_busy_run( site, monkeypatch ):
    narrated( site )
    folders.claim_narration( site.run, "other-job" )
    monkeypatch.setattr( runs, "pin_approved", lambda *a: pytest.fail( "nothing may be pinned" ) )
    done, reason = hc.pin_narrated( RUN_ID, site.repos )
    assert done is False and "busy" in reason and folders.claim_holder( site.run ) == "other-job"


@pytest.mark.parametrize( "changed, word", [ ( True, "copy-back" ), ( False, "nothing to pin" ) ] )
def test_pin_pins_a_narrated_run_under_a_claim_and_gives_it_back( site, monkeypatch, changed, word ):
    narrated( site )
    held = []
    monkeypatch.setattr( runs, "pin_approved", lambda directory, repos, config: held.append( folders.claim_holder( directory ) ) or changed )
    done, message = hc.pin_narrated( RUN_ID, site.repos )
    assert done is True and word in message and held == [ f"pin-{RUN_ID}" ] and folders.claim_holder( site.run ) is None


def test_pin_says_why_a_drawing_cannot_be_pinned( site, monkeypatch ):
    narrated( site )
    def refuse( *a ): raise ValueError( "a code name is made up" )
    monkeypatch.setattr( runs, "pin_approved", refuse )
    assert hc.pin_narrated( RUN_ID, site.repos ) == ( False, "a code name is made up" )
    assert folders.claim_holder( site.run ) is None


def test_the_pin_command_prints_its_answer_and_exits_by_it( site, capsys ):
    assert hc.main( [ "pin", RUN_ID ], repos=site.repos ) == hc.REFUSED
    assert "never narrated" in capsys.readouterr().out


@pytest.mark.parametrize( "name, value, said", [
    ( "required_text", "Nora", "process explainer default asking speaker" ),
    ( "required_non_negative_float", 1.5, "process explainer asking speaker share" ),
] )
def test_a_wrong_pair_setting_stops_the_budget( monkeypatch, name, value, said ):
    real = getattr( hc, name )
    monkeypatch.setattr( hc, name, lambda key, config_mgr=None: value if key in ( voices.ASKER_KEY, voices.ASKER_SHARE_KEY ) else real( key, config_mgr ) )
    with pytest.raises( ValueError, match=said ):
        hc.read_budget( "90 seconds" )


def test_the_budget_takes_off_the_pause_after_each_scene( capsys ):
    found = hc.read_budget( "90 seconds", "mr. radio", scenes=10 )
    assert ( found[ "pause_seconds" ], found[ "words" ] ) == ( 10.0, int( ( 80 - CARDS ) * 203.9 / 60 ) )
    assert hc.main( [ "budget", "90 seconds", "--scenes", "10" ], repos={} ) == hc.OK
    assert "less 12.7 s of cards and 10 s of pauses" in capsys.readouterr().out
