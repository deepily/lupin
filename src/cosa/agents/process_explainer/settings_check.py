"""
The settings check: each `setting` source of a drawing against Lupin's settings file.

A `setting` source names a key and the value a drawing says it has, such as `kernel gate reader` set to `strings`.
A status like "built, switched off" rests on one. This module compares each with the settings file the server runs
on. A key the file lacks, or a value that differs, is refused. Both are text, compared after stripping blanks.

The scene file must already have passed scenes.check_scenes. Nothing here writes a file.
"""

from cosa.config.configuration_manager import ConfigurationManager

PASSED  = "passed"
REFUSED = "refused"


def read_setting_sources( data ):
    """
    List every `setting` source of a scene file, with the place that holds it.

    Requires:
        - data is a scene file that passed scenes.check_scenes

    Ensures:
        - returns ( where, key, value ) triples, elements first and then arrows, in file order
        - where is worded as scenes.py words it: "element 'a' in state 'now'" or "arrow 1 in state 'now'"
        - a place or an arrow with no `setting` adds nothing, and a setting of several keys adds one triple for each
    """
    found = []
    for name, entry in data.get( "elements", {} ).items():
        for state, place in entry.items():
            found += [ ( f"element '{name}' in state '{state}'", key, value ) for key, value in place.get( "source", {} ).get( "setting", {} ).items() ]
    for state, arrows in data.get( "arrows", {} ).items():
        for number, arrow in enumerate( arrows, start=1 ):
            found += [ ( f"arrow {number} in state '{state}'", key, value ) for key, value in arrow.get( "source", {} ).get( "setting", {} ).items() ]
    return found


def check_settings( data, config=None ):
    """
    Check every `setting` source of a scene file against the settings file.

    Requires:
        - data is a scene file that passed scenes.check_scenes
        - config is None for the process's own ConfigurationManager, or the one holding the settings to check against

    Ensures:
        - returns a dict with verdict, checked and refused
        - checked holds a ( key, value ) pair for each setting that matches, once, in file order
        - refused holds one message for each key the file lacks, and for each value that differs, naming the place that holds it
        - verdict is "refused" when anything is refused, and otherwise "passed"
        - a drawing with no setting passes and reads nothing
    """
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) if config is None else config
    report = { "verdict": PASSED, "checked": [], "refused": [] }
    for where, key, value in read_setting_sources( data ):
        if not config.exists( key ):
            report[ "refused" ].append( f"{where}: the setting '{key}' is not in the settings file" )
            continue
        now = str( config.get( key, silent=True ) ).strip()
        if now != value.strip():
            report[ "refused" ].append( f"{where}: the setting '{key}' is '{now}' in the settings file, and the drawing says '{value}'" )
        elif ( key, value ) not in report[ "checked" ]:
            report[ "checked" ].append( ( key, value ) )
    if report[ "refused" ]: report[ "verdict" ] = REFUSED
    return report
