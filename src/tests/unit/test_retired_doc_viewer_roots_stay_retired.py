"""
The five roots Rick removed from the file browser stay removed.

The shipped configuration is read. A scope added back to `external repos` reddens here.
So does a leftover `external repo <name> *` key, or a bind in the VM compose file.

Venue: :7999 / AI-discretionary. Pure file reads.
"""
import os
import re

import pytest

import cosa.utils.util as cu

RETIRED = [ "parallel-search", "weil-parallel-search", "weil-nda-drafting-suite", "mcp-and-a2ui-apps", "weil-ge-mcp-server" ]


def _read( relative_path ):
    with open( os.path.join( cu.get_project_root(), relative_path ), encoding="utf-8" ) as handle:
        return handle.read()


def _listed( ini_text ):
    lines = re.findall( r"^external repos\s*=\s*(.+)$", ini_text, re.M )
    return [ name.strip() for line in lines for name in line.split( "," ) ]


@pytest.mark.parametrize( "name", RETIRED )
def test_a_retired_root_is_not_registered( name ):
    listed = _listed( _read( "src/conf/lupin-app.ini" ) )
    assert "lupin" in listed, "the list was not read, so an absence here would prove nothing"
    assert name not in listed


@pytest.mark.parametrize( "name", RETIRED )
@pytest.mark.parametrize( "path", [ "src/conf/lupin-app.ini", "src/conf/lupin-app-splainer.ini" ] )
def test_a_retired_root_leaves_no_key_behind( path, name ):
    text = _read( path )
    assert re.search( r"^external repo lupin path\s*=", text, re.M ), "positive control: the key pattern finds a live scope"
    assert not re.search( rf"^external repo {re.escape( name )} ", text, re.M )


@pytest.mark.parametrize( "name", RETIRED )
def test_the_vm_compose_file_does_not_bind_or_trust_a_retired_root( name ):
    text = _read( "docker-compose.cloud-gpu.yml" )
    assert "/var/external-projects/lupin" in text
    assert f"/{name}\n" not in text
