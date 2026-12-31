"""
The MCP config a run's sessions start with: the cosa-voice server, the same for both arms.

The arms differ only in their deny rules. So each arm gets this one file through --mcp-config, and the deny rules take the
reuse surfaces away from the arm without them. The server is the harness's own checkout, never the run's tree, so a session
cannot change the tools it is measured with. It answers for the run's tree, which is the working directory it starts in.
The file holds no secret. The model key reaches the server through the session's environment.
When LUPIN_JEV_URL is set, the file also gives the server that address, and a dummy word as its Jev key.
The key proxy at that address holds the real one.
"""
import json
import os
import sys

from cosa.repo.doc_lint import jev_transport
from lupin_mcp import reuse_tools
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness.built_files import CLIENT_ROOT

FILE_NAME       = "mcp.json"
SERVER_NAME     = "cosa-voice"
# Without both, every reuse lookup of a session is refused as unledgered, so the with arm would hold tools that never answer.
REQUIRED        = ( "LUPIN_REUSE_JEV_PACK_SIZE", "LUPIN_REUSE_JEV_TOKEN_CEILING" )
OPTIONAL        = ( "LUPIN_APP_SERVER_URL", jev_transport.URL_VARIABLE )
DUMMY_JEV_KEY   = "held-by-the-proxy"     # the client refuses an empty key variable; this word opens nothing
# The settings block is a setting, under the name install-voice and the plugin's server already read, so the VM can pass its own.
BLOCK_VARIABLE       = "LUPIN_MCP_CONFIG_BLOCK"
DEFAULT_CONFIG_BLOCK = "Lupin:+Development"
CONFIG_MGR_ARGS      = "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id={block}"


def write_config( repo_root, out_dir, environ=None ):
    """
    Write the MCP config of a run's sessions and return its path.

    Requires:
        - repo_root is the harness's checkout, which holds .venv and the server file
        - environ, when given, is the operator's environment; the default is os.environ

    Ensures:
        - out_dir exists and holds FILE_NAME, which names one server, SERVER_NAME, run from repo_root
        - the server's variables are its roots, its config block, every required lookup variable and each optional one that is set
        - the server's lookups are limited to the client folder, CLIENT_ROOT, which also turns the similar-code search off
        - the server's records and spend ledger stay inside the run's own tree
        - the file is replaced whole, so two runs writing at once leave one complete file
        - with the Jev address set, the server's key variable is DUMMY_JEV_KEY; the operator's own key is never written
        - the config block is BLOCK_VARIABLE, or DEFAULT_CONFIG_BLOCK when that is unset or empty

    Raises:
        - HarnessError BAD_SPEC naming each required lookup variable that is unset or empty; nothing is written
    """
    environ = os.environ if environ is None else environ
    missing = [ name for name in REQUIRED if not environ.get( name ) ]
    if missing: raise err.HarnessError( err.BAD_SPEC, f"set {' and '.join( missing )} as the registered cosa-voice server does, or pass --mcp-config" )
    root      = os.path.abspath( repo_root )
    variables = { "LUPIN_ROOT" : root, "PYTHONPATH" : os.path.join( root, "src" ), "LUPIN_CONFIG_MGR_CLI_ARGS" : CONFIG_MGR_ARGS.format( block=environ.get( BLOCK_VARIABLE ) or DEFAULT_CONFIG_BLOCK ) }
    variables[ reuse_tools.ONLY_FOLDER_VARIABLE ] = CLIENT_ROOT      # a run's lookups read only the code the run builds
    variables[ reuse_tools.RUN_RECORDS_VARIABLE ] = "1"              # its records and spend ledger stay with its own tree
    variables.update( { name : environ[ name ] for name in REQUIRED + OPTIONAL if environ.get( name ) } )
    if environ.get( jev_transport.URL_VARIABLE ): variables[ jev_transport.KEY_VARIABLE ] = DUMMY_JEV_KEY
    server    = { "type" : "stdio", "command" : os.path.join( root, ".venv", "bin", "python" ),
                  "args" : [ os.path.join( root, "src", "lupin_mcp", "cosa_voice_mcp.py" ) ], "env" : variables }
    os.makedirs( out_dir, exist_ok=True )
    path      = os.path.join( os.path.abspath( out_dir ), FILE_NAME )
    part      = f"{path}.{os.getpid()}"
    with open( part, "w", encoding="utf-8" ) as f: json.dump( { "mcpServers" : { SERVER_NAME : server } }, f, indent=2, sort_keys=True )
    os.replace( part, path )
    return path


def main( argv=None, environ=None, out=None, errors=None ):
    """
    Write the config for a checkout and a folder from the command line; print its path.

    Requires:
        - argv is the checkout, then the folder to write into

    Ensures:
        - returns 0 after printing the path write_config returned
        - returns 2, printing the reason, for a wrong argument count or a missing lookup variable; nothing is written
    """
    argv   = sys.argv[ 1: ] if argv is None else argv
    out    = sys.stdout if out is None else out
    errors = sys.stderr if errors is None else errors
    if len( argv ) != 2:
        print( "usage: python -m lupin_mcp.reuse_harness.mcp_config <checkout> <folder to write mcp.json into>", file=errors )
        return 2
    try: path = write_config( argv[ 0 ], argv[ 1 ], environ )
    except err.HarnessError as error:
        print( str( error ), file=errors )
        return 2
    print( path, file=out )
    return 0


if __name__ == "__main__":  # pragma: no cover -- the module entry point; main is covered whole
    sys.exit( main() )
