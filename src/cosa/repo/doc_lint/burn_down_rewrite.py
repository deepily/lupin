"""
Send one file to a Gemini model through agy for a docstring burn-down; check the reply.

The test VM's agy settings are always-proceed, so a call must start in an empty folder that is
inside no git repository. The call goes through the doc-lint model transport, which runs agy as
Lupin's text-only agent with no tools. The reply is written beside the original, never over it,
and only when it changes docstrings and nothing else.

Run `python -m cosa.repo.doc_lint.burn_down_rewrite <model> <file> <findings> <out> <rules>`.
"""

import os
import re
import sys

from cosa.repo.doc_lint import model_transport
from cosa.repo.doc_lint.burn_down import comments_of
from cosa.repo.doc_lint.docs_only_diff import python_difference
from cosa.repo.labelling.run_check_child import refuse_repository

DEFAULT_AGY_BIN = "~/.local/bin/agy"
TIMEOUT_SECONDS = 600
FENCED_PYTHON   = re.compile( r"```(?:python)?\n(.*)\n```", re.S )


def folder_refusal( folder="." ):
    """
    Say why a folder may not start an agy call, or None when it may.

    Requires:
        - folder is a path to an existing directory

    Ensures:
        - returns None only for an empty folder inside no git repository
        - otherwise returns the refusal text, naming the folder
    """
    refusal = f"REFUSED, run from an empty throwaway folder outside any repository, not {os.path.abspath( folder )}"
    if os.listdir( folder ): return refusal
    try:
        refuse_repository( folder )
    except RuntimeError:
        return refusal

    return None


def reply_code( reply ):
    """
    Take the Python source out of a model reply.

    Requires:
        - reply is the model's text

    Ensures:
        - returns the content of the reply's fenced block, ending in a newline
        - returns the whole reply when it has no fenced block
    """
    fence = FENCED_PYTHON.search( reply )

    return fence.group( 1 ) + "\n" if fence else reply


def refusal_for( source, new ):
    """
    Say why a rewrite may not replace a file, or None when it may.

    Requires:
        - source and new are Python text that tokenizes

    Ensures:
        - returns None only when the code is identical once docstrings are stripped and every comment is unchanged
        - otherwise returns the refusal text
    """
    difference = python_difference( source, new )
    if difference is not None: return f"REFUSED, the reply changes code: {difference}"
    if comments_of( source ) != comments_of( new ): return "REFUSED, the reply changes a comment"

    return None


def rewrite_one( argv, out=None, complete=None, configure=None ):
    """
    Rewrite one file's docstrings with a model; write the reply to a new file when safe.

    Requires:
        - argv is [ model, file, findings_path, out_path, rules_path ]
        - the working folder is empty and outside every repository
        - `AGY_BIN` names the agy binary, else the default under the home folder is used

    Ensures:
        - writes the rewrite to out_path only; the original file is never written
        - prints the written path and the agy token usage, and returns 0
        - returns 1 and prints the refusal when the folder is unsafe or the reply changes code or a comment
        - complete and configure default to the doc-lint transport's complete_sync and configure_agy
    """
    out       = sys.stdout if out is None else out
    complete  = model_transport.complete_sync if complete is None else complete
    configure = model_transport.configure_agy if configure is None else configure

    refusal = folder_refusal()
    if refusal is not None:
        print( refusal, file=out )
        return 1

    model, path, findings_path, out_path, rules_path = argv[ :5 ]
    source = open( path ).read()
    prompt = f"FINDINGS FOR THIS FILE:\n{open( findings_path ).read()}\n\nFILE {path}:\n{source}"

    configure( os.environ.get( "AGY_BIN", os.path.expanduser( DEFAULT_AGY_BIN ) ) )
    new     = reply_code( complete( model, open( rules_path ).read(), prompt, timeout_seconds=TIMEOUT_SECONDS ) )
    refusal = refusal_for( source, new )
    if refusal is not None:
        print( refusal, file=out )
        return 1

    with open( out_path, "w" ) as handle: handle.write( new )
    print( f"wrote {out_path}; usage {model_transport.agy_usage_summary()}", file=out )

    return 0


if __name__ == "__main__":
    sys.exit( rewrite_one( sys.argv[ 1: ] ) )
