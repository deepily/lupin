"""
Load a config dataclass from ConfigurationManager INI keys.

BugFixExpediterConfig, SweTeamConfig, TestFixExpediterConfig and ResearchConfig each map their
fields to INI keys and coerce by the field's type; this is the one loop they share.
"""

import contextlib
import functools
import math
import sys
from dataclasses import field, fields


def required_model_id( key, config_mgr=None ):
    """
    Read the Claude model id one agent config sends its prompts to, from lupin-app.ini.

    Requires:
        - key is an INI key that holds a model id
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - returns the model id the key names, read when called, so an INI edit needs no code change
        - a key holding a tier name (haiku, sonnet, opus, fable) returns that tier's id from `model tier <name>`
        - a key holding a full model id returns it unchanged
        - there is no default in code: the INI file is the only place a model id is set
        - building the process's own manager writes its start-up banner to stderr, never stdout

    Raises:
        - MissingConfigKeyError naming the key, the block and the file when the key, or its tier's key, is absent or blank
    """
    from cosa.config.configuration_manager import ConfigurationManager
    from cosa.utils.model_spec import resolve_model
    if config_mgr is None:
        with contextlib.redirect_stdout( sys.stderr ): config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return resolve_model( config_mgr.get_required( key, silent=True ), config_mgr )


def required_positive_int( key, config_mgr=None ):
    """
    Read one INI key that must hold a positive integer, with no default in code.

    Requires:
        - key is an INI key that holds a count
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - returns the value of the key as an int of at least 1, read when called
        - building the process's own manager writes its start-up banner to stderr, never stdout

    Raises:
        - MissingConfigKeyError naming the key, the block and the file when the key is absent or blank
        - ValueError naming the key when the value is below 1
    """
    from cosa.config.configuration_manager import ConfigurationManager
    if config_mgr is None:
        with contextlib.redirect_stdout( sys.stderr ): config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    value = config_mgr.get_required( key, return_type="int" )
    if value < 1: raise ValueError( f"'{key}' must be a positive integer, got {value}" )
    return value


def required_text( key, config_mgr=None ):
    """
    Read one INI key that must hold text, with no default in code.

    Requires:
        - key is an INI key that holds a string
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - returns the value of the key, read when called
        - building the process's own manager writes its start-up banner to stderr, never stdout

    Raises:
        - MissingConfigKeyError naming the key, the block and the file when the key is absent or blank
    """
    from cosa.config.configuration_manager import ConfigurationManager
    if config_mgr is None:
        with contextlib.redirect_stdout( sys.stderr ): config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return config_mgr.get_required( key, silent=True )


def required_non_negative_float( key, config_mgr=None ):
    """
    Read one INI key that must hold a length in seconds of at least 0, with no default.

    Requires:
        - key is an INI key that holds a length in seconds
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - returns the value of the key as a finite float of at least 0, read when called, so an INI edit needs no code change
        - building the process's own manager writes its start-up banner to stderr, never stdout

    Raises:
        - MissingConfigKeyError naming the key, the block and the file when the key is absent or blank
        - ValueError naming the key when the value is below 0 or not finite
    """
    from cosa.config.configuration_manager import ConfigurationManager
    if config_mgr is None:
        with contextlib.redirect_stdout( sys.stderr ): config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    value = config_mgr.get_required( key, return_type="float" )
    if not math.isfinite( value ) or value < 0: raise ValueError( f"'{key}' must be a number of seconds of at least 0, got {value}" )
    return value


def model_field( key ):
    """
    Declare a dataclass field whose model id is read from an INI key at construction.

    Requires:
        - key is an INI key that holds a model id

    Ensures:
        - returns a dataclass field with no default value in code
        - a constructor call that omits the field reads `key` through required_model_id, and refuses a missing key
        - a constructor call that passes the field uses the value it passes
    """
    return field( default_factory=functools.partial( required_model_id, key ) )


def load_kwargs_from_ini( cls, config_mgr, key_map, debug=False, label=None, silent=False ):
    """
    Read one INI value per mapped field of a config dataclass, as constructor kwargs.

    Requires:
        - cls is a dataclass whose mapped fields have defaults, or are model_field fields, which have none
        - config_mgr is a ConfigurationManager
        - key_map maps field names of cls to INI key names
        - label is the name shown in debug lines; it defaults to cls.__name__
        - silent=True is passed to every config_mgr.get call, so the manager prints no banner for a key the INI lacks; with silent=False the argument is left out

    Ensures:
        - returns { field_name: value } with one entry per key_map entry
        - each value is config_mgr.get( ini_key, default=<field default>, return_type=... ),
          where return_type is "boolean" for bool, "int" for int, "float" for float and
          "string" for anything else (a string annotation such as "bool" counts too)
        - a field absent from the INI takes its dataclass default
        - a model_field field is read with config_mgr.get_required( ini_key ), so a missing or blank key raises MissingConfigKeyError,
          and a tier name it holds is turned into that tier's model id by resolve_model
        - with debug, prints one line per field naming the INI key

    Raises:
        - KeyError if a key_map name is not a field of cls
    """
    label     = cls.__name__ if label is None else label
    get_extra = { "silent": True } if silent else {}
    kwargs    = {}
    dc_fields = { f.name: f for f in fields( cls ) }

    for field_name, ini_key in key_map.items():
        dc_field   = dc_fields[ field_name ]
        default    = dc_field.default
        field_type = dc_field.type

        if field_type == "bool" or field_type is bool:
            return_type = "boolean"
        elif field_type == "int" or field_type is int:
            return_type = "int"
        elif field_type == "float" or field_type is float:
            return_type = "float"
        else:
            return_type = "string"

        if isinstance( dc_field.default_factory, functools.partial ) and dc_field.default_factory.func is required_model_id:
            from cosa.utils.model_spec import resolve_model
            value = resolve_model( config_mgr.get_required( ini_key, return_type=return_type, **get_extra ), config_mgr )
        else:
            value = config_mgr.get( ini_key, default=default, return_type=return_type, **get_extra )
        kwargs[ field_name ] = value

        if debug: print( f"  [{label}] {field_name} = {value} (from INI: {ini_key})" )

    return kwargs


def load_dataclass_from_ini( cls, config_mgr, key_map, debug=False, label=None, silent=False ):
    """
    Build a config dataclass from INI values, one key per mapped field.

    Requires:
        - the same as load_kwargs_from_ini

    Ensures:
        - returns cls( **load_kwargs_from_ini( ... ) )
    """
    return cls( **load_kwargs_from_ini( cls, config_mgr, key_map, debug=debug, label=label, silent=silent ) )
