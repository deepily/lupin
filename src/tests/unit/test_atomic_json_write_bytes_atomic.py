"""Tests of write_bytes_atomic and load_json_section."""

import os
import stat
from pathlib import Path

import pytest

from cosa.utils.atomic_json import load_json_section, write_bytes_atomic


def mode_of( path ):
    return stat.S_IMODE( path.stat().st_mode )


def test_it_writes_the_exact_bytes_and_makes_the_folder( tmp_path ):
    target = tmp_path / "new" / "file.bin"
    write_bytes_atomic( target, b"a\r\n\x00b" )
    assert target.read_bytes() == b"a\r\n\x00b"
    assert list( target.parent.iterdir() ) == [ target ]


def test_keep_mode_gives_the_new_file_the_old_ones_permissions( tmp_path ):
    target = tmp_path / "file.bin"
    target.write_bytes( b"old" )
    target.chmod( 0o640 )
    write_bytes_atomic( str( target ), b"new", keep_mode=True )
    assert ( target.read_bytes(), mode_of( target ) ) == ( b"new", 0o640 )


def test_without_keep_mode_the_umask_decides( tmp_path ):
    target = tmp_path / "file.bin"
    target.write_bytes( b"old" )
    target.chmod( 0o640 )
    previous = os.umask( 0o022 )
    try:
        write_bytes_atomic( target, b"new" )
    finally:
        os.umask( previous )
    assert mode_of( target ) == 0o644


def test_keep_mode_writes_the_temp_file_owner_only( tmp_path, monkeypatch ):
    target = tmp_path / "file.bin"
    target.write_bytes( b"old" )
    target.chmod( 0o600 )
    seen = []
    real = Path.chmod
    def looking( self, mode ):
        seen.append( mode_of( self ) )
        real( self, mode )
    monkeypatch.setattr( Path, "chmod", looking )
    write_bytes_atomic( target, b"new", keep_mode=True )
    assert seen == [ 0o600 ]


def test_fsync_is_called_only_when_asked( tmp_path, monkeypatch ):
    calls = []
    monkeypatch.setattr( os, "fsync", calls.append )
    write_bytes_atomic( tmp_path / "a", b"x" )
    assert calls == []
    write_bytes_atomic( tmp_path / "a", b"x", fsync=True )
    assert len( calls ) == 1


def test_a_failed_move_leaves_the_old_file_and_no_temp_file( tmp_path, monkeypatch ):
    target = tmp_path / "file.bin"
    target.write_bytes( b"old" )
    def broken( *_ ): raise OSError( "disk full" )
    monkeypatch.setattr( Path, "replace", broken )
    with pytest.raises( OSError, match="disk full" ): write_bytes_atomic( target, b"new", keep_mode=True )
    assert target.read_bytes() == b"old" and list( tmp_path.iterdir() ) == [ target ]


def test_keep_mode_with_no_old_file_raises_and_leaves_nothing( tmp_path ):
    with pytest.raises( FileNotFoundError ): write_bytes_atomic( tmp_path / "gone", b"new", keep_mode=True )
    assert list( tmp_path.iterdir() ) == []


@pytest.mark.parametrize( "text, expected", [
    ( '{"k": {"a": 1}}', { "a": 1 } ),
    ( '{"k": [1]}', {} ),
    ( "[1]", {} ),
    ( "not json", {} ),
    ( None, {} ),
] )
def test_load_json_section_returns_only_a_dict_section( tmp_path, text, expected ):
    path = tmp_path / "f.json"
    if text is not None: path.write_text( text )
    assert load_json_section( path, "k" ) == expected
