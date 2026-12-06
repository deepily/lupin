"""
Stop a subprocess together with every process it started.

A subprocess started with `start_new_session=True` leads its own process group. Signalling the group
reaches the grandchildren too: a shell script's children, or the gcloud child of a tunnel script. A
plain `terminate()` signals only the direct child, and a grandchild that holds an inherited pipe or a
port outlives it.

The test-suite job, the VM ticket copier and the PEFT trainer's vLLM server all stop a group this way.
"""
import os
import signal
import subprocess

DEFAULT_GRACE_SECONDS = 10


def stop_process_group( process, grace_seconds=DEFAULT_GRACE_SECONDS, killpg=None, getpgid=None ):
    """
    Stop a subprocess and every process in its group, without ever raising.

    Requires:
        - process is a Popen started with start_new_session=True, or an object with its pid, wait, terminate and kill
        - killpg and getpgid are os.killpg and os.getpgid stand-ins, or None to look those up when called

    Ensures:
        - sends SIGTERM to the group and waits up to grace_seconds for the process to exit
        - a process still running then gets SIGKILL to the group and one more wait of up to grace_seconds
        - when the group cannot be signalled, because it is gone, not permitted or the platform has no
          process groups, the signal goes to the process alone through terminate or kill
        - a process that has already exited, or that outlives the second wait, is not an error

    Raises:
        - nothing: the callers stop a group while already handling a failure, and a second error would hide the first
    """
    def signal_group( sig ):
        """Ensures: signals the group, or the process alone when the group cannot be signalled."""
        try:
            group = ( getpgid or os.getpgid )( process.pid )
            ( killpg or os.killpg )( group, sig )
        except ( OSError, AttributeError ):
            try: process.kill() if sig == signal.SIGKILL else process.terminate()
            except OSError: pass

    signal_group( signal.SIGTERM )
    try:
        process.wait( timeout=grace_seconds )
        return
    except subprocess.TimeoutExpired:
        pass
    signal_group( signal.SIGKILL )
    try: process.wait( timeout=grace_seconds )
    except subprocess.TimeoutExpired: pass
