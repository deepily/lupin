"""
The one answer to "which main checkout owns this path?" for code outside the hook library.

A linked worktree shares the .git directory of its main checkout, so the owner is the parent of
`git rev-parse --git-common-dir`. The hook library calls it too: hook_common already imports cosa.utils, and this module reads only the standard library.
"""
import os
import subprocess
from pathlib import Path


def run_git( argv, cwd=None, timeout=10, env=None, encoding=None, errors=None ):
    """
    Run one git command and capture its text output.

    Requires:
        - argv is a non-empty list whose first element is "git"
        - env is None or a dict of variables laid over the inherited environment
        - encoding and errors are None (the locale default, strict) or the names subprocess.run accepts

    Ensures:
        - returns the CompletedProcess; a non-zero exit does not raise
        - errors="replace" reads a byte that is not valid text as the replacement character
        - an empty or None env inherits the environment unchanged
        - raises only on timeout or an OS error, as subprocess.run does
    """
    return subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True, timeout=timeout,
        encoding=encoding, errors=errors,
        env=( { **os.environ, **env } if env else None ),
    )


def git_in( repo, *args ):
    """
    Run one git command in repo and return ( exit code, stdout ).

    Ensures:
        - git may take as long as it needs
        - a non-zero exit does not raise; the caller decides what it means
    """
    done = run_git( [ "git", "-C", str( repo ), *args ], timeout=None )
    return done.returncode, done.stdout


def main_checkout_of( path, run=None, timeout=10 ) -> str | None:
    """
    Name the main checkout that owns path, or the path itself when it is one.

    Requires:
        - path is a path-like or string
        - run is None or a callable taking ( argv, cwd=, timeout= ) and returning an object with returncode and stdout
        - timeout is the seconds git may take

    Ensures:
        - returns the parent of the absolute git common dir, as text
        - returns None when git cannot run, times out, exits non-zero or prints nothing
        - returns None when an injected run raises anything, because it then cannot say either
        - never raises
    """
    try:
        proc = ( run or run_git )( [ "git", "rev-parse", "--path-format=absolute", "--git-common-dir" ], cwd=str( path ), timeout=timeout )
    except Exception:
        # any failure of the (possibly injected) runner means git cannot say; the callers hold their own fallbacks
        return None
    common = ( proc.stdout or "" ).strip()
    if proc.returncode != 0 or not common: return None
    return str( Path( common ).parent )
