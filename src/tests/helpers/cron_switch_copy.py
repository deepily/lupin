"""
Keep the :8000 server's scratch copy of the configuration file in step with the real file.

The E2E tests of the scheduled-jobs section flip switches in a copy of lupin-app.ini, never the real file.
A copy made before a job was renamed holds the old switch names, so the flip of a current name finds no key.
"""

import os
import re

SWITCH_LINE = re.compile( r"^cron job (\S+) enabled\s*=", re.MULTILINE )


def switch_names( text ):
    """
    Name every job whose switch a configuration text defines.

    Requires:
        - text is the contents of an INI file

    Ensures:
        - returns the set of job names from lines of the form `cron job <name> enabled = ...`
    """
    return set( SWITCH_LINE.findall( text ) )


def seed_switch_copy( real_ini, copy_ini ):
    """
    Write the real configuration file over its scratch copy when the copy is missing or stale.

    Requires:
        - real_ini is a readable file and copy_ini is a different path in a writable folder

    Ensures:
        - a missing copy is written with the real file's bytes
        - a copy that lacks a switch the real file defines is stale, and is overwritten with the real file's bytes
        - a copy that has every switch of the real file is left as it is, values included
        - returns True when it wrote the copy, False when it left it
    """
    with open( real_ini, "rb" ) as source: real = source.read()
    if os.path.exists( copy_ini ):
        with open( copy_ini, encoding="utf-8" ) as handle: held = switch_names( handle.read() )
        if switch_names( real.decode( "utf-8" ) ) <= held: return False
    with open( copy_ini, "wb" ) as target: target.write( real )
    return True
