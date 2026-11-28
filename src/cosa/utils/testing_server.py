"""
Say whether this process is the testing server's own container.

The test guards refuse port 7999 because on a developer host that is the dev server.
Inside the testing container the testing server itself listens there, so a port number alone cannot tell them apart.
A test guard that must tell the two apart asks here, so two guards cannot drift.
"""
import os


def in_testing_server( environ=None, container_marker="/.dockerenv" ):
    """
    Say whether this process runs inside the testing server's container.

    Requires:
        - environ is a mapping of environment variables, or None for this process's own

    Ensures:
        - True only when the container marker file exists, LUPIN_ENV is testing and the config block is exactly Lupin:+Testing
        - False on a host, even when its shell exports both testing settings
        - read at call time
    """
    if environ is None: environ = os.environ
    return os.path.exists( container_marker ) \
        and environ.get( "LUPIN_ENV", "" ).lower() == "testing" \
        and "config_block_id=Lupin:+Testing" in environ.get( "LUPIN_CONFIG_MGR_CLI_ARGS", "" ).split()
