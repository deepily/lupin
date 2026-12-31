"""
Fail a pytest run that changes the repository's git hooks folder.

Every worktree shares the main checkout's hooks folder.
A test can run git in the real tree instead of its temporary one and copy a hook there.
Every later checkout then runs that hook.
The guard compares the folder before and after the run. It does not stop the write.
"""
import os
import stat
import subprocess

PLUGIN_NAME = "lupin-shared-hooks-guard"
PREFIX      = "[hooks-guard]"


def find_hooks_dirs( start ):
    """
    Name the hooks folders of the repository holding a folder.

    Requires:
        - start is a folder

    Ensures:
        - returns a sorted list of absolute paths: the common git folder's hooks, and the folder core.hooksPath names when it differs
        - returns an empty list when start is in no repository or git cannot be run
        - GIT_ variables are dropped first, so a run started by a git hook still reads the repository of start
    """
    env = { key : value for key, value in os.environ.items() if not key.startswith( "GIT_" ) }
    try:
        done = subprocess.run( [ "git", "-C", str( start ), "rev-parse", "--git-common-dir", "--git-path", "hooks" ], env=env, capture_output=True, text=True, check=True )
    except ( OSError, subprocess.CalledProcessError ):
        return []
    common, configured = done.stdout.splitlines()
    return sorted( { os.path.realpath( os.path.join( str( start ), common, "hooks" ) ), os.path.realpath( os.path.join( str( start ), configured ) ) } )


def take_snapshot( folders ):
    """
    Record what each file in some folders is.

    Requires:
        - folders is a list of paths

    Ensures:
        - returns { path : ( mode, size, mtime_ns, link target or None ) } for each entry, without following links
        - a folder that is not there contributes nothing
    """
    seen = {}
    for folder in folders:
        if not os.path.isdir( folder ): continue
        for name in os.listdir( folder ):
            path = os.path.join( folder, name )
            info = os.lstat( path )
            link = os.readlink( path ) if stat.S_ISLNK( info.st_mode ) else None
            seen[ path ] = ( info.st_mode, info.st_size, info.st_mtime_ns, link )
    return seen


def list_changes( before, after ):
    """
    Name what differs between two snapshots.

    Requires:
        - before and after are results of take_snapshot

    Ensures:
        - returns sorted "new <path>", "changed <path>" and "removed <path>" strings; empty when nothing differs
    """
    new     = [ f"new {path}" for path in after if path not in before ]
    changed = [ f"changed {path}" for path in after if path in before and after[ path ] != before[ path ] ]
    removed = [ f"removed {path}" for path in before if path not in after ]
    return sorted( new + changed + removed )


class SharedHooksGuard:
    """A pytest plugin that holds the hooks folders as they were when the run started."""

    def __init__( self, start ):
        """
        Take the first snapshot.

        Requires:
            - start is a folder inside the repository to watch

        Ensures:
            - folders and before hold the hooks folders and their contents now; no change is recorded yet
        """
        self.folders = find_hooks_dirs( start )
        self.before  = take_snapshot( self.folders )
        self.changes = []

    def pytest_sessionfinish( self, session ):
        """
        Compare the folders with the first snapshot and fail the run on a difference.

        Ensures:
            - changes holds list_changes of the two snapshots
            - session.exitstatus becomes 1 when there are changes and it was 0 or 5; another failing status is kept
        """
        self.changes = list_changes( self.before, take_snapshot( self.folders ) )
        if self.changes and session.exitstatus in ( 0, 5 ): session.exitstatus = 1

    def pytest_terminal_summary( self, terminalreporter ):
        """Say what was watched and what differs, including when nothing does."""
        if not self.folders:
            terminalreporter.write_line( f"{PREFIX} NOT WATCHING: no git repository found, so this run proves nothing about hooks" )
            return
        if not self.changes:
            terminalreporter.write_line( f"{PREFIX} unchanged: {', '.join( self.folders )}" )
            return
        terminalreporter.write_line( f"{PREFIX} FAILED: the git hooks folder changed during this run. A test, or another process on this repository, wrote there." )
        for change in self.changes: terminalreporter.write_line( f"{PREFIX}   {change}" )


def install_guard( pluginmanager, start ):
    """
    Register the guard once for a pytest run.

    Requires:
        - pluginmanager is pytest's plugin manager and start a folder inside the repository

    Ensures:
        - a SharedHooksGuard is registered under PLUGIN_NAME, and a second call changes nothing
    """
    if pluginmanager.has_plugin( PLUGIN_NAME ): return
    pluginmanager.register( SharedHooksGuard( start ), PLUGIN_NAME )
