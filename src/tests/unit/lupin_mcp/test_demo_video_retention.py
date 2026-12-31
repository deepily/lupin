"""The demo video retention sweep: each tier, the dry run, and what it must never touch."""

import json
import os
from pathlib import Path

import pytest

import cosa.utils.util as cu
from cosa.agents.demo_narration import gallery, video_folder
from cosa.agents.test_suite import demo_recording
from cosa.config.configuration_manager import MissingConfigKeyError
from lupin_mcp.demo_video import retention

NOW = 2_000_000_000.0
DAY = retention.SECONDS_A_DAY


class Config:
    """A configuration that holds only the age limit."""

    def __init__( self, days ):
        self.days = days

    def get_required( self, key, silent=False, return_type="string" ):
        assert ( key, return_type, silent ) == ( "demo video silent retention days", "int", True )
        if self.days is None: raise MissingConfigKeyError( key, "test", None )
        return int( self.days )


def make( root, name, age_days, *extra, video="video.webm" ):
    """Make one folder under root's demo videos, every file age_days old."""
    folder = root / "io/demo-videos" / name
    folder.mkdir( parents=True )
    for filename in ( video, *extra ):
        path = folder / filename
        path.write_text( "x" )
        os.utime( path, ( NOW - age_days * DAY, ) * 2 )
    return folder


def run( root, *argv, days=30 ):
    return retention.main( list( argv ), config=Config( days ), root=root, now=NOW )


def test_only_an_old_silent_unlisted_folder_is_deleted( tmp_path, capsys ):
    old      = make( tmp_path, "v1/aaaaaaaa", 31, "narration.txt" )
    narrated = make( tmp_path, "v1/bbbbbbbb", 400, "narrated.mp4" )
    listed   = make( tmp_path, "v2/cccccccc", 400, "pr-listed" )
    recent   = make( tmp_path, "v2/dddddddd", 29 )
    assert run( tmp_path, "--apply" ) == 0
    assert not old.exists()
    assert narrated.is_dir() and listed.is_dir() and recent.is_dir()
    out = capsys.readouterr().out
    assert "removed io/demo-videos/v1/aaaaaaaa\n" in out
    assert "(apply, 30 days): narrated 1, listed 1, held 0, recent 1, expired 1; removed 1, failed 0" in out


def plant( root, name, age_days ):
    """Make one saved speech file under root, last used age_days ago."""
    path = root / "io/process-explainer/clips" / name
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_bytes( b"sound" )
    os.utime( path, ( NOW - age_days * DAY, ) * 2 )
    return path


def test_the_sweep_clears_an_old_clip_and_keeps_a_new_one( tmp_path, capsys ):
    old, half, new = plant( tmp_path, "a.pcm", 90.001 ), plant( tmp_path, "b.0.part", 91 ), plant( tmp_path, "c.pcm", 90 )
    assert run( tmp_path, "--apply" ) == 0
    assert not old.exists() and not half.exists() and new.is_file()
    assert "speech clips (90 days without use): kept 1, removed 2, failed 0\n" in capsys.readouterr().out


def test_a_dry_run_keeps_every_clip( tmp_path, capsys ):
    old = plant( tmp_path, "a.pcm", 91 )
    assert run( tmp_path ) == 0
    assert old.is_file()
    assert "kept 0, would remove 1, failed 0\n" in capsys.readouterr().out


def test_a_folder_and_a_link_among_the_clips_are_left_alone( tmp_path ):
    target = tmp_path / "elsewhere.pcm"
    target.write_bytes( b"sound" )
    os.utime( target, ( NOW - 91 * DAY, ) * 2 )
    clips = plant( tmp_path, "new.pcm", 0 ).parent
    ( clips / "folder" ).mkdir()
    ( clips / "link.pcm" ).symlink_to( target )
    assert retention.sweep_clips( clips, True, NOW ) == ( 1, [], [] )
    assert target.is_file() and ( clips / "folder" ).is_dir() and ( clips / "link.pcm" ).is_symlink()


def test_a_file_that_is_neither_a_clip_nor_a_half_clip_is_left_alone( tmp_path ):
    note, other = plant( tmp_path, "readme.txt", 400 ), plant( tmp_path, "pcm", 400 )
    old         = plant( tmp_path, "a.pcm", 400 )
    assert retention.sweep_clips( old.parent, True, NOW ) == ( 0, [ "a.pcm" ], [] )
    assert note.is_file() and other.is_file()


def test_no_clip_folder_is_nothing_to_do( tmp_path ):
    assert retention.sweep_clips( tmp_path / "none", True, NOW ) == ( 0, [], [] )


def test_a_clip_that_cannot_be_deleted_is_reported_and_the_rest_are_swept( tmp_path, capsys, monkeypatch ):
    stuck, other = plant( tmp_path, "a.pcm", 91 ), plant( tmp_path, "b.pcm", 91 )
    real = Path.unlink
    def unlink( path ):
        if path == stuck: raise PermissionError( "read only" )
        real( path )
    monkeypatch.setattr( Path, "unlink", unlink )
    assert run( tmp_path, "--apply" ) == 1
    assert stuck.is_file() and not other.exists()
    captured = capsys.readouterr()
    assert "failed io/process-explainer/clips/a.pcm: read only" in captured.err
    assert "kept 0, removed 1, failed 1" in captured.out


@pytest.mark.parametrize( "link, target", [
    ( "io/process-explainer/clips", "inside" ), ( "io/process-explainer", "../outside" ), ( "io/process-explainer", "inside" ) ] )
def test_a_clip_folder_that_leads_elsewhere_is_refused_after_the_videos_are_swept( tmp_path, capsys, link, target ):
    project = tmp_path / "project"
    video   = make( project, "v1/aaaaaaaa", 90 )
    real    = project / target
    sound   = ( real / "clips" if link == "io/process-explainer" else real ) / "a.pcm"
    sound.parent.mkdir( parents=True )
    sound.write_bytes( b"sound" )
    os.utime( sound, ( NOW - 91 * DAY, ) * 2 )
    ( project / link ).parent.mkdir( parents=True, exist_ok=True )
    ( project / link ).symlink_to( real )
    assert run( project, "--apply" ) == 1
    assert sound.is_file() and not video.exists()
    assert "speech clip sweep refused" in capsys.readouterr().err


def test_a_dry_run_lists_and_deletes_nothing( tmp_path, capsys ):
    old = make( tmp_path, "v1/aaaaaaaa", 31 )
    assert run( tmp_path ) == 0
    assert ( old / "video.webm" ).is_file()
    out = capsys.readouterr().out
    assert "would remove io/demo-videos/v1/aaaaaaaa\n" in out
    assert "(dry run, 30 days)" in out and "would remove 1, failed 0" in out


@pytest.mark.parametrize( "age,tier", [ ( 30, "recent" ), ( 30.001, "expired" ) ] )
def test_the_age_limit_is_inclusive( tmp_path, age, tier ):
    folder = make( tmp_path, "v1/aaaaaaaa", age )
    assert retention.tier_of( folder, 30, NOW ) == tier


def test_the_configured_age_is_the_one_used( tmp_path ):
    folder = make( tmp_path, "v1/aaaaaaaa", 10 )
    assert run( tmp_path, "--apply", days=9 ) == 0
    assert not folder.exists()


def test_one_new_file_keeps_an_old_recording( tmp_path ):
    folder = make( tmp_path, "v1/aaaaaaaa", 90 )
    ( folder / ".narrating" ).write_text( "" )
    os.utime( folder / ".narrating", ( NOW, NOW ) )
    assert run( tmp_path, "--apply" ) == 0
    assert folder.is_dir()


def test_a_folder_without_a_recording_and_links_are_left_alone( tmp_path ):
    other   = make( tmp_path, "v1/notvideo", 90, video="notes.txt" )
    outside = tmp_path / "outside/eeeeeeee"
    outside.mkdir( parents=True )
    ( outside / "video.webm" ).write_text( "x" )
    os.utime( outside / "video.webm", ( NOW - 90 * DAY, ) * 2 )
    videos = tmp_path / "io/demo-videos"
    ( videos / "v1/linked" ).symlink_to( outside )
    ( videos / "linked-release" ).symlink_to( tmp_path / "outside" )
    assert run( tmp_path, "--apply" ) == 0
    assert other.is_dir() and ( outside / "video.webm" ).is_file()


def test_no_demo_video_folder_is_nothing_to_do( tmp_path, capsys ):
    assert run( tmp_path, "--apply" ) == 0
    assert "expired 0; removed 0, failed 0" in capsys.readouterr().out


def test_a_folder_that_cannot_be_deleted_is_reported_and_the_rest_are_swept( tmp_path, capsys, monkeypatch ):
    stuck = make( tmp_path, "v1/aaaaaaaa", 90 )
    other = make( tmp_path, "v1/bbbbbbbb", 90 )
    real  = retention.shutil.rmtree
    def rmtree( folder ):
        if folder == stuck: raise PermissionError( "read only" )
        real( folder )
    monkeypatch.setattr( retention.shutil, "rmtree", rmtree )
    assert run( tmp_path, "--apply" ) == 1
    assert stuck.is_dir() and not other.exists()
    captured = capsys.readouterr()
    assert "failed io/demo-videos/v1/aaaaaaaa: read only" in captured.err
    assert "removed 1, failed 1" in captured.out


@pytest.mark.parametrize( "days", [ 0, -1 ] )
def test_an_age_limit_below_one_day_is_refused( tmp_path, days ):
    folder = make( tmp_path, "v1/aaaaaaaa", 90 )
    with pytest.raises( ValueError, match="at least 1" ):
        retention.sweep( tmp_path / "io/demo-videos", days, True, 0 )
    assert folder.is_dir()


def test_with_no_config_given_it_builds_one_and_keeps_its_banner_off_the_log( tmp_path, capsys, monkeypatch ):
    monkeypatch.setattr( retention.cu, "get_project_root", lambda: str( tmp_path ) )
    built = []
    def manager( **kwargs ):
        built.append( kwargs )
        print( "startup banner" )
        return Config( 30 )
    monkeypatch.setattr( retention, "ConfigurationManager", manager )
    assert retention.main( [] ) == 0
    out = capsys.readouterr().out
    assert built == [ { "env_var_name": "LUPIN_CONFIG_MGR_CLI_ARGS", "silent": True, "mute_splainer": True } ]
    assert "startup banner" not in out and "(dry run, 30 days)" in out


def test_the_shipped_configuration_and_its_splainer_hold_the_age_key():
    conf = Path( cu.get_project_root() ) / "src/conf"
    assert "\ndemo video silent retention days          = 30\n" in ( conf / "lupin-app.ini" ).read_text()
    assert "\ndemo video silent retention days" in ( conf / "lupin-app-splainer.ini" ).read_text()


def test_the_sweep_reads_the_names_the_recorder_narrator_and_gallery_write():
    assert retention.DEMO_DIR       is video_folder.DEMO_DIR
    assert retention.VIDEO_NAME     is video_folder.VIDEO_NAME
    assert retention.NARRATED_NAME  is video_folder.NARRATED_NAME
    assert retention.PR_LISTED_NAME is gallery.PR_LISTED_NAME
    # the recorder still states its own two, so hold them equal
    assert demo_recording.TARGET_ROOT == video_folder.DEMO_DIR
    assert demo_recording.VIDEO_NAME  == video_folder.VIDEO_NAME


def test_the_registry_runs_the_sweep_with_apply_behind_its_own_switch():
    text = ( Path( cu.get_project_root() ) / "src/conf/job-registry.json" ).read_text()
    job  = { entry[ "job" ]: entry for entry in json.loads( text )[ "jobs" ] }[ "demo-video-sweep" ]
    assert job[ "run" ][ "argv" ] == [ "{python}", "-m", "lupin_mcp.demo_video.retention", "--apply" ]
    assert job[ "enabled_key" ] == "cron job demo-video-sweep enabled" and job[ "cron_managed" ] is True


@pytest.mark.parametrize( "days", [ None, "thirty" ] )
def test_a_missing_or_unreadable_age_key_is_refused_by_name( tmp_path, capsys, days ):
    folder = make( tmp_path, "v1/aaaaaaaa", 90 )
    assert run( tmp_path, "--apply", days=days ) == 1
    assert folder.is_dir()
    assert "refused: the INI key 'demo video silent retention days'" in capsys.readouterr().err


@pytest.mark.parametrize( "days", [ 0, -1 ] )
def test_an_age_below_one_day_is_refused_by_the_command_line( tmp_path, capsys, days ):
    folder = make( tmp_path, "v1/aaaaaaaa", 90 )
    assert run( tmp_path, "--apply", days=days ) == 1
    assert folder.is_dir()
    assert f"refused: the INI key demo video silent retention days must be at least 1, got {days}" in capsys.readouterr().err


@pytest.mark.parametrize( "link,target", [ ( "io/demo-videos", "elsewhere" ), ( "io", "elsewhere-io" ) ] )
def test_a_demo_video_folder_that_leads_elsewhere_is_never_swept( tmp_path, capsys, link, target ):
    project = tmp_path / "project"
    outside = tmp_path / target
    videos  = outside if link == "io/demo-videos" else outside / "demo-videos"
    folder  = videos / "v1/aaaaaaaa"
    folder.mkdir( parents=True )
    ( folder / "video.webm" ).write_text( "x" )
    os.utime( folder / "video.webm", ( NOW - 90 * DAY, ) * 2 )
    ( project / link ).parent.mkdir( parents=True )
    ( project / link ).symlink_to( outside )
    assert run( project, "--apply" ) == 1
    assert folder.is_dir()
    assert "demo video sweep refused" in capsys.readouterr().err


def test_a_link_to_a_folder_inside_the_project_is_refused_too( tmp_path, capsys ):
    make( tmp_path, "v1/aaaaaaaa", 90 )
    ( tmp_path / "io/demo-videos" ).rename( tmp_path / "moved" )
    ( tmp_path / "io/demo-videos" ).symlink_to( tmp_path / "moved" )
    assert run( tmp_path, "--apply" ) == 1
    assert ( tmp_path / "moved/v1/aaaaaaaa" ).is_dir()


# ---- a process explainer's folders (row 5.5)

def explainer( root, name, age_days, *extra ):
    """Make an explainer run folder with a preview and its scene copy, each age_days old."""
    return make( root, name, age_days, "explainer.scenes.json", "run.json", *extra, video="preview.mp4" )


def test_an_old_unnarrated_preview_goes_and_the_kept_kinds_stay( tmp_path, capsys ):
    old       = explainer( tmp_path, "v1/demo-old", 90 )
    narrated  = explainer( tmp_path, "v1/demo-narrated", 90, "narrated.mp4" )
    edited    = explainer( tmp_path, "v1/demo-edited", 90 )
    ( edited / "run.json" ).write_text( json.dumps( { "edited": True, "copied_back_sha256": "x" } ) )
    os.utime( edited / "run.json", ( NOW - 90 * DAY, ) * 2 )
    unanswered = explainer( tmp_path, "v1/demo-notes", 90, "notes.json" )
    ( unanswered / "notes.json" ).write_text( json.dumps( { "sent_at": "x", "notes": { }, "answered_by": None } ) )
    os.utime( unanswered / "notes.json", ( NOW - 90 * DAY, ) * 2 )
    claimed = explainer( tmp_path, "v1/demo-claimed", 90, ".narrating" )
    os.utime( claimed / ".narrating", ( NOW, NOW ) )
    os.utime( claimed / "run.json", ( NOW - 90 * DAY, ) * 2 )
    plain = make( tmp_path, "v1/ordinary", 90, video="notes.txt" )
    assert run( tmp_path, "--apply" ) == 0
    assert not old.exists()
    assert all( folder.is_dir() for folder in ( narrated, edited, unanswered, claimed, plain ) )
    assert "narrated 1, listed 0, held 3, recent 0, expired 1; removed 1" in capsys.readouterr().out


def test_an_answered_note_and_copied_back_words_no_longer_hold_a_folder( tmp_path ):
    answered = explainer( tmp_path, "v1/demo-answered", 90, "notes.json" )
    ( answered / "notes.json" ).write_text( json.dumps( { "sent_at": "x", "notes": { }, "answered_by": "demo-next" } ) )
    os.utime( answered / "notes.json", ( NOW - 90 * DAY, ) * 2 )
    assert retention.tier_of( answered, 30, NOW ) == "expired"
    assert retention.is_held( answered ) is False


def test_a_folder_with_no_scene_copy_is_never_held( tmp_path ):
    folder = make( tmp_path, "v1/aaaaaaaa", 90 )
    ( folder / "notes.json" ).write_text( json.dumps( { "sent_at": "x", "notes": { } } ) )
    assert retention.is_held( folder ) is False
