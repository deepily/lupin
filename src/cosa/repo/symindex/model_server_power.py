"""
Switch the cloud model server on for a scheduled embed job, then put it back.

The index build and the duplicate check both use it. Each wraps its embeddings client, then
finishes after the last embed.

Rick, 30 Dec 2026: the GPU service runs only while an index is being built. A server that was
already on stays on.

lupin-app.ini names the service as region/service, and gcloud uses the host's default project.
A job acts only when its app server says it embeds through that service on Cloud Run.
So a host with its own model server is never touched.

The setting found is written to disk before it is changed. The last build to finish restores it.
A watcher process restores it when a build is killed. Every refresh run repairs what a reboot left.
"""
import argparse
import contextlib
import fcntl
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.parse

from cosa.utils.atomic_json import write_json_atomic
from cosa.utils.polling import poll_until
from lupin_mcp.respin_credit import _process_start

SERVICE_KEY      = "model server cloud run service"
SWITCHED_OFF     = "the model server is switched off"
FOLDER_REL       = ".lupin/model-server-power"
STATE_NAME       = "state.json"
LOCK_NAME        = "state.lock"
LOG_NAME         = "watcher.log"
ON_COUNT         = 1
GCLOUD_SECONDS   = 600
READY_SECONDS    = 900
READY_PAUSE      = 10
WATCH_PAUSE      = 5
REPAIR_TRIES     = 10
REPAIR_PAUSE     = 60
LATE_SECONDS     = 900                     # how long an unanswered switch-on may still land
SNAP_GCLOUD      = "/snap/bin/gcloud"            # where the test VM has it, which cron's search path does not reach


class PowerError( RuntimeError ):
    """A setting that could not be read or changed, or a server that did not come up."""


class ServerOff( PowerError ):
    """The model server is switched off, and nothing has asked for it to be switched on."""


class Refused( PowerError ):
    """The service refused the call outright, so no change is on its way."""


class CloudRunService:
    """The scaling setting of one Cloud Run service, read and written with gcloud."""

    def __init__( self, region, name, runner=subprocess.run ):
        """
        Name the service.

        Requires:
            - region and name are not empty
            - runner has the call shape of subprocess.run
        """
        self.name    = name
        self.region  = region
        self._where  = [ "--region", region ]
        self._runner = runner

    def _gcloud( self, verb, *flags ):
        """
        Run one `gcloud run services` call on the service.

        Ensures:
            - returns what it printed on standard output

        Raises:
            - PowerError when gcloud is missing, times out or fails; a refused permission is named, with who grants it
        """
        argv = [ shutil.which( "gcloud" ) or SNAP_GCLOUD, "run", "services", verb, self.name, *self._where, *flags ]
        try:
            done = self._runner( argv, capture_output=True, text=True, timeout=GCLOUD_SECONDS )
        except ( OSError, subprocess.TimeoutExpired ) as error:
            raise PowerError( f"gcloud {verb} of {self.name} did not run: {type( error ).__name__}: {error}" )
        if done.returncode == 0: return done.stdout
        said = done.stderr.strip()[ -400: ]
        if "PERMISSION_DENIED" in said or "does not have permission" in said:
            raise Refused( f"this account may not {verb} the Cloud Run service {self.name}. It needs run.services.get and run.services.update, which Rick grants; no seat grants it. gcloud said: {said}" )
        raise PowerError( f"gcloud {verb} of {self.name} failed with exit {done.returncode}: {said}" )

    def read( self ):
        """
        Read the scaling setting.

        Ensures:
            - returns ( mode, count ): mode is "manual" or "automatic"; count is the manual instance count, or None

        Raises:
            - PowerError when the answer cannot be read
        """
        printed = self._gcloud( "describe", "--format=json" )
        try:
            notes = json.loads( printed )[ "metadata" ][ "annotations" ]
            mode  = notes.get( "run.googleapis.com/scalingMode", "automatic" )
            count = int( notes.get( "run.googleapis.com/manualInstanceCount", 0 ) ) if mode == "manual" else None
        except ( ValueError, KeyError, TypeError, AttributeError ) as error:
            raise PowerError( f"the description of {self.name} could not be read: {type( error ).__name__}: {error}" )
        return mode, count

    def set_instances( self, count ):
        """Set the manual instance count."""
        self._gcloud( "update", f"--scaling={count}", "--quiet" )


def is_off( setting ):
    """Say whether a ( mode, count ) setting is off: manual scaling with no instance."""
    return setting == ( "manual", 0 )


def process_started( pid ):
    """
    Name the start time of a running process, so a reused pid is not mistaken for it.

    Ensures:
        - returns the start time field of /proc/<pid>/stat as text
        - returns None when there is no such process, or it has ended and waits to be collected
    """
    started = _process_start( pid )
    if started is None: return None
    try:
        with open( f"/proc/{pid}/stat", encoding="utf-8" ) as handle: state = handle.read().rsplit( ")", 1 )[ 1 ].split()[ 0 ]
    except OSError:
        return None
    return None if state == "Z" else started


class Power:
    """
    One process's hold on the model server.

    The state file holds { "found_off": bool, "holders": { pid: start time } }.
    It is changed only under the folder lock.
    found_off true means a build switched the server on and nobody has switched it back yet.
    "asked" is the time of a switch-on that gcloud has not confirmed. It may still land.
    """

    def __init__( self, service, folder, spawn=subprocess.Popen, sleep=time.sleep, clock=time.monotonic, log=print, now=time.time ):
        """
        Hold the service and the shared folder.

        Requires:
            - service has read() and set_instances( count )
            - folder is shared by every build on this host
        """
        self.service  = service
        self.folder   = pathlib.Path( folder )
        self.acquired = False
        self._spawn   = spawn
        self._sleep   = sleep
        self._clock   = clock
        self._log     = log
        self._now     = now

    @contextlib.contextmanager
    def _locked( self ):
        """
        Hold the folder lock and hand out the state, without the holders that have ended.

        Ensures:
            - the folder exists
            - yields the state dict; the caller saves it with _save
        """
        self.folder.mkdir( parents=True, exist_ok=True )
        with open( self.folder / LOCK_NAME, "a", encoding="utf-8" ) as handle:
            fcntl.flock( handle, fcntl.LOCK_EX )
            try:
                state = json.loads( ( self.folder / STATE_NAME ).read_text( encoding="utf-8" ) )
            except FileNotFoundError:
                state = { "found_off": False, "holders": {} }
            state[ "holders" ] = { pid: started for pid, started in state[ "holders" ].items() if process_started( pid ) == started }
            yield state

    def _save( self, state ):
        """Write the state by rename, so a killed write leaves the old one."""
        write_json_atomic( self.folder / STATE_NAME, state )

    def is_off( self ):
        """Say whether the server is switched off now."""
        return is_off( self.service.read() )

    def acquire( self, ready ):
        """
        Make sure the server is on for this process's build.

        Requires:
            - ready() returns when the server answers, and raises RuntimeError or OSError until then

        Ensures:
            - a server that was on before any build asked is left alone, and no hold is recorded
            - otherwise the state records that the server was found off before it is switched on, this process is a
              holder, a watcher is running, and ready() has returned
            - until gcloud confirms the switch-on, the state holds the time it was asked for

        Raises:
            - PowerError when the setting cannot be read or changed, or the server does not answer in time
        """
        with self._locked() as state:
            off = self.is_off()
            if not off and not state[ "found_off" ]:
                self.acquired = True
                self._log( "model server: already on; it will be left as it is" )
                return
            me = str( os.getpid() )
            state[ "found_off" ]     = True
            state[ "holders" ][ me ] = process_started( me )
            if off: state[ "asked" ] = self._now()
            self._save( state )
            self.acquired = True
            self._watch( me, state[ "holders" ][ me ] )
            if off:
                self._log( "model server: it was off; switching it on for this build" )
                self._switch_on( state )
        self._wait( ready )

    def _switch_on( self, state ):
        """Switch the server on, and forget "asked" once gcloud confirms or refuses it."""
        try:
            self.service.set_instances( ON_COUNT )
        except Refused:
            del state[ "asked" ]
            self._save( state )
            raise
        del state[ "asked" ]
        self._save( state )

    def _watch( self, pid, started ):
        """Start the process that restores the setting when this one ends without releasing."""
        argv = [ sys.executable, "-m", "cosa.repo.symindex.model_server_power", "--watch", pid, started,
                 "--folder", str( self.folder ), "--service", f"{self.service.region}/{self.service.name}" ]
        with open( self.folder / LOG_NAME, "a", encoding="utf-8" ) as log:
            self._spawn( argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True )

    def _wait( self, ready ):
        """Call ready() until it returns, or raise PowerError after READY_SECONDS."""
        errors = []

        def answered():
            """Ask once; keep what the failure said."""
            try: ready()
            except ( RuntimeError, OSError ) as error:
                errors.append( error )
                return False
            return True

        if not poll_until( answered, READY_SECONDS, READY_PAUSE, sleep=self._sleep, clock=self._clock ):
            raise PowerError( f"the model server did not answer within {READY_SECONDS} seconds of being switched on: {errors[ -1 ]}" )

    def release( self ):
        """
        Give up this process's hold, and restore the setting when it was the last one.

        Ensures:
            - returns one line saying what was done, or None when there was nothing to restore

        Raises:
            - PowerError when the setting cannot be restored; the state still says so, for a later repair
        """
        self.acquired = False
        return self._restore( str( os.getpid() ) )

    def pending( self ):
        """Say whether a switch-on nobody confirmed is still being watched for."""
        try: state = json.loads( ( self.folder / STATE_NAME ).read_text( encoding="utf-8" ) )
        except FileNotFoundError: return False
        return "asked" in state and state[ "found_off" ]

    def repair( self ):
        """Restore the setting when no build is left; release describes the answer."""
        return self._restore( None )

    def _restore( self, leaving ):
        """
        Drop the leaving holder, and switch off a server a build switched on and nobody holds.

        Ensures:
            - a setting somebody changed to something other than ON_COUNT instances is left alone and named
            - after an unconfirmed switch-on, "off" is sent even to a server that reads off, and the record
              is kept until LATE_SECONDS have passed since the switch-on was asked for
        """
        if not ( self.folder / STATE_NAME ).exists(): return None
        with self._locked() as state:
            state[ "holders" ].pop( leaving, None )
            self._save( state )
            said = self._settle( state )
        return said

    def _settle( self, state ):
        """Do _restore's work on the locked state, and give its answer."""
        if not state[ "found_off" ]: return None
        if state[ "holders" ]: return f"model server: left on for {len( state[ 'holders' ] )} other build(s)"
        now  = self.service.read()
        late = "asked" in state
        if is_off( now ) and not late:
            said = "model server: it is off, as it was found"
        elif is_off( now ) or now == ( "manual", ON_COUNT ):
            self.service.set_instances( 0 )
            if not self.is_off(): raise PowerError( f"the model server is still on after switching it off; it reads {self.service.read()}" )
            said = "model server: switched off again, as it was found"
        else:
            said = f"model server: somebody changed the setting to {now} during the build, so it is left as it is"
        if late and self._now() - state[ "asked" ] < LATE_SECONDS and is_off( self.service.read() ):
            said = "model server: switched off; the switch-on was never confirmed, so it will be checked again"
        else:
            state[ "found_off" ] = False
            state.pop( "asked", None )
        self._save( state )
        self._log( said )
        return said


def serves( url, name ):
    """
    Say whether an embeddings upstream address is the named service on Cloud Run.

    Ensures:
        - returns True only for a host under run.app whose name starts with the service name and a hyphen
    """
    host = urllib.parse.urlparse( url ).hostname if url else None
    return bool( host ) and host.endswith( ".run.app" ) and host.startswith( f"{name}-" )


class PoweredClient:
    """
    The embeddings client, switching the server on only when a text is about to be embedded.

    It switches only when client.upstream() names this Power's service; otherwise it passes calls through, and a
    switched-off answer is re-raised naming the setting.
    """

    def __init__( self, client, power, log=print ):
        """
        Wrap a client.

        Requires:
            - client has embed( texts, content_type, role ), info() and upstream()
            - power is a Power, or None when the settings name no service
        """
        self._client   = client
        self.power     = power
        self._log      = log
        self._upstream = None
        self._asked    = False

    def upstream( self ):
        """
        Give the address the app server sends embeds to, asked once.

        Ensures:
            - returns None when it cannot say
            - when a service is configured and nothing will be switched, one line says why: no such route,
              unreachable, another error, embeds by itself, or another host
        """
        if self._asked: return self._upstream
        self._asked = True
        why = None
        try:
            self._upstream = self._client.upstream()
        except OSError as error:
            why = f"the app server could not be reached: {error}"
        except ( RuntimeError, ValueError, KeyError ) as error:
            missing = "answered 404" in str( error )
            why = f"the app server has no upstream route yet, so it runs older code: {error}" if missing else f"the app server could not say where it embeds: {error}"
        else:
            if self._upstream is None: why = "the app server embeds by itself"
            elif self.power is not None and not serves( self._upstream, self.power.service.name ): why = f"the app server embeds through another host, {self._upstream}"
        if why is not None and self.power is not None: self._log( f"model server: nothing will be switched, because {why}" )
        return self._upstream

    def switches( self ):
        """Say whether this job's embeds go to the service it can switch."""
        return self.power is not None and serves( self.upstream(), self.power.service.name )

    def switch_on( self ):
        """Make sure the server is on, for a caller that needs engines before it has a text."""
        if self.switches() and not self.power.acquired: self.power.acquire( self._client.info )

    def _named( self, call, *args ):
        """Run a client call, naming the setting if a server this job cannot switch is off."""
        try:
            return call( *args )
        except RuntimeError as error:
            if SWITCHED_OFF not in str( error ) or self.switches(): raise
            named = None if self.power is None else f"{self.power.service.region}/{self.power.service.name}"
            raise PowerError( f"this job did not switch the model server on: `{SERVICE_KEY}` in lupin-app.ini names {named}, and the app server embeds through {self.upstream()}. {error}" )

    def embed( self, texts, content_type, role ):
        """Embed texts, after making sure the server is on."""
        self.switch_on()
        return self._named( self._client.embed, texts, content_type, role )

    def info( self ):
        """
        Read the service's info body without switching anything on.

        Raises:
            - ServerOff when this job can switch the server, has not, and it is switched off
            - PowerError naming the setting when it is switched off and this job cannot switch it
        """
        if self.switches() and not self.power.acquired and self.power.is_off():
            raise ServerOff( f"{SWITCHED_OFF} (Cloud Run manual scaling, 0 instances), not slow" )
        return self._named( self._client.info )


def read_setting():
    """
    Read the service setting from lupin-app.ini.

    Ensures:
        - returns the text of SERVICE_KEY, or "" when it is absent or cannot be read
    """
    from cosa.repo.symindex import librarian_tick                       # imported here: it loads much more than this module needs
    return str( librarian_tick.read_value( SERVICE_KEY ) or "" )


def from_config( read=read_setting, log=print, runner=subprocess.run, folder=None ):
    """
    Build the Power for the configured service, or None when none is configured.

    Requires:
        - read() returns "region/service" or ""

    Ensures:
        - returns None for an empty setting
        - the state folder is folder, or FOLDER_REL under the home folder

    Raises:
        - PowerError when the value is not region/service
    """
    named = read().strip()
    if not named: return None
    parts = named.split( "/" )
    if len( parts ) != 2 or not all( parts ): raise PowerError( f"`{SERVICE_KEY}` must read region/service, got {named!r}" )
    folder = folder or os.path.join( os.path.expanduser( "~" ), FOLDER_REL )
    return Power( CloudRunService( *parts, runner=runner ), folder, log=log )


def wrap( client, log=print ):
    """
    Give a scheduled job its embeddings client.

    Raises:
        - PowerError when the setting is misshaped
    """
    return PoweredClient( client, from_config( log=log ), log=log )


def restore( step, log ):
    """
    Run a release or a repair, and say whether it failed.

    Ensures:
        - returns None when step() worked, else the failure text, which is also logged
    """
    try: step()
    except PowerError as error:
        log( f"the model server may still be on and billed: {error}" )
        return str( error )
    return None


def finish( client ):
    """
    Give up a wrapped client's hold after its last embed; any other client is left alone.

    Raises:
        - PowerError when the setting cannot be restored
    """
    if isinstance( client, PoweredClient ) and client.power is not None and client.power.acquired: client.power.release()


def repair( client, log=print ):
    """Repair what a dead job left before this job starts; restore describes the answer."""
    if not isinstance( client, PoweredClient ) or client.power is None: return None
    return restore( client.power.repair, log )


def watch( power, pid, started, sleep=time.sleep ):
    """
    Wait for a build to end, then repair what it left.

    Ensures:
        - returns 0 once repair() has run and no unconfirmed switch-on is left to check
        - returns 1 after REPAIR_TRIES failures; each failure is logged
    """
    while process_started( pid ) == started: sleep( WATCH_PAUSE )
    failures = 0
    while failures < REPAIR_TRIES:
        try:
            power.repair()
            if not power.pending(): return 0
        except PowerError as error:
            failures += 1
            print( f"model server: restore attempt {failures} of {REPAIR_TRIES} failed, and it may still be on and billed: {error}", flush=True )
        sleep( REPAIR_PAUSE )
    return 1


def main( argv=None, read=read_setting ):
    """
    Watch a build, or with no --watch repair now.

    Ensures:
        - --service overrides the setting in lupin-app.ini
        - returns 0 when there is nothing left to restore, 1 when restoring failed or no service is configured
    """
    parser = argparse.ArgumentParser( prog="python -m cosa.repo.symindex.model_server_power", description=__doc__.split( "\n\n" )[ 0 ] )
    parser.add_argument( "--watch", nargs=2, metavar=( "PID", "STARTED" ) )
    parser.add_argument( "--folder" )
    parser.add_argument( "--service" )
    args = parser.parse_args( argv )
    try:
        power = from_config( ( lambda: args.service ) if args.service else read, folder=args.folder )
        if power is None: raise PowerError( f"`{SERVICE_KEY}` is not set" )
        if args.watch: return watch( power, *args.watch )
        print( power.repair() or "model server: nothing to repair" )
    except PowerError as error:
        print( f"model server: {error}", file=sys.stderr )
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
