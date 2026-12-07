"""
Turn a model setting into the Claude model id to call.

A model setting in lupin-app.ini holds either a tier name or a full model id. A tier name is one of
haiku, sonnet, opus or fable, and the key `model tier <name>` holds that tier's current model id.
Moving a tier to a newer model is then a one-line INI edit. A full id is passed through unchanged,
for the few roles that must stay on one model.
"""

import contextlib
import sys

TIER_NAMES = ( "haiku", "sonnet", "opus", "fable" )


def _process_config_mgr():
    """
    Build the process's own ConfigurationManager.

    Ensures:
        - returns a ConfigurationManager for LUPIN_CONFIG_MGR_CLI_ARGS
        - its start-up banner goes to stderr, never stdout
    """
    from cosa.config.configuration_manager import ConfigurationManager
    with contextlib.redirect_stdout( sys.stderr ):
        return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def tier_model_id( tier, config_mgr=None ):
    """
    Read the model id one tier currently stands for.

    Requires:
        - tier is one of TIER_NAMES, in any case and with any surrounding space
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - returns the value of the INI key `model tier <tier>`, read when called

    Raises:
        - ValueError naming the tier when it is not one of TIER_NAMES
        - MissingConfigKeyError when the tier's key is absent or blank
    """
    name = tier.strip().lower()
    if name not in TIER_NAMES: raise ValueError( f"unknown model tier '{tier}'; expected one of {', '.join( TIER_NAMES )}" )
    if config_mgr is None: config_mgr = _process_config_mgr()
    return config_mgr.get_required( f"model tier {name}", silent=True ).strip()


def resolve_model( value, config_mgr=None ):
    """
    Turn one model setting into the model id to call.

    Requires:
        - value is the string a model key holds: a tier name or a full model id
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - a tier name (haiku, sonnet, opus or fable, in any case) returns that tier's model id
        - any other value returns itself with surrounding space removed, and reads no INI key
        - the INI is read only for a tier name, so a full id needs no configuration manager

    Raises:
        - ValueError when value is blank or not a string
        - MissingConfigKeyError when value names a tier whose key is absent or blank
    """
    if not isinstance( value, str ) or not value.strip(): raise ValueError( f"a model setting must be a non-blank string, got {value!r}" )
    name = value.strip()
    if name.lower() in TIER_NAMES: return tier_model_id( name, config_mgr )
    return name


def quick_smoke_test():
    """
    Resolve each tier and one full id against the process's own configuration.

    Ensures:
        - prints one ✓ or ✗ line per check and returns True when every check passed
    """
    import cosa.utils.util as du
    du.print_banner( "model_spec smoke test", prepend_nl=True )
    config_mgr = _process_config_mgr()
    passed     = True
    for tier in TIER_NAMES:
        model_id = resolve_model( tier, config_mgr )
        ok       = model_id.startswith( f"claude-{tier}-" )
        passed   = passed and ok
        print( f"{'✓' if ok else '✗'} {tier} → {model_id}" )
    ok     = resolve_model( " claude-opus-4-8 ", config_mgr ) == "claude-opus-4-8"  # model-literal: a full id passes through
    passed = passed and ok
    print( f"{'✓' if ok else '✗'} a full id passes through unchanged" )
    return passed


if __name__ == "__main__":
    quick_smoke_test()
