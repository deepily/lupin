"""
Unit tests of the run server port.

The database port keeps real per-name state, so a shared or leaked database shows up as rows that should not be there.
The docker port is a small simulator: it knows which containers exist and answers inspect, logs and remove as docker does.
The default helpers (command runner, port probe, health probe) are run for real against a local process and socket.
"""
import http.server
import socket
import sys
import threading

import pytest
import yaml

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import commands
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import server

ENVIRON = { "JWT_SECRET_KEY" : "jwt-secret-value", "PATH" : "/bin" }
LOGIN   = ( "tester", "db-secret-value" )


class Databases:
    """A database port with one real row list per name, shared across runs so reuse would show."""

    def __init__( self, fail_drop=False, fail_create=False ):
        """Start with no databases."""
        self.dbs         = {}
        self.fail_drop   = fail_drop
        self.fail_create = fail_create
        self.history     = []

    def create( self, name ):
        """Create an empty database, or refuse."""
        self.history.append( ( "create", name ) )
        if self.fail_create: raise err.HarnessError( err.DB_UNAVAILABLE, "no template" )
        self.dbs[ name ] = []

    def drop( self, name ):
        """Drop the database; one already gone is not an error."""
        self.history.append( ( "drop", name ) )
        if self.fail_drop: raise err.HarnessError( err.DB_UNAVAILABLE, "session of another role" )
        self.dbs.pop( name, None )

    def is_fresh( self, name ):
        """Say whether the database holds no rows."""
        return self.dbs[ name ] == []

    def provision_sender_key( self, name, key, password=None ):
        """Record that the key was given to the database, and add its owner as a row."""
        self.history.append( ( "provision", name, key ) )
        self.dbs[ name ].append( "owner" )


class Docker:
    """A docker simulator that records every command and the environment it ran in."""

    def __init__( self, run_code=0, rm_code=0, rm_text="", running="true", stats_code=0, stats_text="12.5MiB / 31GiB|1.50%" ):
        """Choose the answers of run, rm, inspect and stats."""
        self.run_code, self.rm_code, self.rm_text, self.running = run_code, rm_code, rm_text, running
        self.stats_code, self.stats_text = stats_code, stats_text
        self.stats_needs_container       = False
        self.calls      = []
        self.containers = set()

    def __call__( self, argv, env ):
        """Answer one docker command."""
        self.calls.append( ( argv, env ) )
        verb = argv[ 1 ]
        if verb == "run":
            if self.run_code == 0: self.containers.add( argv[ argv.index( "--name" ) + 1 ] )
            return self.run_code, "container-id" if self.run_code == 0 else "port is already allocated"
        if verb == "inspect": return 0, self.running
        if verb == "exec": return 0, "max 0\noom_kill 0"
        if verb == "stats":
            if self.stats_needs_container and argv[ -1 ] not in self.containers: return 1, f"Error: No such container: {argv[ -1 ]}"
            return self.stats_code, self.stats_text
        if verb == "logs": return 0, "Traceback: boot failed"
        if verb == "rm":
            name = argv[ -1 ]
            if self.rm_code != 0: return self.rm_code, self.rm_text
            if name not in self.containers: return 1, f"Error: No such container: {name}"
            self.containers.discard( name )
            return 0, name
        raise AssertionError( f"unexpected docker command {argv}" )

    def verbs( self ):
        """Return the docker verbs run so far, in order."""
        return [ argv[ 1 ] for argv, _ in self.calls ]


class Clock:
    """A clock that only moves when the code sleeps."""

    def __init__( self ):
        """Start at zero."""
        self.now = 0.0

    def __call__( self ):
        """Return the time."""
        return self.now

    def sleep( self, seconds ):
        """Move the time on."""
        self.now += seconds


def make( databases=None, docker=None, healthy_after=0, port_free=lambda port: True, environ=None, login=lambda: LOGIN, timeout=10 ):
    """Build ( Servers, databases, docker ) over simulators; health answers after N polls."""
    databases = databases or Databases()
    docker    = docker or Docker()
    clock     = Clock()
    polls     = []
    health    = lambda url: ( polls.append( url ), len( polls ) > healthy_after )[ 1 ]
    servers   = server.Servers( databases, "lupin:test-image", "sender-key-value", runner=docker, environ=ENVIRON if environ is None else environ, login=login,
                                port_free=port_free, health=health, sleep=clock.sleep, clock=clock, boot_timeout=timeout )
    return servers, databases, docker


def code_of( call ):
    """Return the code of the HarnessError a call raises."""
    with pytest.raises( err.HarnessError ) as caught: call()
    return caught.value.code


def test_start_returns_the_names_derived_from_the_run_id_and_a_loopback_url():
    servers, databases, _ = make()
    handle = servers.start( "r1", "/wt/r1" )
    assert ( handle[ "container" ], handle[ "db_name" ] ) == ( harness.container_name( "r1" ), harness.db_name( "r1" ) )
    assert handle[ "url" ] == f"http://127.0.0.1:{handle[ 'port' ]}" and server.PORT_BASE <= handle[ "port" ] < server.PORT_BASE + server.PORT_SPAN
    assert databases.dbs == { harness.db_name( "r1" ) : [] }


def test_start_creates_the_database_before_the_container_and_waits_for_health_after_it():
    servers, databases, docker = make( healthy_after=2 )
    servers.start( "r1", "/wt/r1" )
    assert databases.history[ 0 ] == ( "create", harness.db_name( "r1" ) ) and docker.verbs()[ 0 ] == "run"
    assert docker.verbs() == [ "run", "inspect", "inspect" ]


def test_start_binds_loopback_mounts_the_run_tree_over_an_empty_env_and_points_the_server_at_the_runs_database():
    servers, _, docker = make()
    handle = servers.start( "r1", "/wt/r1" )
    argv   = docker.calls[ 0 ][ 0 ]
    assert f"127.0.0.1:{handle[ 'port' ]}:7999" in argv and "/wt/r1:/var/lupin" in argv and "/dev/null:/var/lupin/.env:ro" in argv
    assert f"DB_NAME={harness.db_name( 'r1' )}" in argv and "LUPIN_ENV=testing" in argv and argv[ argv.index( "--name" ) + 1 ] == harness.container_name( "r1" )
    assert argv[ -4: ] == [ "lupin:test-image", "bash", "-c", server.COMMAND ]


def test_start_joins_the_compose_network_and_names_the_database_host_the_test_service_uses():
    servers, _, docker = make()
    servers.start( "r1", "/wt/r1" )
    argv = docker.calls[ 0 ][ 0 ]
    with open( cu.get_project_root() + "/docker-compose.yml", encoding="utf-8" ) as f: compose = yaml.safe_load( f )
    test_service = compose[ "services" ][ "lupin-rest-test" ]
    assert argv[ argv.index( "--network" ) + 1 ] in test_service[ "networks" ]
    assert f"DB_HOST={test_service[ 'environment' ][ 'DB_HOST' ]}" in argv
    assert compose[ "services" ][ "postgres" ][ "container_name" ] == server.DB_HOST and server.NETWORK in compose[ "services" ][ "postgres" ][ "networks" ]


def test_start_passes_secrets_by_name_in_the_arguments_and_by_value_only_in_the_environment():
    servers, _, docker = make()
    servers.start( "r1", "/wt/r1" )
    argv, env = docker.calls[ 0 ]
    assert [ argv[ i + 1 ] for i, word in enumerate( argv ) if word == "-e" ][ -3: ] == [ "JWT_SECRET_KEY", "DB_USER", "DB_PASSWORD" ]
    assert "jwt-secret-value" not in " ".join( argv ) and "db-secret-value" not in " ".join( argv )
    assert ( env[ "JWT_SECRET_KEY" ], env[ "DB_USER" ], env[ "DB_PASSWORD" ] ) == ( "jwt-secret-value", "tester", "db-secret-value" )
    assert "DB_USER" not in ENVIRON


def test_two_runs_get_their_own_database_and_container_and_never_see_each_others_rows():
    servers, databases, docker = make()
    first  = servers.start( "r1", "/wt/r1" )
    databases.dbs[ first[ "db_name" ] ].append( "account" )
    second = servers.start( "r2", "/wt/r2" )
    assert servers.db_is_fresh( second ) is True and servers.db_is_fresh( first ) is False
    assert first[ "container" ] != second[ "container" ] and first[ "db_name" ] != second[ "db_name" ]
    assert docker.containers == { first[ "container" ], second[ "container" ] }


def test_the_port_is_the_first_free_one_from_the_runs_offset_and_the_range_wraps():
    offset = 267
    own    = make()[ 0 ].start( "r1", "/wt" )[ "port" ]
    assert own == server.PORT_BASE + offset
    taken  = { own }
    assert make( port_free=lambda port: port not in taken )[ 0 ].start( "r1", "/wt" )[ "port" ] == own + 1
    only_first = make( port_free=lambda port: port == server.PORT_BASE )[ 0 ].start( "r1", "/wt" )[ "port" ]
    assert only_first == server.PORT_BASE


def test_start_with_no_free_port_creates_nothing():
    servers, databases, docker = make( port_free=lambda port: False )
    assert code_of( lambda: servers.start( "r1", "/wt" ) ) == err.SERVER_START
    assert databases.history == [] and docker.calls == []


def test_start_without_a_passed_through_variable_creates_nothing_and_names_the_variable():
    servers, databases, docker = make( environ={ "PATH" : "/bin" } )
    with pytest.raises( err.HarnessError ) as caught: servers.start( "r1", "/wt" )
    assert caught.value.code == err.SERVER_START and "JWT_SECRET_KEY" in caught.value.detail
    assert databases.history == [] and docker.calls == []


def test_start_without_a_test_login_creates_nothing():
    servers, databases, docker = make( login=lambda: None )
    assert code_of( lambda: servers.start( "r1", "/wt" ) ) == err.DB_UNAVAILABLE
    assert databases.history == [] and docker.calls == []


def test_start_stops_at_a_refused_database_before_any_container_is_run():
    servers, databases, docker = make( databases=Databases( fail_create=True ) )
    assert code_of( lambda: servers.start( "r1", "/wt" ) ) == err.DB_UNAVAILABLE
    assert docker.calls == []


def test_a_refused_docker_run_removes_the_container_and_the_database_and_raises_the_cause():
    servers, databases, docker = make( docker=Docker( run_code=125 ) )
    with pytest.raises( err.HarnessError ) as caught: servers.start( "r1", "/wt" )
    assert caught.value.code == err.SERVER_START and "125" in caught.value.detail and "port is already allocated" in caught.value.detail
    assert databases.dbs == {} and docker.verbs() == [ "run", "rm" ] and getattr( caught.value, "__notes__", [] ) == []


def test_a_server_that_never_answers_is_removed_after_the_boot_timeout_and_the_database_with_it():
    servers, databases, docker = make( healthy_after=10 ** 9, timeout=3 )
    with pytest.raises( err.HarnessError ) as caught: servers.start( "r1", "/wt" )
    assert caught.value.code == err.SERVER_START and "within 3 seconds" in caught.value.detail
    assert databases.dbs == {} and docker.containers == set() and docker.verbs().count( "inspect" ) == 3


@pytest.mark.parametrize( "running", [ "false", "" ] )
def test_a_container_that_stopped_before_it_answered_reports_its_log_tail( running ):
    servers, databases, docker = make( docker=Docker( running=running ), healthy_after=5 )
    with pytest.raises( err.HarnessError ) as caught: servers.start( "r1", "/wt" )
    assert caught.value.code == err.SERVER_START and "Traceback: boot failed" in caught.value.detail
    assert databases.dbs == {} and docker.containers == set()


def test_a_cleanup_that_also_fails_is_noted_on_the_original_failure_and_never_replaces_it():
    servers, databases, docker = make( databases=Databases( fail_drop=True ), docker=Docker( run_code=125 ) )
    with pytest.raises( err.HarnessError ) as caught: servers.start( "r1", "/wt" )
    assert caught.value.code == err.SERVER_START
    assert any( "session of another role" in note for note in caught.value.__notes__ )


def test_a_failed_container_removal_during_cleanup_is_noted_too():
    servers, _, docker = make( docker=Docker( run_code=125, rm_code=1, rm_text="daemon unreachable" ) )
    with pytest.raises( err.HarnessError ) as caught: servers.start( "r1", "/wt" )
    assert any( "daemon unreachable" in note for note in caught.value.__notes__ )


def test_an_interrupt_during_the_boot_still_removes_what_was_started():
    servers, databases, docker = make()
    servers.health = lambda url: ( _ for _ in () ).throw( KeyboardInterrupt() )
    with pytest.raises( KeyboardInterrupt ): servers.start( "r1", "/wt" )
    assert databases.dbs == {} and docker.containers == set()


def test_stop_removes_the_container_and_the_database():
    servers, databases, docker = make()
    handle = servers.start( "r1", "/wt" )
    servers.stop( handle )
    assert databases.dbs == {} and docker.containers == set()


def test_stop_twice_is_not_an_error():
    servers, databases, docker = make()
    handle = servers.start( "r1", "/wt" )
    servers.stop( handle )
    servers.stop( handle )
    assert databases.history.count( ( "drop", handle[ "db_name" ] ) ) == 2


def test_stop_drops_the_database_even_when_the_container_removal_fails_and_reports_both_failures():
    servers, databases, _ = make( docker=Docker( rm_code=1, rm_text="daemon unreachable" ), databases=Databases( fail_drop=True ) )
    handle = { "container" : "c", "db_name" : "rrun_x" }
    with pytest.raises( err.HarnessError ) as caught: servers.stop( handle )
    assert caught.value.code == err.SERVER_STOP and "daemon unreachable" in caught.value.detail and "session of another role" in caught.value.detail
    assert databases.history == [ ( "drop", "rrun_x" ) ]


def test_stop_drops_the_database_when_only_the_container_removal_fails():
    servers, databases, _ = make( docker=Docker( rm_code=1, rm_text="daemon unreachable" ) )
    databases.dbs[ "rrun_x" ] = []
    assert code_of( lambda: servers.stop( { "container" : "c", "db_name" : "rrun_x" } ) ) == err.SERVER_STOP
    assert databases.dbs == {}


def test_the_default_ports_are_the_real_ones():
    servers = server.Servers( Databases(), "img", "k" )
    assert ( servers.runner, servers.port_free, servers.health, servers.boot_timeout ) == ( commands.run_command, server.port_is_free, server.answers_health, server.BOOT_TIMEOUT )
    import os
    assert servers.environ is os.environ


def test_port_is_free_tells_a_listening_port_from_a_quiet_one():
    with socket.socket() as listener:
        listener.bind( ( "127.0.0.1", 0 ) )
        listener.listen()
        busy = listener.getsockname()[ 1 ]
        assert server.port_is_free( busy ) is False
    assert server.port_is_free( busy ) is True


class Handler( http.server.BaseHTTPRequestHandler ):
    """Answers /health with the status the server was given."""

    def do_GET( self ):
        """Answer with the configured status."""
        self.send_response( self.server.status )
        self.end_headers()

    def log_message( self, *args ):
        """Stay quiet."""


@pytest.mark.parametrize( "status, expected", [ ( 200, True ), ( 500, False ) ] )
def test_answers_health_reads_the_status_of_a_real_server( status, expected ):
    httpd        = http.server.HTTPServer( ( "127.0.0.1", 0 ), Handler )
    httpd.status = status
    thread       = threading.Thread( target=httpd.serve_forever, daemon=True )
    thread.start()
    try:
        assert server.answers_health( f"http://127.0.0.1:{httpd.server_address[ 1 ]}" ) is expected
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_answers_health_is_false_when_nothing_listens():
    with socket.socket() as probe:
        probe.bind( ( "127.0.0.1", 0 ) )
        quiet = probe.getsockname()[ 1 ]
    assert server.answers_health( f"http://127.0.0.1:{quiet}" ) is False


def test_seed_gives_the_runs_own_database_the_sender_key_after_the_fresh_check():
    servers, databases, _ = make()
    handle = servers.start( "r1", "/wt/r1" )
    assert servers.db_is_fresh( handle ) is True
    servers.seed( handle )
    assert databases.history[ -1 ] == ( "provision", harness.db_name( "r1" ), "sender-key-value" )
    assert servers.db_is_fresh( handle ) is False


def test_sample_reads_the_containers_memory_and_cpu_from_docker_stats():
    servers, _, docker = make()
    handle = servers.start( "r1", "/wt" )
    assert servers.sample( handle ) == { "mem_bytes" : int( 12.5 * 1024 ** 2 ), "cpu_percent" : 1.5 }
    argv, _ = docker.calls[ -1 ]
    assert argv[ :4 ] == [ "docker", "stats", "--no-stream", "--format" ] and argv[ -1 ] == handle[ "container" ]


def test_sample_is_none_when_docker_does_not_answer_or_the_answer_cannot_be_read():
    handle = { "container" : "c", "db_name" : "d" }
    assert make( docker=Docker( stats_code=1, stats_text="Error: no such container" ) )[ 0 ].sample( handle ) is None
    assert make( docker=Docker( stats_text="not a stats line" ) )[ 0 ].sample( handle ) is None


def test_sample_is_none_when_docker_fails_even_if_its_output_looks_like_a_stats_line():
    servers, _, _ = make( docker=Docker( stats_code=1, stats_text="12.5MiB / 31GiB|1.50%" ) )
    assert servers.sample( { "container" : "c", "db_name" : "d" } ) is None


def test_answers_health_takes_a_whole_address_a_timeout_and_an_opener():
    seen = []

    class Answer:
        def __init__( self, status ): self.status = status
        def __enter__( self ): return self
        def __exit__( self, *a ): return False

    def opener( address, timeout ):
        seen.append( ( address, timeout ) )
        return Answer( 200 )

    assert server.answers_health( "http://h/up", path="", timeout=3, opener=opener ) is True and seen == [ ( "http://h/up", 3 ) ]
    assert server.answers_health( "http://h", opener=opener ) is True and seen[ -1 ] == ( "http://h/health", 5 )


@pytest.mark.parametrize( "extra, network, db_host", [
    ( {}, "lupin-dev-network", "lupin-postgres" ),
    ( { server.NETWORK_VARIABLE : "", server.DB_HOST_VARIABLE : "" }, "lupin-dev-network", "lupin-postgres" ),
    ( { server.NETWORK_VARIABLE : "other-network", server.DB_HOST_VARIABLE : "other-db" }, "other-network", "other-db" ),
] )
def test_the_network_and_database_host_are_the_dev_ones_unless_the_environment_names_others( extra, network, db_host ):
    servers, _, docker = make( environ={ **ENVIRON, **extra } )
    servers.start( "run-1", "/trees/run-1" )
    argv = next( argv for argv, _ in docker.calls if argv[ 1 ] == "run" )
    assert argv[ argv.index( "--network" ) + 1 ] == network
    assert [ part for part in argv if part.startswith( "DB_HOST=" ) ] == [ f"DB_HOST={db_host}" ]


def started( extra ):
    """Return the docker run command of one start under the given further variables."""
    servers, _, docker = make( environ={ **ENVIRON, **extra } )
    servers.start( "run-1", "/trees/run-1" )
    return next( argv for argv, _ in docker.calls if argv[ 1 ] == "run" )


def values_of( argv, flag ):
    """Return what each use of a docker flag was given."""
    return [ argv[ index + 1 ] for index, part in enumerate( argv ) if part == flag ]


@pytest.mark.parametrize( "extra", [ {}, { name : "" for name in ( server.IMAGE_VARIABLE, server.USER_VARIABLE, server.MEMORY_VARIABLE,
                                                                     server.BLOCK_VARIABLE, server.MOUNTS_VARIABLE ) } ] )
def test_the_image_user_memory_settings_block_and_mounts_keep_todays_values_when_unset_or_empty( extra ):
    argv = started( extra )
    assert argv[ -4 ] == "lupin:test-image" and values_of( argv, "--user" ) == [ "1001:1001" ] and "--memory" not in argv
    assert not [ value for value in values_of( argv, "-e" ) if value.startswith( "LUPIN_CONFIG_MGR_CLI_ARGS" ) ]
    assert values_of( argv, "-v" ) == [ "/trees/run-1:/var/lupin", "/dev/null:/var/lupin/.env:ro" ]


def test_the_image_is_a_setting():
    assert started( { server.IMAGE_VARIABLE : "registry/other:2" } )[ -4 ] == "registry/other:2"


def test_the_container_user_is_a_setting():
    assert values_of( started( { server.USER_VARIABLE : "1721:1722" } ), "--user" ) == [ "1721:1722" ]


def test_a_memory_limit_is_a_setting():
    assert values_of( started( { server.MEMORY_VARIABLE : "12g" } ), "--memory" ) == [ "12g" ]


def test_the_settings_block_is_a_setting_and_is_the_one_the_test_service_names():
    argv    = started( { server.BLOCK_VARIABLE : "Lupin:+Testing" } )
    compose = yaml.safe_load( open( cu.get_project_root() + "/docker-compose.yml" ) )
    wanted  = compose[ "services" ][ "lupin-rest-test" ][ "environment" ][ "LUPIN_CONFIG_MGR_CLI_ARGS" ]
    assert f"LUPIN_CONFIG_MGR_CLI_ARGS={wanted}" in values_of( argv, "-e" )


def test_further_mounts_are_a_setting_and_the_folder_above_one_in_the_tree_is_made( tmp_path ):
    mounts = "/keys/one:/var/lupin/src/conf/keys/one:ro;;/data:/data"
    servers, _, docker = make( environ={ **ENVIRON, server.MOUNTS_VARIABLE : mounts } )
    servers.start( "run-1", str( tmp_path ) )
    argv = next( argv for argv, _ in docker.calls if argv[ 1 ] == "run" )
    assert values_of( argv, "-v" )[ 2: ] == [ "/keys/one:/var/lupin/src/conf/keys/one:ro", "/data:/data" ]
    assert ( tmp_path / "src/conf/keys" ).is_dir() and not ( tmp_path / "src/conf/keys/one" ).exists()


def answering( **answers ):
    """Return a server port whose docker answers exec and inspect as given."""
    servers, _, _ = make()
    servers.runner = lambda argv, env: answers[ argv[ 1 ] ]
    return servers


def events( reached=0, killed=0 ):
    """Return the text of a memory.events file."""
    return f"low 0\nhigh 0\nmax {reached}\noom {killed}\noom_kill {killed}"


@pytest.mark.parametrize( "answers, expected", [
    ( { "exec" : ( 0, events() ) }, False ),
    ( { "exec" : ( 0, events( reached=7 ) ) }, True ),
    ( { "exec" : ( 0, events( killed=1 ) ) }, True ),
    ( { "exec" : ( 1, "no such container" ), "inspect" : ( 0, "true" ) }, True ),
    ( { "exec" : ( 1, "no such file" ), "inspect" : ( 0, "false" ) }, None ),
    ( { "exec" : ( 0, "unreadable" ), "inspect" : ( 1, "" ) }, None ),
] )
def test_the_memory_limit_is_read_from_the_containers_counters_and_never_guessed( answers, expected ):
    assert answering( **answers ).hit_memory_limit( { "container" : "c" } ) is expected


def test_a_prefixed_variable_reaches_the_container_under_its_own_name_and_never_in_the_arguments():
    servers, _, docker = make( environ={ **ENVIRON, server.ENV_PREFIX + "CLOUD_ML_REGION" : "somewhere-else" } )
    servers.start( "run-1", "/trees/run-1" )
    argv, env = next( call for call in docker.calls if call[ 0 ][ 1 ] == "run" )
    assert "CLOUD_ML_REGION" in values_of( argv, "-e" ) and env[ "CLOUD_ML_REGION" ] == "somewhere-else"
    assert "somewhere-else" not in " ".join( argv )


def test_with_no_prefixed_variable_nothing_further_reaches_the_container():
    assert values_of( started( { "CLOUD_ML_REGION" : "of-this-host" } ), "-e" )[ -3: ] == [ "JWT_SECRET_KEY", "DB_USER", "DB_PASSWORD" ]


@pytest.mark.parametrize( "route, given", [ ( None, False ), ( "max", False ), ( "vertex", True ) ] )
def test_the_vertex_variables_reach_the_container_only_on_the_vertex_route( route, given ):
    servers, _, docker = make( environ={ **ENVIRON, server.VERTEX_PREFIX + "CLAUDE_CODE_USE_VERTEX" : "1" } )
    routed = server.Servers( servers.databases, servers.image, "k", runner=docker, environ=servers.environ, login=servers.login,
                             port_free=servers.port_free, health=servers.health, model_route=route )
    routed.start( "run-1", "/trees/run-1" )
    argv, env = next( call for call in docker.calls if call[ 0 ][ 1 ] == "run" )
    assert ( "CLAUDE_CODE_USE_VERTEX" in values_of( argv, "-e" ), env.get( "CLAUDE_CODE_USE_VERTEX" ) == "1" ) == ( given, given )


@pytest.mark.parametrize( "answer, expected", [
    ( ( 0, "reachable" ), True ), ( ( 0, "a pull line\nunreachable" ), False ), ( ( 0, "" ), None ), ( ( 125, "no such image" ), None ) ] )
def test_the_metadata_probe_runs_a_throwaway_container_on_the_runs_network( answer, expected ):
    servers, _, _ = make( environ={ **ENVIRON, server.NETWORK_VARIABLE : "other-network" } )
    seen = []
    servers.runner = lambda argv, env: seen.append( argv ) or answer
    assert servers.reaches_metadata( "run-1" ) is expected
    argv = seen[ 0 ]
    assert argv[ :3 ] == [ "docker", "run", "--rm" ] and values_of( argv, "--network" ) == [ "other-network" ]
    assert server.METADATA_ADDRESS in argv[ -1 ]
    compile( argv[ -1 ], "probe", "exec" )
