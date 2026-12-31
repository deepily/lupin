"""
The hold file of a harness run on the test VM.

While any file is in the hold folder, lupin-vm.sh refuses the verbs that would change or stop the VM under a run.
Each run writes its own file, named by its run id, and removes only that one. The file names no arm.

All runs share one seat account, and a second run's cleanup would stop the first run's seats. So a second run is
refused while any file is there. A run that is killed leaves its file, and cleanup.py removes it once nothing of the run is left.
"""
import contextlib
import datetime
import os
import re

from lupin_mcp.reuse_harness import errors as err

# The folder lupin-vm.sh looks in by default.
VM_FOLDER = "/mnt/lupin-data/reuse-experiment/HOLD.d"
HOLDER    = re.compile( r"run (\S+) pid ([0-9]+) since \S+\n" )


def others( folder, run_id ):
    """Return the sorted names in the hold folder other than run_id's own."""
    return sorted( name for name in os.listdir( folder ) if name != run_id )


def holder_pid( path ):
    """
    Read the process id a run wrote in its hold file.

    Ensures:
        - returns None when the file does not hold the line a run writes for the run id it is named by
    """
    with open( path, encoding="utf-8", errors="replace" ) as f: found = HOLDER.fullmatch( f.read() )
    return int( found[ 2 ] ) if found and found[ 1 ] == os.path.basename( path ) else None


def runs_now( pid, run_id, proc="/proc" ):
    """
    Say whether process pid is still the harness of run_id.

    Ensures:
        - returns True only when the process is there and run_id is one of its arguments, because Linux gives a process id out again
        - returns False for this process itself, which may have been given the run's old id
    """
    if pid == os.getpid(): return False
    try:
        with open( os.path.join( proc, str( pid ), "cmdline" ), "rb" ) as f: return run_id.encode( "utf-8" ) in f.read().split( b"\0" )
    except ( FileNotFoundError, ProcessLookupError ):
        return False


@contextlib.contextmanager
def held( folder, run_id, keep_on_failure=False ):
    """
    Keep a hold file in folder while the block runs.

    Requires:
        - folder is the hold folder, or None for a run that holds nothing
        - run_id is a plain file name
        - keep_on_failure is True only when cleanup.py runs after this process, as harness-run arranges

    Ensures:
        - with a folder, the block runs while <folder>/<run_id> exists; it names the run, this process and the UTC start time
        - the file is removed when the block ends; a file someone already removed is not an error
        - when the block raises, a stop signal included, the file is removed too, unless keep_on_failure; it then says that the run may have left something
        - yields the path of the file, or None without a folder

    Raises:
        - HarnessError HOLD_FAILED, before the block runs, if the file cannot be written, or a file of that run id or of another run is there; another run's file is left as it is
    """
    if folder is None:
        yield None
        return
    path = os.path.join( folder, run_id )
    try:
        os.makedirs( folder, exist_ok=True )
        with open( path, "x", encoding="utf-8" ) as f:
            f.write( f"run {run_id} pid {os.getpid()} since {datetime.datetime.now( datetime.timezone.utc ).isoformat()}\n" )
    except OSError as error:
        raise err.HarnessError( err.HOLD_FAILED, f"no hold file at {path}: {error}" ) from error
    try:
        waiting = others( folder, run_id )    # looked at after writing, so of two runs that start together neither misses the other
        if waiting: raise err.HarnessError( err.HOLD_FAILED, f"another run holds {folder}: {', '.join( waiting )}" )
    except BaseException:
        _release( path )
        raise
    try:
        yield path
    except BaseException:
        if not keep_on_failure: _release( path )
        raise
    _release( path )


def _release( path ):
    """Remove a hold file, if it is still there."""
    with contextlib.suppress( FileNotFoundError ): os.remove( path )
