"""
The resident search's candidate order for ten named queries, pinned before its change.

The entries are real records of the symbol index, cut to the fields the search reads.
The vectors are made from a hash of each id and query name, so no model is needed and no number moves.
The expected rankings are in fixtures/reuse_candidates/pin-expected.json.
The code wrote them before it could read a second repository's vectors.
"""
import hashlib
import json
import pathlib

import numpy as np
import pytest

from cosa.repo.symindex.candidates import resident

FIXTURES = pathlib.Path( __file__ ).parent / "fixtures" / "reuse_candidates"
ENTRIES  = json.loads( ( FIXTURES / "pin-entries.json" ).read_text( encoding="utf-8" ) )
EXPECTED = json.loads( ( FIXTURES / "pin-expected.json" ).read_text( encoding="utf-8" ) )
MATRICES = ( "code", "concat", "prose" )
K        = 24
QUERIES  = {
    "stored-purpose-lines" : "read the stored purpose lines of a file",
    "split-identifier"     : "split an identifier into lowercase words",
    "rank-documents"       : "rank the documents of an index for a query",
    "vector-manifest"      : "name the index generation a vector set is built from",
    "build-lock"           : "hold a lock while a build runs",
    "daily-volume"         : "count the lookups of each day",
    "container-path"       : "translate a host path into the path a container sees",
    "embed-texts"          : "embed texts with a model",
    "trim-lists"           : "cut a long list of ids to its first few",
    "format-share"         : "format a share as a percentage",
}


def numbers( text ):
    """Eight numbers in -1..1 made from a text."""
    return [ ( b - 127.5 ) / 127.5 for b in hashlib.sha256( text.encode( "utf-8" ) ).digest()[ :8 ] ]


class HashedSet:
    """A vector set over the fixture's entries, each row hashed from matrix name and id."""

    def __init__( self ):
        self.ids           = sorted( e[ "id" ] for e in ENTRIES )
        self.matrices      = { m: np.asarray( [ numbers( f"{m}:{i}" ) for i in self.ids ], dtype=np.float32 ) for m in MATRICES }
        self.manifest_hash = "pin"


def rankings( root, allowed_root=None, **options ):
    """The fused ranking of each named query, over a vectors folder under root."""
    folder = root / "vectors"
    folder.mkdir( parents=True, exist_ok=True )
    ( folder / "manifest.json" ).write_text( "{}", encoding="utf-8" )
    held = resident.ResidentSearch( allowed_root or root, lambda _folder: HashedSet(), **options )
    held.put_stage( "pin", ENTRIES )
    return { name: held.search( { "stage_key": "pin", "need": need, "K": K, "vectors_dir": str( folder ),
                                  "query_vectors": { m: numbers( f"{m}?{name}" ) for m in MATRICES } } )[ "ranking" ]
             for name, need in QUERIES.items() }


def test_the_ten_named_queries_rank_the_same_candidates_in_the_same_order( tmp_path ):
    assert rankings( tmp_path ) == EXPECTED


def test_the_pin_tells_the_ten_queries_apart_and_reads_the_vectors():
    assert sorted( EXPECTED ) == sorted( QUERIES ) and len( ENTRIES ) == 40
    assert all( len( ids ) == K and len( set( ids ) ) == K for ids in EXPECTED.values() )
    assert len( { tuple( ids ) for ids in EXPECTED.values() } ) == len( QUERIES )
