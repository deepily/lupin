"""
Unpacking built client files, over real tars and folders. Venue: :7999 (unit).
"""
import io
import tarfile

import pytest

from lupin_mcp.reuse_harness import built_files
from lupin_mcp.reuse_harness import errors as err

GOOD = "src/lupin_app/static/dist/app.js"


def tar_of( *members ):
    """Return the bytes of a tar of ( name, content, type, link target ) members."""
    sink = io.BytesIO()
    with tarfile.open( fileobj=sink, mode="w" ) as tar:
        for name, content, kind, link in members:
            info = tarfile.TarInfo( name )
            info.type, info.linkname, info.size, info.mode = kind, link, len( content ), 0o4755
            tar.addfile( info, io.BytesIO( content ) )
    return sink.getvalue()


def plain( name, content=b"x" ):
    return ( name, content, tarfile.REGTYPE, "" )


def refused( data, tree, said ):
    with pytest.raises( err.HarnessError, match=said ) as caught:
        built_files.unpack_built( data, tree )
    assert caught.value.code == err.TESTS_TAMPERED


def test_built_files_land_under_the_tree_with_plain_modes( tmp_path ):
    assert built_files.unpack_built( tar_of( plain( GOOD, b"code" ) ), tmp_path ) == [ GOOD ]
    assert ( tmp_path / GOOD ).read_bytes() == b"code"
    assert ( tmp_path / GOOD ).stat().st_mode & 0o7777 == 0o644


@pytest.mark.parametrize( "member, said", [
    ( plain( "/etc/passwd" ), "an absolute path" ),
    ( plain( "src/lupin_app/static/../../x" ), "with .." ),
    ( ( GOOD, b"", tarfile.SYMTYPE, "/etc/passwd" ), "not a regular file" ),
    ( ( GOOD, b"", tarfile.LNKTYPE, "src/x" ), "not a regular file" ),
    ( ( GOOD, b"", tarfile.CHRTYPE, "" ), "not a regular file" ),
    ( ( GOOD, b"", tarfile.BLKTYPE, "" ), "not a regular file" ),
    ( ( GOOD, b"", tarfile.FIFOTYPE, "" ), "not a regular file" ),
    ( ( "src/lupin_app/static", b"", tarfile.DIRTYPE, "" ), "not a regular file" ),
    ( plain( "src/tests/experiment_acceptance/test_x.py" ), "outside the client folder" ),
] )
def test_each_bad_member_is_refused_and_nothing_at_all_is_written( tmp_path, member, said ):
    refused( tar_of( plain( GOOD ), member ), tmp_path, said.replace( "..", r"\.\." ) )
    assert list( tmp_path.iterdir() ) == []


def test_a_link_already_in_the_tree_is_not_followed( tmp_path ):
    outside = tmp_path / "outside"
    outside.mkdir()
    ( tmp_path / "tree" / "src/lupin_app/static" ).mkdir( parents=True )
    ( tmp_path / "tree" / "src/lupin_app/static/dist" ).symlink_to( outside )
    refused( tar_of( plain( GOOD ) ), tmp_path / "tree", "a link already in the tree" )
    assert list( outside.iterdir() ) == []


@pytest.mark.parametrize( "limit, value, said", [ ( "MAX_BYTES", 100, "more than 100 bytes" ), ( "MAX_FILES", 1, "more than 1 files" ) ] )
def test_a_tar_over_a_limit_is_refused( tmp_path, monkeypatch, limit, value, said ):
    monkeypatch.setattr( built_files, limit, value )
    refused( tar_of( plain( GOOD ), plain( GOOD + ".map" ) ), tmp_path, said )
    assert list( tmp_path.iterdir() ) == []


def test_files_that_claim_more_than_the_limit_are_refused( tmp_path, monkeypatch ):
    """A sparse member can claim a size far past the tar's own, so the sizes are added up."""
    claimed      = tarfile.TarInfo( GOOD )
    claimed.size = 10 ** 9
    monkeypatch.setattr( built_files.tarfile.TarFile, "getmembers", lambda self : [ claimed ] )
    refused( tar_of( plain( GOOD ) ), tmp_path, "files of more than" )


def test_bytes_that_are_no_tar_are_refused( tmp_path ):
    refused( b"not a tar" * 100, tmp_path, "could not be unpacked" )
