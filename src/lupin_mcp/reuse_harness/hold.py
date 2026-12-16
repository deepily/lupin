"""
The hold file of a harness run on the test VM.

While any file is in the hold folder, lupin-vm.sh refuses the verbs that would change or stop the VM under a run.
Each run writes its own file, named by its run id, and removes only that one. A run that is killed leaves its file,
and a person removes it. The file names no arm.
"""
import contextlib
import datetime
import os

from lupin_mcp.reuse_harness import errors as err

# The folder lupin-vm.sh looks in by default.
VM_FOLDER = "/mnt/lupin-data/reuse-experiment/HOLD.d"


@contextlib.contextmanager
def held( folder, run_id ):
    """
    Keep a hold file in folder while the block runs.

    Requires:
        - folder is the hold folder, or None for a run that holds nothing
        - run_id is a plain file name

    Ensures:
        - with a folder, the block runs while <folder>/<run_id> exists; it names the run, this process and the UTC start time
        - the file is removed when the block ends, also when it raises; a file someone already removed is not an error
        - yields the path of the file, or None without a folder

    Raises:
        - HarnessError HOLD_FAILED, before the block runs, if the file cannot be written or a file of that run id is there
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
        yield path
    finally:
        with contextlib.suppress( FileNotFoundError ): os.remove( path )
