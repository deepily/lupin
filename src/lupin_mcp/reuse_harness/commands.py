"""
The command runner the harness ports share: one command, its exit code and its output.

The health probe lives here too, beside the runner, because code outside the harness imports both.
A run's tree keeps this module and leaves the rest of the harness out (section 13.3).
"""
import subprocess
import urllib.error
import urllib.request

RUN_TIMEOUT = 300


def run_command( argv, env=None, cwd=None, timeout=RUN_TIMEOUT, stdout_only=False, split=False ):
    """
    Run one command and return its exit code and its output.

    Requires:
        - argv is a non-empty list of strings
        - stdout_only is True to read only standard output, as it was written
        - split is True to read the two streams apart; it takes precedence over stdout_only

    Ensures:
        - returns ( exit code, standard output and error joined as text ), or with stdout_only ( exit code, standard output exactly as printed )
        - with split, returns ( exit code, standard output, standard error ), both as printed
        - a command that cannot start, or runs past the timeout, is reported as exit code 127, never raised; with split the error line is on standard error, ahead of what that stream held
        - a command that ran past the timeout keeps what it printed: the output is the error line, then the partial standard output and error
    """
    try:
        done = subprocess.run( argv, capture_output=True, text=True, env=env, cwd=cwd, timeout=timeout )
    except subprocess.TimeoutExpired as error:
        out, err = ( ( part if isinstance( part, bytes ) else ( part or "" ).encode( "utf-8" ) ).decode( "utf-8", errors="replace" ) for part in ( error.stdout, error.stderr ) )
        line = f"{type( error ).__name__}: {error}\n"
        if split: return 127, out, line + err
        return 127, ( line + out + ( "" if stdout_only else err ) ).strip()
    except ( OSError, subprocess.SubprocessError ) as error:
        line = f"{type( error ).__name__}: {error}"
        return ( 127, "", line ) if split else ( 127, line )
    if split: return done.returncode, done.stdout, done.stderr
    if stdout_only: return done.returncode, done.stdout
    return done.returncode, ( done.stdout + done.stderr ).strip()


def answers_health( url, path="/health", timeout=5, opener=urllib.request.urlopen ):
    """
    Say whether GET <url><path> answers 200.

    Requires:
        - url is a base address, or the whole address when path is ""
        - opener takes ( address, timeout=seconds ) and returns a context manager holding status
    Ensures:
        - returns True for an HTTP 200; False for any other status, a refused connection or no answer within timeout seconds
    """
    try:
        with opener( f"{url}{path}", timeout=timeout ) as response: return response.status == 200
    except ( urllib.error.URLError, OSError ): return False
