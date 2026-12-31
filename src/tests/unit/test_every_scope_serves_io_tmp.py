"""
The doc viewer serves io/tmp/ in every project the settings register, for reading only.

Link policy puts one-off reports in io/tmp/. A project without a `.docview.yml` takes its whitelist from
the `allowed prefixes` setting, and most name `src/` only, so a report link answered 400.

Each case builds the scopes from the real settings file and asks the viewer's own resolver. Only the
project roots are swapped for scratch folders.

Uploads write into another repository, so their allowed folders are unchanged.

Venue: :7999-eligible. No server, every write under tmp_path.
"""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from cosa.config.configuration_manager import ConfigurationManager
from cosa.rest.routers._scope_registry import build_scope_registry
from cosa.rest.auth_middleware import require_admin
from cosa.rest.routers import docs_files
from cosa.rest.routers.docs_files import _resolve_scoped

REPORT = "io/tmp/2026.12.08-status-short.md"


def shipped_settings():
    """Ensures: returns the ConfigurationManager for this checkout's settings file."""
    return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def registered_projects():
    """Ensures: returns every project name the settings register."""
    return [ n.strip() for n in shipped_settings().get( "external repos", return_type="list-string" ) if n.strip() ]


class SettingsWithScratchRoots:
    """The shipped settings, except that each project's `path` is a scratch folder."""

    def __init__( self, config_mgr, roots ):
        self.config_mgr = config_mgr
        self.roots      = roots

    def get_keys( self ):
        return self.config_mgr.get_keys()

    def get( self, key, **kwargs ):
        for name, root in self.roots.items():
            if key == f"external repo {name} path": return root
        return self.config_mgr.get( key, **kwargs )


def scratch_registry( tmp_path, manifest=None ):
    """Ensures: returns every registered scope on a scratch root, with `manifest` if given."""
    roots = { }
    for name in registered_projects():
        for rel in [ REPORT, "io/tmp/.env", "io/tmpfile.md", "io/other/notes.md" ]:
            target = tmp_path / name / rel
            target.parent.mkdir( parents=True, exist_ok=True )
            target.write_text( "# probe\n", encoding="utf-8" )
        if manifest is not None: ( tmp_path / name / ".docview.yml" ).write_text( manifest, encoding="utf-8" )
        roots[ name ] = str( tmp_path / name )
    return build_scope_registry( SettingsWithScratchRoots( shipped_settings(), roots ) )


def refusal( registry, path ):
    """Ensures: returns the resolver's refusal text for `path`, or None when it resolves."""
    try:
        _resolve_scoped( path, registry )
    except HTTPException as e:
        return e.detail
    return None


# A manifest that names other folders only, and one that names none at all.
MANIFESTS = {
    "no manifest"     : None,
    "src only"        : "version: 1\nallowed_prefixes:\n  - src/\n",
    "empty whitelist" : "version: 1\nallowed_prefixes: []\n",
}


@pytest.mark.parametrize( "manifest", list( MANIFESTS.values() ), ids=list( MANIFESTS ) )
def test_every_registered_scope_serves_a_report_under_io_tmp( tmp_path, manifest ):
    registry = scratch_registry( tmp_path, manifest )
    assert len( registered_projects() ) > 10 and sorted( registry ) == sorted( registered_projects() )

    refused = { name: refusal( registry, f"{name}/{REPORT}" ) for name in registry }
    assert { name: why for name, why in refused.items() if why } == { }
    assert [ refusal( registry, f"{name}/io/tmp" ) for name in registry ] == [ None ] * len( registry )


def test_every_registered_scope_still_refuses_a_secrets_file_under_io_tmp( tmp_path ):
    registry = scratch_registry( tmp_path )
    assert { refusal( registry, f"{name}/io/tmp/.env" ) for name in registry } == { "Path matches secrets blocklist" }


def test_every_registered_scope_gains_io_tmp_and_nothing_beside_it( tmp_path ):
    registry = scratch_registry( tmp_path, MANIFESTS[ "empty whitelist" ] )
    for name in registry:
        for rel in [ "io/tmpfile.md", "io/other/notes.md" ]:
            assert refusal( registry, f"{name}/{rel}" ) == f"Path not in scope whitelist: {rel}"


def test_a_link_in_io_tmp_cannot_reach_a_folder_the_whitelist_refuses( tmp_path ):
    registry = scratch_registry( tmp_path, MANIFESTS[ "src only" ] )
    name     = registered_projects()[ 0 ]
    ( tmp_path / name / "io" / "tmp" / "away.md" ).symlink_to( tmp_path / name / "io" / "other" / "notes.md" )
    assert refusal( registry, f"{name}/io/tmp/away.md" ) == "Path not in scope whitelist: io/tmp/away.md"


def upload_client( monkeypatch, registry ):
    """Ensures: returns an admin client for the real upload route over `registry`."""
    monkeypatch.setattr( docs_files, "_upload_registry", lambda: registry )
    app = FastAPI()
    app.include_router( docs_files.router )
    app.dependency_overrides[ require_admin ] = lambda: { "email": "admin@example.com" }
    return TestClient( app )


def upload( client, folder ):
    """Ensures: uploads a small markdown file into `folder` and returns the response."""
    return client.post( "/api/docs/upload", data={ "dir": folder }, files={ "file": ( "new.md", b"# new\n", "text/markdown" ) } )


def test_every_registered_scope_refuses_an_upload_into_io_tmp_unless_its_whitelist_names_it( tmp_path, monkeypatch ):
    registry = scratch_registry( tmp_path, MANIFESTS[ "src only" ] )
    client   = upload_client( monkeypatch, registry )
    for name in registry:
        answer = upload( client, f"{name}/io/tmp" )
        assert ( answer.status_code, answer.json()[ "detail" ] ) == ( 400, "Path not in scope whitelist: io/tmp" ), name
        assert not ( tmp_path / name / "io" / "tmp" / "new.md" ).exists()


def test_an_upload_through_a_link_in_src_cannot_land_in_io_tmp( tmp_path, monkeypatch ):
    registry = scratch_registry( tmp_path, MANIFESTS[ "src only" ] )
    name     = registered_projects()[ 0 ]
    ( tmp_path / name / "src" ).mkdir()
    ( tmp_path / name / "src" / "drop" ).symlink_to( tmp_path / name / "io" / "tmp" )
    assert upload( upload_client( monkeypatch, registry ), f"{name}/src/drop" ).status_code == 400
    assert not ( tmp_path / name / "io" / "tmp" / "new.md" ).exists()


def test_an_upload_into_io_tmp_still_works_where_the_whitelist_names_it( tmp_path, monkeypatch ):
    registry = scratch_registry( tmp_path, "version: 1\nallowed_prefixes:\n  - io/tmp/\n" )
    name     = registered_projects()[ 0 ]
    assert upload( upload_client( monkeypatch, registry ), f"{name}/io/tmp" ).status_code == 201
    assert ( tmp_path / name / "io" / "tmp" / "new.md" ).read_bytes() == b"# new\n"
