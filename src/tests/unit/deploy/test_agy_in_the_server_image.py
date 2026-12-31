"""
AGY in the server image, and its login on the dev server.

The process explainer's judge calls AGY (Google's `agy` command-line agent) from inside lupin-rest-dev. Three
things must hold there, and nothing in git shows when one of them does not:

  - **The version is one somebody has read.** The program is staged outside git, so the image once held 1.1.1
    while Lupin accepted only 1.5 and later. The Dockerfile names the version and the checksum, and stops the
    build when the staged file is another one.
  - **It stays that version.** agy renames its own file and writes the new release in its place. It skips that
    when it cannot write to the folder, or when `AGY_CLI_DISABLE_AUTO_UPDATE` is `true`. In 1.6.0 the
    value `1` does not switch it off.
  - **Its login outlives the container.** It is the file `~/.gemini/antigravity-cli/antigravity-oauth-token`, so
    the folder is a named volume. Docker gives an empty volume the owner of the image's folder, and root when
    the image has none, so the image must hold that folder.

This guards the files, not a running container. A compose change lands only on `up -d --force-recreate`, and a
Dockerfile change only in a new image. Venue: :7999-eligible, reads two files.
"""
import re

import pytest
import yaml

import cosa.utils.util as cu
from cosa.orchestration.agy.runtime import KNOWN_AGY_VERSIONS, PICTURE_AGY_VERSIONS

DOCKERFILE   = f"{cu.get_project_root()}/docker/lupin/Dockerfile"
COMPOSE      = f"{cu.get_project_root()}/docker-compose.yml"
AGY_PROGRAM  = "/usr/local/bin/agy"
AGY_HOME     = "/home/rruiz/.gemini"
LOGIN_VOLUME = "agy-login-dev"
STEPS_DOC    = "src/docs/agy-accept-a-new-version.md"


def agy_image_faults( dockerfile ):
    """
    Name everything wrong with how a Dockerfile installs agy.

    Requires:
        - dockerfile is the text of a Dockerfile

    Ensures:
        - returns a list of short fault names, empty when agy is installed as the module docstring says
        - an instruction counts only under the user it needs: the copy as root, the login folder as rruiz
        - a comment never satisfies a check on an instruction
    """
    text     = re.sub( r"\\\n", " ", re.sub( r"(?m)^#.*\n", "", dockerfile ) )
    user     = None
    as_user  = { }
    for line in text.splitlines():
        if line.startswith( "USER " ): user = line.split()[ 1 ]
        as_user.setdefault( user, [ ] ).append( line )

    root     = "\n".join( as_user.get( "root",  [ ] ) )
    rruiz    = "\n".join( as_user.get( "rruiz", [ ] ) )
    version  = re.search( r"(?m)^ARG AGY_VERSION=(\S+)$", text )
    heading  = re.search( r"(?m)^# agy — Google Antigravity CLI \(v([\d.]+)\)", dockerfile )
    switches = re.findall( r"(?m)^ENV AGY_CLI_DISABLE_AUTO_UPDATE=(\S+)$", text )

    checks = {
        "no version"                          : version is not None,
        "the comment names another version"   : version and heading and heading.group( 1 ) == version.group( 1 ),
        "version not accepted"                : version and version.group( 1 ) in KNOWN_AGY_VERSIONS,
        "version not accepted for pictures"   : version and version.group( 1 ) in PICTURE_AGY_VERSIONS,
        "no checksum"                         : re.search( r"(?m)^ARG AGY_SHA256=[0-9a-f]{64}$", text ),
        "a refused file names no remedy"      : re.search( rf"(?m)^RUN echo .* sha256sum -c - .*\|\| .*{STEPS_DOC}.*exit 1", root ),
        "checksum not compared"               : re.search( rf"(?m)^RUN echo \"\$\{{AGY_SHA256\}}  {AGY_PROGRAM}\" \| sha256sum -c - ", root ),
        "program not owned by root"           : re.search( rf"(?m)^COPY --chmod=0755 docker/lupin/bin/agy {AGY_PROGRAM}$", root ),
        "updater not switched off"            : switches == [ "true" ],
        "no login folder owned by rruiz"      : re.search( rf"(?m)^RUN mkdir -m 0700 {AGY_HOME}$", rruiz ),
    }
    return [ fault for fault, good in checks.items() if not good ]


def agy_login_mounts( compose ):
    """
    Find what every service mounts at agy's home folder, or inside it.

    Requires:
        - compose is a parsed compose file

    Ensures:
        - returns { service name: [ source, ... ] }, leaving out a service that mounts nothing there
        - reads both the short "source:target" form and the long mapping form
    """
    mounts = { }
    for name, service in compose[ "services" ].items():
        for volume in service.get( "volumes" ) or [ ]:
            if isinstance( volume, dict ):
                source, target = volume.get( "source" ), volume[ "target" ]
            else:
                # From the right, past an option such as ":ro": a source may hold "${VAR:-default}".
                source, target = re.fullmatch( r"(.+?):(/[^:]*)(?::[a-z,]+)?", volume ).groups()
            if target == AGY_HOME or target.startswith( AGY_HOME + "/" ): mounts.setdefault( name, [ ] ).append( source )

    return mounts


@pytest.fixture( scope="module" )
def dockerfile():
    with open( DOCKERFILE, encoding="utf-8" ) as f: return f.read()


@pytest.fixture( scope="module" )
def compose():
    with open( COMPOSE, encoding="utf-8" ) as f: return yaml.safe_load( f )


def test_the_image_installs_an_accepted_agy_that_cannot_update_itself( dockerfile ):
    assert agy_image_faults( dockerfile ) == [ ]


# The version the image names today, so a new image version leaves these breaks with something to change.
with open( DOCKERFILE, encoding="utf-8" ) as _f: IMAGE_AGY_VERSION = re.search( r"(?m)^ARG AGY_VERSION=(\S+)$", _f.read() ).group( 1 )


@pytest.mark.parametrize( "old,new,faults", [
    ( f"ARG AGY_VERSION={IMAGE_AGY_VERSION}\n",                         "",
      [ "no version", "the comment names another version", "version not accepted", "version not accepted for pictures" ] ),
    ( f"ARG AGY_VERSION={IMAGE_AGY_VERSION}\n",                         "ARG AGY_VERSION=1.1.1\n",
      [ "the comment names another version", "version not accepted", "version not accepted for pictures" ] ),
    ( f"CLI (v{IMAGE_AGY_VERSION})",                                    "CLI",                  [ "the comment names another version" ] ),
    ( "ARG AGY_SHA256=",                                 "ARG AGY_SHA256=none-", [ "no checksum" ] ),
    ( "| sha256sum -c -",                                "| cat",                [ "a refused file names no remedy", "checksum not compared" ] ),
    ( f" To put the right file there, see {STEPS_DOC}",  "",                     [ "a refused file names no remedy" ] ),
    ( "COPY --chmod=0755 docker/lupin/bin/agy",          "COPY --chown=rruiz:rruiz docker/lupin/bin/agy", [ "program not owned by root" ] ),
    ( "ENV AGY_CLI_DISABLE_AUTO_UPDATE=true\n",          "",                     [ "updater not switched off" ] ),
    ( "ENV AGY_CLI_DISABLE_AUTO_UPDATE=true\n",          "ENV AGY_CLI_DISABLE_AUTO_UPDATE=1\n", [ "updater not switched off" ] ),
    ( "RUN mkdir -m 0700 /home/rruiz/.gemini\n",         "",                     [ "no login folder owned by rruiz" ] ),
    ( "RUN mkdir -m 0700 /home/rruiz/.gemini\n",         "USER root\nRUN mkdir -m 0700 /home/rruiz/.gemini\n", [ "no login folder owned by rruiz" ] ),
] )
def test_each_missing_piece_of_the_image_is_named( dockerfile, old, new, faults ):
    assert dockerfile.count( old ) == 1, f"the break has nothing to change: {old!r}"
    assert agy_image_faults( dockerfile.replace( old, new ) ) == faults


def test_the_steps_a_refused_build_points_to_exist():
    with open( f"{cu.get_project_root()}/{STEPS_DOC}", encoding="utf-8" ) as f: assert "docker/lupin/bin/agy" in f.read()


def test_only_the_dev_server_has_an_agy_login_and_it_is_its_own_volume( compose ):
    assert agy_login_mounts( compose ) == { "lupin-rest-dev": [ LOGIN_VOLUME ] }
    assert LOGIN_VOLUME in compose[ "volumes" ], f"{LOGIN_VOLUME} is mounted but not declared: compose would refuse to start"


def test_a_bind_of_the_hosts_login_would_be_seen():
    broken = { "services": {
        "short"  : { "volumes": [ "~/.gemini:/home/rruiz/.gemini:ro" ] },
        "default": { "volumes": [ "${AGY_DIR:-/home/rruiz/.gemini}:/home/rruiz/.gemini" ] },
        "file"   : { "volumes": [ { "type": "bind", "source": "/h/token", "target": "/home/rruiz/.gemini/antigravity-cli/token" } ] },
        "other"  : { "volumes": [ "claude-creds-dev:/home/rruiz/.claude" ] },
        "none"   : { },
    } }
    assert agy_login_mounts( broken ) == {
        "short": [ "~/.gemini" ], "default": [ "${AGY_DIR:-/home/rruiz/.gemini}" ], "file": [ "/h/token" ],
    }
