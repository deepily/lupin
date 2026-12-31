#!/usr/bin/env python3
"""
Compose-drift probe for bounce-dev-server.sh.

`docker restart` reuses a container, so a tmpfs, bind mount or environment value changed
in docker-compose.yml never reaches it. Only a recreate applies those. A dev container
that is only ever restarted keeps its old tmpfs, which can break features such as the
MP3 upload.

This probe asks the container which compose file and service built it, using its own
com.docker.compose.* labels. It renders that service with `docker compose config`.
It then compares three things against `docker inspect`.

    tmpfs        every compose tmpfs path, with its options.
    mounts       every compose volume: type, source, target, read-only.
    environment  every compose environment key and value. The container may carry more,
                 from its image; only compose's own keys are compared.

It prints the drifted field names only. Environment values are never printed, because
compose carries secrets there.

Exit codes, read by bounce-dev-server.sh:

    0  — no drift: a restart applies everything compose asks for.
   10  — drift in tmpfs or mounts only: the script recreates instead of restarting.
   11  — drift that includes an environment key: the script restarts, names the keys and
         prints the recreate command for a person to run. Compose reads `${VAR}` from the
         caller's shell, so the "drift" may be the caller's own export.
         An automatic recreate would bake it into the server.
   20  — unknown: docker or compose could not answer, or the output was malformed.
         The script fails open and restarts as before. A broken probe must never block
         recovery of a wedged server.

Usage:
    compose_drift_probe.py <container>
"""
import json
import os
import subprocess
import sys

EXIT_NO_DRIFT  = 0
EXIT_DRIFT     = 10
EXIT_ENV_DRIFT = 11
EXIT_UNKNOWN   = 20

# NB-1 (María's review, 2026-09-15): compose interpolates ${VAR} from the CALLER's shell, so
# an environment "drift" may be nothing more than a variable the bouncing seat happened to
# export. An automatic recreate would bake that value into the server. So environment drift
# is reported and never auto-applied; tmpfs and mount drift, which no shell variable can
# cause, still are.
ENV_FIELD_PREFIX = "env "

LABEL_CONFIG_FILES = "com.docker.compose.project.config_files"
LABEL_SERVICE      = "com.docker.compose.service"
LABEL_WORKING_DIR  = "com.docker.compose.project.working_dir"
LABEL_PROJECT      = "com.docker.compose.project"
LABEL_ENV_FILES    = "com.docker.compose.project.environment_file"

RECREATE_ARG_PREFIX = "RECREATE_ARG="

# Exported for each blank key on the second render; see shell_pass_through_keys.
PASS_THROUGH_MARKER = "LUPIN_DRIFT_PROBE_MARKER_"


def compose_tmpfs( service ):
    """
    Normalize compose's tmpfs entries to { path: options }.

    Requires:
        - service is one rendered compose service dict

    Ensures:
        - returns {} when the service declares no tmpfs
        - accepts compose's string or list form; "path" alone maps to ""
    """
    raw = service.get( "tmpfs" ) or [ ]
    if isinstance( raw, str ): raw = [ raw ]
    entries = { }
    for entry in raw:
        path, _, options = entry.partition( ":" )
        entries[ path ] = options
    return entries


def compose_mounts( service, volume_names, secret_files=None ):
    """
    Normalize compose's long-form volumes to a set of ( type, source, target, read_only ).

    Requires:
        - service is one rendered compose service dict (`docker compose config` always
          emits the long form)
        - volume_names maps a compose volume key to its rendered top-level `name`
        - secret_files maps a compose secret key to its host file, or is None

    Ensures:
        - a file-backed compose secret is a read-only bind mount at /run/secrets/<target>.
          Compose lists it under the service's `secrets:`, never under `volumes:`, so before
          this the container's own secret mounts read as drift on every container that has one
        - read_only defaults to False, as compose does
        - a tmpfs mount has no source: compose omits it, docker reports an empty string. Both read as
          "", so a tmpfs mount never reads as drift on that difference alone
        - a named volume's source is the name docker actually created. The service says
          "claude-creds-dev"; docker calls it "lupin_claude-creds-dev", with the project
          prefix. Comparing the short name, as was done before this mapping, reported drift on
          every container.
    """
    mounts = set()
    for v in service.get( "volumes" ) or [ ]:
        source = v.get( "source" )
        if v[ "type" ] == "volume": source = volume_names.get( source, source )
        if v[ "type" ] == "tmpfs":  source = ""
        mounts.add( ( v[ "type" ], source, v[ "target" ], bool( v.get( "read_only", False ) ) ) )
    for secret in service.get( "secrets" ) or [ ]:
        host_file = ( secret_files or { } ).get( secret[ "source" ] )
        if host_file is None: continue
        target = secret.get( "target" ) or secret[ "source" ]
        if not target.startswith( "/" ): target = "/run/secrets/" + target
        mounts.add( ( "bind", host_file, target, True ) )
    return mounts


def inspect_mounts( container ):
    """
    Normalize `docker inspect` Mounts to the same tuple shape as compose_mounts.

    Requires:
        - container is one `docker inspect` object

    Ensures:
        - a named volume is keyed by its Name, which is what compose calls its source
        - a tmpfs mount is keyed by an empty source, whatever docker reports for it
    """
    mounts = set()
    for m in container.get( "Mounts" ) or [ ]:
        if   m[ "Type" ] == "volume": source = m[ "Name" ]
        elif m[ "Type" ] == "tmpfs":  source = ""
        else:                         source = m[ "Source" ]
        mounts.add( ( m[ "Type" ], source, m[ "Destination" ], not m[ "RW" ] ) )
    return mounts


def inspect_env( container ):
    """
    Split `docker inspect` Config.Env into { key: value }.

    Requires:
        - container is one `docker inspect` object
    """
    env = { }
    for pair in container[ "Config" ][ "Env" ] or [ ]:
        key, _, value = pair.partition( "=" )
        env[ key ] = value
    return env


def drifted_fields( service, container, volume_names, secret_files=None, pass_through=frozenset() ):
    """
    Name every compose value the running container does not carry.

    Requires:
        - service is the rendered compose service; container is its `docker inspect` object
        - volume_names maps each compose volume key to its rendered `name`
        - secret_files maps each compose secret key to its host file, or is None
        - pass_through is the set of environment keys compose takes from the caller's shell
          (see shell_pass_through_keys); the default names none

    Ensures:
        - an environment key compose renders empty is not compared when it is in pass_through
          and the container holds a value: compose rendered it from a shell variable this caller
          did not export (`${GH_TOKEN:-}`), so the blank says nothing about what compose asks for
        - a key compose sets to a literal empty value is compared like any other, so
          a deliberate change to "" counts as drift
        - returns a sorted list of human-readable field names, empty when nothing drifted
        - a mount the container has and compose no longer declares counts as drift too,
          since a recreate would remove it
        - environment entries name the key only, never the value
    """
    fields = [ ]

    want_tmpfs = compose_tmpfs( service )
    have_tmpfs = container[ "HostConfig" ].get( "Tmpfs" ) or { }
    for path in sorted( set( want_tmpfs ) | set( have_tmpfs ) ):
        if want_tmpfs.get( path ) != have_tmpfs.get( path ):
            fields.append( f"tmpfs {path}" )

    want_mounts = compose_mounts( service, volume_names, secret_files )
    have_mounts = inspect_mounts( container )
    for target in sorted( { m[ 2 ] for m in want_mounts ^ have_mounts } ):
        fields.append( f"mount {target}" )

    have_env = inspect_env( container )
    for key, value in sorted( ( service.get( "environment" ) or { } ).items() ):
        want = "" if value is None else str( value )
        if want == "" and key in pass_through and have_env.get( key ): continue
        if have_env.get( key ) != want:
            fields.append( f"env {key}" )

    return fields


def shell_pass_through_keys( runner, prefix, service, keys, environ=None ):
    """
    Name the environment keys compose takes from the caller's shell, not from a literal value.

    Requires:
        - runner( argv, env=None ) returns parsed JSON or raises, as run_json does
        - prefix is the compose_argv prefix; service names the rendered service
        - keys are environment keys compose rendered blank
        - environ is None (inherit this process's environment) or the complete environment

    Ensures:
        - renders the service a second time with a unique marker exported for every key, and
          returns the subset of keys whose rendered value is that marker: only a `${KEY:-}`
          style reference picks the marker up, a literal "" does not
        - makes no compose call and returns an empty set when keys is empty

    Raises:
        - whatever runner raises; the caller's probe turns it into EXIT_UNKNOWN
    """
    if not keys: return set()
    marked   = dict( os.environ if environ is None else environ )
    markers  = { key: f"{PASS_THROUGH_MARKER}{key}" for key in keys }
    marked.update( markers )
    rendered = runner( prefix + [ "config", "--format", "json", service ], env=marked )
    values   = rendered[ "services" ][ service ].get( "environment" ) or { }
    return { key for key in keys if values.get( key ) == markers[ key ] }


def run_json( argv, env=None ):
    """
    Run a command and parse its stdout as JSON.

    Requires:
        - argv is a non-empty list of strings
        - env is None (inherit) or the complete environment for the child

    Ensures:
        - returns the parsed JSON

    Raises:
        - RuntimeError naming the step and exit code when it exits non-zero, tagged
          "(permission denied)" when that is the cause. It never carries stderr: compose
          quotes the text it could not parse, and that text can be a secret from an env file
        - ValueError (json.JSONDecodeError) when stdout is not JSON
        - OSError when the executable cannot be run
    """
    result = subprocess.run( argv, capture_output=True, text=True, timeout=30, env=env )
    if result.returncode != 0:
        step   = "docker compose config" if argv[ :2 ] == [ "docker", "compose" ] else " ".join( argv[ :2 ] )
        denied = " (permission denied)" if "permission denied" in result.stderr.lower() else ""
        raise RuntimeError( f"{step} exited {result.returncode}{denied}" )
    return json.loads( result.stdout )


def compose_argv( labels ):
    """
    The `docker compose` prefix that addresses the project a container was created from.

    Requires:
        - labels are the container's Config.Labels

    Ensures:
        - names the project, its directory, every env file and every config file from the container's own
          labels, never the caller's tree. The probe renders with this prefix and the bounce
          script recreates with it, so both act on the same compose tree. Before this, the
          recreate used $LUPIN_ROOT: run from a worktree, that compares one tree and recreates
          from another, under a project name taken from the worktree directory

    Raises:
        - KeyError when a compose label is missing
    """
    argv = [ "docker", "compose", "--project-name", labels[ LABEL_PROJECT ],
             "--project-directory", labels[ LABEL_WORKING_DIR ] ]
    # Present only when the container was created with --env-file. Without it a compose file that
    # requires a variable from that file cannot be rendered at all.
    for env_file in ( labels.get( LABEL_ENV_FILES ) or "" ).split( "," ):
        if env_file: argv += [ "--env-file", env_file ]
    for config_file in labels[ LABEL_CONFIG_FILES ].split( "," ):
        argv += [ "-f", config_file ]
    return argv


def probe( container_name, runner=run_json, environ=None ):
    """
    Compare the running container against the compose service that built it.

    Requires:
        - container_name names a container created by docker compose
        - runner( argv, env=None ) returns parsed JSON or raises, as run_json does
        - environ is None (compose inherits this process's environment) or the complete
          environment compose should interpolate from. Inheriting is deliberate: the
          compose file takes some required values from the shell, so the probe answers
          "what would a recreate from THIS environment produce", which is the bounce's question

    Ensures:
        - returns ( exit_code, fields, recreate ): ( EXIT_NO_DRIFT, [], argv ),
          ( EXIT_DRIFT, [names], argv ) when no drifted field is an env key,
          ( EXIT_ENV_DRIFT, [names], argv ) when any is, or ( EXIT_UNKNOWN, [reason], [] )
        - recreate is the full `docker compose ... up -d --force-recreate --no-deps <service>`
          argv, built from the same labels the comparison used
        - never raises
    """
    try:
        container = runner( [ "docker", "inspect", container_name ] )[ 0 ]
        labels    = container[ "Config" ][ "Labels" ] or { }
        service   = labels[ LABEL_SERVICE ]
        prefix    = compose_argv( labels )
        rendered  = runner( prefix + [ "config", "--format", "json", service ], env=environ )
        names     = { key: spec[ "name" ] for key, spec in ( rendered.get( "volumes" ) or { } ).items() }
        secrets   = { key: spec[ "file" ] for key, spec in ( rendered.get( "secrets" ) or { } ).items() if "file" in spec }
        svc_spec  = rendered[ "services" ][ service ]
        have_env  = inspect_env( container )
        blank     = [ key for key, value in ( svc_spec.get( "environment" ) or { } ).items()
                      if ( value is None or str( value ) == "" ) and have_env.get( key ) ]
        passing   = shell_pass_through_keys( runner, prefix, service, blank, environ )
        fields    = drifted_fields( svc_spec, container, names, secrets, passing )
    except ( OSError, ValueError, RuntimeError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired ) as e:
        return EXIT_UNKNOWN, [ f"{type( e ).__name__}: {e}" ], [ ]
    recreate = prefix + [ "up", "-d", "--force-recreate", "--no-deps", service ]
    if not fields: return EXIT_NO_DRIFT, fields, recreate
    if any( f.startswith( ENV_FIELD_PREFIX ) for f in fields ): return EXIT_ENV_DRIFT, fields, recreate
    return EXIT_DRIFT, fields, recreate


def main( argv=None, runner=run_json ):
    """
    CLI entry: print the verdict and return the exit code.

    Requires:
        - argv is sys.argv[ 1: ]-shaped

    Ensures:
        - returns EXIT_UNKNOWN with a usage line when no container is named
        - on drift, also prints one `RECREATE_ARG=<arg>` line per argument of the recreate
          command, which bounce-dev-server.sh reads so it recreates exactly what was compared
    """
    argv = sys.argv[ 1: ] if argv is None else argv
    if len( argv ) != 1:
        print( "usage: compose_drift_probe.py <container>", file=sys.stderr )
        return EXIT_UNKNOWN
    code, fields, recreate = probe( argv[ 0 ], runner=runner )
    if code == EXIT_NO_DRIFT:
        print( f"compose drift: none — {argv[ 0 ]} matches its compose service" )
    elif code == EXIT_DRIFT:
        print( f"compose drift: {argv[ 0 ]} lacks {len( fields )} compose value(s) a restart would NOT apply:" )
        for field in fields: print( f"  - {field}" )
        for arg in recreate: print( f"{RECREATE_ARG_PREFIX}{arg}" )
    elif code == EXIT_ENV_DRIFT:
        print( f"compose drift: {argv[ 0 ]} differs from compose in {len( fields )} value(s), including environment:" )
        for field in fields: print( f"  - {field}" )
        print( "  NOT auto-recreating: compose reads ${VAR} from this shell, so an env difference may be this caller's own export." )
        print( "  If the compose file really changed, recreate by hand from a clean shell:" )
        print( "    " + " ".join( recreate ) )
    else:
        print( f"compose drift: UNKNOWN for {argv[ 0 ]} ({fields[ 0 ]})" )
    return code


if __name__ == "__main__":  # pragma: no cover — the process entry; main() is tested directly
    sys.exit( main() )
