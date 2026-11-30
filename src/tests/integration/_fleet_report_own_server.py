"""
A private, killable server for the fleet report tests, with no lifespan run.

By default it serves only the production fleet report router. With FLEET_REPORT_REAL_APP
set it serves the app from lupin_app.main, so the registration there is exercised.
No models, daemons or MCP start, so nothing touches a GPU or the fleet.
The test sets the database in the DB_* variables before launch. FAKE_ARBITER_URL
names the fleet state the router reads, so the live arbiter is never asked.
"""

import os
import sys
import time

_lupin_root = os.environ.get( "LUPIN_ROOT" )
if _lupin_root is None:
    raise RuntimeError( "LUPIN_ROOT not set — export LUPIN_ROOT=/path/to/project" )
_src_path = os.path.join( _lupin_root, "src" )
if _src_path not in sys.path:
    sys.path.insert( 0, _src_path )

import uvicorn
from fastapi import FastAPI

from cosa.rest.dependencies.config import get_config_manager
from cosa.rest.routers import fleet_reports


def _hold_the_store( hold_dir ):
    """
    Make saving a report block, as a slow database would, until the test releases it.

    Ensures:
        - writes hold_dir/entered, then waits for hold_dir/release, for 30 seconds at most
    """
    from cosa.rest.db.repositories.seat_report_repository import SeatReportRepository
    save = SeatReportRepository.save_latest

    def held( self, *args, **kwargs ):
        open( os.path.join( hold_dir, "entered" ), "w" ).close()
        deadline = time.monotonic() + 30
        while not os.path.exists( os.path.join( hold_dir, "release" ) ) and time.monotonic() < deadline:
            time.sleep( 0.05 )
        return save( self, *args, **kwargs )

    SeatReportRepository.save_latest = held


def _wire_refresh( main ):
    """
    Give the real app what its lifespan would, as far as sending a direct message needs.

    Ensures:
        - the config manager and the notification queue are set on lupin_app.main
        - the refresh reply limit is 4 seconds, so a test can wait it out
    """
    from cosa.config.configuration_manager import ConfigurationManager
    from cosa.rest.notification_fifo_queue import NotificationFifoQueue

    main.config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    if getattr( main.websocket_manager, "config_mgr", None ) is None:
        main.websocket_manager.config_mgr = main.config_mgr
    main.jobs_notification_queue = NotificationFifoQueue(
        websocket_mgr=main.websocket_manager, emit_enabled=True, debug=False, verbose=False, fcm_wake_service=None )
    get_config_manager().set_config( "fleet map refresh reply timeout seconds", 4 )


def build_app():
    """
    Build the app to serve, pointed at the fake arbiter.

    Requires:
        - FAKE_ARBITER_URL is set

    Ensures:
        - with FLEET_REPORT_REAL_APP set, returns lupin_app.main.app exactly as that module built it
        - otherwise returns an app that serves only the router's own paths
    """
    get_config_manager().set_config( "arbiter vigilance state url", os.environ[ "FAKE_ARBITER_URL" ] )
    # Longer than any wait in the tests, so a held arbiter cannot time out and hide a blocked server.
    get_config_manager().set_config( "arbiter vigilance state timeout seconds", 25 )
    if os.environ.get( "FLEET_REPORT_HOLD_DIR" ):
        _hold_the_store( os.environ[ "FLEET_REPORT_HOLD_DIR" ] )
    if os.environ.get( "FLEET_REPORT_REAL_APP" ):
        import lupin_app.main
        if os.environ.get( "FLEET_REPORT_REFRESH" ):
            _wire_refresh( lupin_app.main )
        return lupin_app.main.app
    app = FastAPI( title="fleet-report-own-server" )
    app.include_router( fleet_reports.router )
    return app


if __name__ == "__main__":
    uvicorn.run( build_app(), host="127.0.0.1", port=int( os.environ[ "PORT" ] ), log_level="warning", lifespan="off" )
