"""
Candidate search router: the resident search of the reuse-lookup candidate stage.

    PUT  /api/reuse-candidates/stage    hold the entries of one index under a key
    POST /api/reuse-candidates/search   rank a need against a held stage and the stored vectors

The caller uploads the index entries once, then searches by key.
This process builds the BM25 indexes once and keeps the matrices memory-mapped between lookups.
A vectors folder must sit under the reuse-review data directory of this server, or under an extra root.
A named failure answers { error, detail }. The status says what to do next:
upload again (409), fix the request (422), or stop (403, 503).
"""
import os
import threading
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from cosa.repo.symindex import paths as sx_paths
from cosa.repo.symindex.candidates import errors as ce
from cosa.repo.symindex.candidates import resident as resident_search
from cosa.repo.symindex.candidates import storage_paths
from cosa.repo.symindex.candidates.errors import CandidateError
from cosa.repo.symindex.candidates.resident import ResidentSearch
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt

router = APIRouter( prefix="/api/reuse-candidates", tags=[ "reuse-candidates" ] )

ROOT_VARIABLE = "LUPIN_REUSE_REVIEW_DATA_ROOT"
EXTRA_ROOTS_VARIABLE = "LUPIN_REUSE_REVIEW_EXTRA_ROOTS"      # only the search reads it
STATUS_OF = { ce.BAD_STAGE_UPLOAD: 422, "BAD_SEARCH_REQUEST": 422, ce.STAGE_UNKNOWN: 409, ce.VECTOR_SET_REPLACED: 409, ce.PATH_REFUSED: 403 }
SERVICE_UNAVAILABLE = 503

_held = { "search": None }
_make = threading.Lock()


class StageUpload( BaseModel ):
    """The entries of one index, its purpose lines and fusion constants, under the caller's key."""

    key      : str
    entries  : List[ Dict[ str, Any ] ]
    purposes : Optional[ Dict[ str, str ] ] = None
    fusion   : Optional[ Dict[ str, int ] ] = None


def data_root():
    """
    Name the folder a vectors folder must sit under.

    Ensures:
        - returns the value of LUPIN_REUSE_REVIEW_DATA_ROOT when it is set, so a container that mounts the host's folder
          at the host's own path can name that path, which is the one a client sends
        - otherwise returns the reuse-review data directory of this server's repository, as a string
    """
    if os.environ.get( ROOT_VARIABLE, "" ).strip(): return os.environ[ ROOT_VARIABLE ].strip()
    import cosa.utils.util as du
    from cosa.repo.symindex.paths import data_dir
    return str( data_dir( du.get_project_root() ) )


def extra_roots( environ=None ):
    """
    Name the further folders a vectors folder may sit under, for the search alone.

    Requires:
        - environ is a mapping, or None for os.environ

    Ensures:
        - returns the folders of LUPIN_REUSE_REVIEW_EXTRA_ROOTS, separated by the path separator, in order
        - an unset or blank variable and an empty part give no folder

    Raises:
        - CandidateError PATH_REFUSED for a folder that is not absolute, which would resolve against the server's own folder
    """
    value = ( os.environ if environ is None else environ ).get( EXTRA_ROOTS_VARIABLE, "" )
    roots = tuple( part.strip() for part in value.split( os.pathsep ) if part.strip() )
    for root in roots:
        if not os.path.isabs( root ): raise CandidateError( ce.PATH_REFUSED, f"{EXTRA_ROOTS_VARIABLE} holds {root!r}, which is not an absolute path" )
    return roots


def published_repo_count( config=None ):
    """
    Count the registered repos the search may be asked about.

    Requires:
        - config is a ConfigurationManager, or None to build one

    Ensures:
        - counts each name in `external repos` whose `external repo <name> path` passes index_readable:
          a Lupin tree, or a repo with a published index
        - returns at least 1

    Raises:
        - CandidateError when the configuration or the data subfolder key cannot be read
    """
    config = storage_paths.build_config() if config is None else config
    names  = sx_paths.registered_repo_names( config )
    paths  = [ config.get( f"external repo {name} path", silent=True ) for name in names ]
    return max( 1, sum( 1 for path in paths if path and sx_paths.index_readable( path, names ) ) )


def resident():
    """
    Return the one resident search of this process, made on first use.

    Ensures:
        - the same object on every call, so held stages and vector sets are shared across requests
        - it reads vectors under data_root() and under each extra root
        - it holds MAX_STAGES stages and MAX_VECTOR_SETS vector sets for each repo published_repo_count finds
        - the count is taken once, so a repo published later needs a restart to get its own room

    Raises:
        - CandidateError as extra_roots and published_repo_count do, with nothing held
    """
    with _make:
        if _held[ "search" ] is None:
            roots, repos = extra_roots(), published_repo_count()
            _held[ "search" ] = ResidentSearch( data_root(), extra_roots=roots, max_stages=resident_search.MAX_STAGES * repos,
                                                max_vector_sets=resident_search.MAX_VECTOR_SETS * repos )
        return _held[ "search" ]


def failure( error ):
    """
    Turn a candidate error into its response.

    Ensures:
        - the body is { error, detail } with the error's code
        - the status is the one STATUS_OF names, and 503 for any other code
    """
    return JSONResponse( status_code=STATUS_OF.get( error.code, SERVICE_UNAVAILABLE ), content={ "error": error.code, "detail": error.detail } )


@router.put( "/stage", summary="Hold a stage", description="Build the BM25 indexes for uploaded entries and hold them under a key." )
def put_stage( upload: StageUpload, authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ] = None ):
    """
    Hold one stage.

    Ensures:
        - answers { key, entries } when the stage is held, or the named error of the upload
    """
    try:
        return resident().put_stage( upload.key, upload.entries, upload.purposes, upload.fusion )
    except CandidateError as e:
        return failure( e )


@router.post( "/search", summary="Search a held stage", description="Rank a need against a held stage and the stored vectors, and return the shortlist." )
def search( request: Dict[ str, Any ], authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ] = None ):
    """
    Run one search.

    Ensures:
        - answers the shortlist body of the search process, or the named error of the search
    """
    try:
        return resident().search( request )
    except CandidateError as e:
        return failure( e )
