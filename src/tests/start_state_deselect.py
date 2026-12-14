"""
Leave out the unit tests listed in a starting tree's list file.

A run of the build task starts from a tree with parts removed, and the tests of those parts are listed in one file.
"""
import pathlib

ROOT_TOKEN = "<ROOT>"


def leave_out( config, items, list_file ):
    """
    Deselect the collected tests a list file names.

    Requires:
        - config and items are what pytest_collection_modifyitems is given
        - each line of the file is a node id, with "<ROOT>" where the id holds the tree's path

    Ensures:
        - with no file, or no listed test collected, nothing changes
        - the listed items leave the run and are reported as deselected
    """
    listed = pathlib.Path( list_file )
    if not listed.is_file(): return
    names = set( listed.read_text( encoding="utf-8" ).splitlines() )
    left  = [ item for item in items if item.nodeid.replace( str( config.rootpath ), ROOT_TOKEN ) in names ]
    if not left: return
    config.hook.pytest_deselected( items=left )
    items[ : ] = [ item for item in items if item not in left ]
