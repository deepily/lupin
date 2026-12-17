"""
Unpack the tar of built client files that comes from the seat account.

The tar is made of seat code's output, so every member is checked before any is written.
"""
import io
import os
import tarfile
from pathlib import Path, PurePosixPath

from lupin_mcp.reuse_harness import errors as err

MAX_BYTES   = 64 * 1024 * 1024
MAX_FILES   = 5000
CLIENT_ROOT = "src/lupin_app/static"


def refuse( why ):
    """Raise the harness's error for a built-files tar."""
    raise err.HarnessError( err.TESTS_TAMPERED, f"the built files were not unpacked: {why}" )


def check_member( member, tree ):
    """
    Return where one member goes, under the tree.

    Raises:
        - HarnessError TESTS_TAMPERED for an absolute path, a ".." part, anything but a regular file, a path outside the
          client folder, or a folder on the way that is a link
    """
    name = PurePosixPath( member.name )
    if name.is_absolute(): refuse( f"an absolute path: {member.name}" )
    if ".." in name.parts: refuse( f"a path with ..: {member.name}" )
    if not member.isreg(): refuse( f"not a regular file (a link or a device): {member.name}" )
    if not member.name.startswith( CLIENT_ROOT + "/" ): refuse( f"outside the client folder: {member.name}" )
    target = tree
    for part in name.parts:
        target = target / part
        if target.is_symlink(): refuse( f"a link already in the tree: {member.name}" )
    return target


def unpack_built( data, tree ):
    """
    Write the built files of a tar under a fresh test tree.

    Requires:
        - data is the bytes of the tar; tree is a fresh copy the harness made

    Ensures:
        - nothing is written unless every member passes check_member and the sizes are within MAX_BYTES and MAX_FILES
        - each file is made with mode 0644, whatever the tar says
        - returns the names written, in the tar's order

    Raises:
        - HarnessError TESTS_TAMPERED for a tar that is too big, cannot be read, or holds a refused member
    """
    if len( data ) > MAX_BYTES: refuse( f"more than {MAX_BYTES} bytes" )
    try:
        with tarfile.open( fileobj=io.BytesIO( data ), mode="r:" ) as tar:
            members = tar.getmembers()
            if len( members ) > MAX_FILES: refuse( f"more than {MAX_FILES} files" )
            if sum( member.size for member in members ) > MAX_BYTES: refuse( f"files of more than {MAX_BYTES} bytes" )
            checked = [ ( member, check_member( member, Path( tree ) ) ) for member in members ]
            for member, target in checked:
                target.parent.mkdir( parents=True, exist_ok=True )
                with open( target, "wb" ) as f: f.write( tar.extractfile( member ).read() )
                os.chmod( target, 0o644 )
    except ( tarfile.TarError, OSError ) as error:
        refuse( f"the tar could not be unpacked: {error}" )
    return [ member.name for member in members ]
