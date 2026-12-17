"""
The candidate stage as the lookup sees it: one need in, one shortlist of entry ids out.

The cosa-voice process cannot import numpy, so the search runs on the Lupin server (the
resident search). This module redacts nothing and ranks nothing. It gets the query vectors from
the cache or the embeddings endpoints and builds the wiki list. It uploads the entries once per
index and asks for the shortlist by key. A failure is a named CandidateError and never a silent sweep.
"""
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

from cosa.repo.symindex.candidates import freshness as fr
from cosa.repo.symindex.candidates import search as cs_search
from cosa.repo.symindex.candidates import vector_store as vs
from cosa.repo.symindex.candidates import wiki_list
from cosa.repo.symindex.candidates.errors import CandidateError
from cosa.utils.http_json import send_json
from lupin_mcp.reuse_needset import expansion_replay

CANDIDATE_SEARCH_FAILED = "CANDIDATE_SEARCH_FAILED"
QUERY_VECTOR_MISSING    = "QUERY_VECTOR_MISSING"
VECTOR_SET_REPLACED     = "VECTOR_SET_REPLACED"
EMPTY_NEED              = "EMPTY_NEED"
STAGE_UNKNOWN           = "STAGE_UNKNOWN"
STAGE_VERSION           = "1"
DEFAULT_K               = 128
DEFAULT_ARM             = "B1"          # Rick ruled B1 (row fcbc72d3); the INI key `reuse candidate shortlist arm` overrides it
ARMS                    = { "B1": ( "concat", ), "B2": ( "prose", "code" ), "B2w": ( "prose", "code" ) }     # the matrices each arm asks about
WIKI_ARMS               = ( "B2w", )
TIMEOUT_SECONDS         = 60
SET_TRIES               = 4             # searches one lookup may make when other lookups keep replacing the shared vector set
SET_PAUSE_SECONDS       = 0.05          # the wait before another try; the two renames that replace the set take far less
SWAP_FAILURES           = ( VECTOR_SET_REPLACED, vs.VECTOR_SET_UNAVAILABLE, vs.VECTOR_SET_CORRUPT )      # how a set replaced during the search or its load looks


def canonical( obj ):
    """Ensures: returns sorted-key JSON with no spaces after separators."""
    return json.dumps( obj, sort_keys=True, separators=( ",", ":" ), ensure_ascii=True )


class CandidateStage:
    """
    The client of the resident search for one vector set, query cache and purpose file.

    Requires:
        - base_url is the Lupin server's URL, api_key its X-API-Key value
        - vectors_dir holds the live vector set, as the server sees the same path
        - embed_client has embed( texts, content_type, role ) and info()
        - arm is one of the names in the arms tuple, and K a positive integer
        - refresher is None, or a function with no arguments that runs the incremental vector build under the build lock
        - expander is None, or a function that takes the ranking text and returns { paraphrases, identifiers } or None; None keeps every lookup as it was
        - protected_head is None or a count: the plain need's own first protected_head ids stay in an expanded shortlist; it changes nothing without an expansion

    Ensures:
        - holds no state between lookups except the fact that a stage key was uploaded
    """

    def __init__( self, base_url, api_key, vectors_dir, query_cache_dir, embed_client, purposes_path=None, K=DEFAULT_K, arm=DEFAULT_ARM,
                  fusion=None, timeout=TIMEOUT_SECONDS, urlopen=urllib.request.urlopen, refresher=None, expander=None, protected_head=None ):
        """Hold the endpoints, folders and settings, and check the arm and K."""
        if arm not in ARMS: raise ValueError( f"arm must be one of {sorted( ARMS )}, got {arm!r}" )
        if not isinstance( K, int ) or isinstance( K, bool ) or K < 1: raise ValueError( f"K must be a positive integer, got {K!r}" )
        self.base_url, self.api_key = base_url.rstrip( "/" ), api_key
        self.vectors_dir, self.query_cache_dir = str( vectors_dir ), str( query_cache_dir )
        self.embed_client, self.purposes_path = embed_client, purposes_path
        self.K, self.arm, self.fusion = K, arm, fusion
        self.timeout, self._urlopen = timeout, urlopen
        self._uploaded = set()
        self._refresher = refresher
        self._expander  = expander
        self._protected_head = protected_head

    def freshen( self, index_manifest ):
        """
        Bring the live vector set up to the index before a lookup, when it is behind.

        Requires:
            - index_manifest is the index generation's manifest name, from freshness.index_manifest
            - a refresher was given

        Ensures:
            - returns { state: "fresh" } and runs nothing when the set's build info names this index manifest
            - otherwise runs the refresher once, and returns { state: "refreshed" } when it finishes
            - a refresher that fails with a named candidate error, a bad root, an operating-system error or a runtime error
              returns { state: "stale", error: <the failure> }; the lookup then answers from the set on disk
            - a set with no build info counts as behind
        """
        info = fr.read_build_info( self.vectors_dir )
        if info is not None and info[ "index_manifest" ] == index_manifest: return { "state": "fresh" }
        try:
            self._refresher()
        except ( CandidateError, ValueError, OSError, RuntimeError ) as e:
            return { "state": "stale", "error": f"{type( e ).__name__}: {e}" }
        return { "state": "refreshed" }

    def manifest( self ):
        """
        Read the live vector set's manifest and check that it hashes to itself.

        Ensures:
            - returns the manifest mapping

        Raises:
            - CandidateError VECTOR_SET_UNAVAILABLE when there is no manifest
            - CandidateError VECTOR_SET_CORRUPT when the manifest does not hash to its manifest_hash
        """
        path = pathlib.Path( self.vectors_dir ) / vs.MANIFEST_FILE
        try:
            manifest = json.loads( path.read_text( encoding="utf-8" ) )
        except OSError as e:
            raise CandidateError( vs.VECTOR_SET_UNAVAILABLE, f"no manifest in {self.vectors_dir}: {e}" )
        except ValueError as e:
            raise CandidateError( vs.VECTOR_SET_CORRUPT, f"the manifest is not JSON: {e}" )
        if vs.manifest_hash( manifest ) != manifest.get( "manifest_hash" ):
            raise CandidateError( vs.VECTOR_SET_CORRUPT, "the manifest does not hash to its manifest_hash" )
        return manifest

    def _manifest_after_swap( self, once ):
        """
        Read the manifest, trying again while the set is between the two renames of a replacement.

        Requires:
            - once is True for a replay, which reads one time only

        Ensures:
            - returns what manifest returns, after at most SET_TRIES reads with a pause between them

        Raises:
            - CandidateError VECTOR_SET_UNAVAILABLE when every read found no manifest
            - CandidateError VECTOR_SET_CORRUPT at once, because the manifest is one file and is never half replaced
        """
        for _ in range( 0 if once else SET_TRIES - 1 ):
            try: return self.manifest()
            except CandidateError as e:
                if e.code != vs.VECTOR_SET_UNAVAILABLE: raise
            time.sleep( SET_PAUSE_SECONDS )
        return self.manifest()

    def _vectors( self, ranking_text, manifest, cache_only ):
        """
        Return the query vectors the arm asks about.

        Ensures:
            - with cache_only, a vector that is not cached under this manifest hash is QUERY_VECTOR_MISSING and nothing is embedded
            - otherwise the vectors come from the cache or from the embeddings endpoints, as query_vectors does
            - returns { matrix name: vector } for the arm's matrices only
        """
        if cache_only:
            path = pathlib.Path( self.query_cache_dir ) / f"{vs.query_key( ranking_text )}.json"
            try:
                stored = json.loads( path.read_text( encoding="utf-8" ) )
                held   = stored[ "manifest_hash" ] == manifest[ "manifest_hash" ]
                every  = stored[ "vectors" ]
            except ( OSError, ValueError, KeyError ):
                held, every = False, None
            if not held: raise CandidateError( QUERY_VECTOR_MISSING, f"no cached query vector for {vs.query_key( ranking_text )[ :12 ]} under this vector set" )
        else:
            every = vs.query_vectors( ranking_text, self.embed_client, self.query_cache_dir, manifest )
        return { name: every[ name ] for name in ARMS[ self.arm ] }

    def _call( self, method, path, body ):
        """
        Send one JSON request to the resident search.

        Ensures:
            - returns ( status, parsed body ) for any HTTP answer, including an error status

        Raises:
            - CandidateError CANDIDATE_SEARCH_FAILED when the server cannot be reached or answers something that is not JSON
        """
        try:
            status, text, _ = send_json( self.base_url + path, canonical( body ), headers={ "X-API-Key": self.api_key or "" },
                                         timeout=self.timeout, method=method, opener=self._urlopen )
            try: return status, json.loads( text )
            except ValueError:
                if status >= 400: raise CandidateError( CANDIDATE_SEARCH_FAILED, f"the server answered {status} with a body that is not JSON" )
                raise
        except ( urllib.error.URLError, OSError, ValueError ) as e:
            raise CandidateError( CANDIDATE_SEARCH_FAILED, f"{type( e ).__name__}: {e}" )

    def _stage_key( self, index_sha, entries, purposes ):
        """Ensures: returns the key that holds an index, its purposes and the fusion constants."""
        return hashlib.sha256( canonical( { "v": STAGE_VERSION, "index_sha": index_sha, "entries": len( entries ),
                                            "purposes": hashlib.sha256( canonical( purposes ).encode( "utf-8" ) ).hexdigest(), "fusion": self.fusion } ).encode( "utf-8" ) ).hexdigest()[ :32 ]

    def shortlist( self, ranking_text, entries, index_sha, pages, exclude_id=None, cache_only=False, wiki_ids=None, K=None, index_manifest=None, expansion=None, protected_head=None, refresh=True ):
        """
        Choose the candidates for a need.

        Requires:
            - ranking_text is the redacted need with its redacted spans removed
            - entries are the sendable index entries, each with an id and a pin
            - index_sha identifies those entries, and pages is the list page_candidates returns
            - wiki_ids is None, or the wiki list a receipt recorded, which then replaces the one built from pages
            - K is None for the client's own K, or the size of this one shortlist, such as the widened size when the first set sat inside the band
            - index_manifest is None, or the index generation's manifest name; with a refresher and without cache_only it is compared with the set's build info first
            - expansion is None, or the { paraphrases, identifiers } a receipt recorded, which then replaces the expander's answer and is never asked again
            - protected_head is None, or the count a receipt recorded, which then replaces the client's own; a replay (cache_only) given none protects nothing, and never falls back to the client's own
            - refresh is False for a further search of one lookup, which never runs the refresher again

        Ensures:
            - returns { ids, ranking, lists, manifest_hash, embed_models, arm, K, widened, stage_key, wiki, wiki_ids, ranking_hash, freshness }
        - freshness.state is "unchecked" without a refresher, an index manifest or with cache_only; otherwise "fresh", "refreshed" or "stale"
        - a stale answer skips the vector ids the index lost, and freshness holds ids_lost and a note naming the count
            - ids are the shortlist sorted by id, without exclude_id, at most K of them
            - ranking is the fused order of those ids
            - lists names each list that fed the fusion with its size and its first ids
            - the wiki list is used only by the arms that take it
            - with an expander, or a recorded expansion, the paraphrases and the identifier words are searched too and fused with the need's own lists, and the answer holds expansion and protected_head, which is 0 when nothing is protected; with neither, the body, the answer and the keys are those of a lookup without expansion
            - cache_only never calls the expander: it uses the recorded expansion or none
            - an expander that answers None is a lookup without expansion
            - cache_only never embeds and never uploads: it is the replay's read
            - every worktree of a repository shares one vector set, so another lookup may replace it between the manifest read and the search; the search
              is then made again on the set now on disk, at most SET_TRIES times in all, with no second refresh
            - a set missing between the two renames, or failing its own hash because it was replaced during the load, is tried again in the same way
            - the build info is read after the manifest, so a set built from another index is answered from as "stale", and freshness.error says so

        Raises:
            - CandidateError VECTOR_SET_REPLACED when the set was replaced on every try, or once in cache_only mode
            - CandidateError EMPTY_NEED when the ranking text holds no word
            - CandidateError VECTOR_SET_UNAVAILABLE when no manifest is found on any try, or VECTOR_SET_CORRUPT from the manifest
            - CandidateError QUERY_VECTOR_MISSING in cache_only mode
            - CandidateError ENGINE_MISMATCH or ENGINE_NOT_LOADED from the engine check
            - CandidateError CANDIDATE_SEARCH_FAILED for any failure of the call, naming the server's error
        """
        if not ranking_text.strip(): raise CandidateError( EMPTY_NEED, "the need holds no word once the redacted spans are removed" )
        check    = self._refresher is not None and index_manifest is not None and not cache_only
        fresh    = ( self.freshen( index_manifest ) if refresh else { "state": "fresh" } ) if check else { "state": "unchecked" }
        wiki     = ( wiki_list.wiki_ranked_ids( ranking_text, pages ) if wiki_ids is None else list( wiki_ids ) ) if self.arm in WIKI_ARMS else []
        purposes = cs_search.read_purposes( self.purposes_path ) if self.purposes_path is not None and pathlib.Path( self.purposes_path ).is_file() else {}
        key      = self._stage_key( index_sha, entries, purposes )
        K        = self.K if K is None else K
        asked    = K + ( 1 if exclude_id is not None else 0 )
        attempt  = 0
        while True:
            attempt += 1
            manifest = self._manifest_after_swap( cache_only )
            if check:
                info = fr.read_build_info( self.vectors_dir )                                    # read after the manifest: a swap between the two fails the search's hash check
                if info is not None and info[ "index_manifest" ] == index_manifest: fresh = { "state": "refreshed" if fresh[ "state" ] == "refreshed" else "fresh" }
                elif fresh[ "state" ] != "stale": fresh = { "state": "stale", "error": f"{VECTOR_SET_REPLACED}: the set on disk was built from another index" }
            vectors  = self._vectors( ranking_text, manifest, cache_only )
            body     = { "stage_key": key, "need": ranking_text, "K": asked, "vectors_dir": self.vectors_dir, "query_vectors": vectors, "wiki": wiki,
                         "expect_manifest_hash": manifest[ "manifest_hash" ] }
            if attempt == 1 and expansion is None and self._expander is not None and not cache_only: expansion = self._expander( ranking_text )
            if expansion is not None:
                body[ "extra_queries" ] = [ { "need": text, "query_vectors": self._vectors( text, manifest, cache_only ) } for text in expansion_replay.queries_for( ranking_text, expansion )[ 1: ] ]
                if protected_head is None: protected_head = 0 if cache_only else ( self._protected_head or 0 )
                if protected_head: body[ "protect_head" ] = protected_head
            if fresh[ "state" ] == "stale": body[ "skip_lost_ids" ] = True
            status, answer = self._call( "POST", "/api/reuse-candidates/search", body )
            if status == 409 and answer.get( "error" ) == STAGE_UNKNOWN and not cache_only:
                upload = { "key": key, "entries": entries, "purposes": purposes or None, "fusion": self.fusion }
                up_status, up_answer = self._call( "PUT", "/api/reuse-candidates/stage", upload )
                if up_status != 200: raise CandidateError( CANDIDATE_SEARCH_FAILED, f"{up_answer.get( 'error' )}: {up_answer.get( 'detail' )}" )
                status, answer = self._call( "POST", "/api/reuse-candidates/search", body )
            failure = answer.get( "error" ) if status != 200 else None
            swapped = failure in SWAP_FAILURES
            if cache_only or not swapped or attempt == SET_TRIES: break
            time.sleep( SET_PAUSE_SECONDS )
        if status == 409 and answer.get( "error" ) == VECTOR_SET_REPLACED:
            raise CandidateError( VECTOR_SET_REPLACED, answer.get( "detail", "" ) )
        if status != 200: raise CandidateError( CANDIDATE_SEARCH_FAILED, f"{answer.get( 'error' )}: {answer.get( 'detail' )}" )
        if fresh[ "state" ] == "stale":
            lost  = answer[ "ids_lost" ]
            fresh = { **fresh, "ids_lost": lost, "note": f"answered from a stale set, {lost} ids lost" }
        ranking = [ i for i in answer[ "ranking" ] if i != exclude_id ][ :K ]
        lists   = { name: { "size": answer[ "list_sizes" ][ name ], "head": answer[ "lists" ][ name ] } for name in sorted( answer[ "lists" ] ) }
        out = { "ids": sorted( ranking ), "ranking": ranking, "lists": lists, "manifest_hash": answer[ "manifest_hash" ],
                "embed_models": { kind: manifest[ "engines" ][ kind ][ "model" ] for kind in ( "code", "prose" ) },
                "arm": self.arm, "K": K, "widened": False, "stage_key": key, "wiki": len( wiki ), "wiki_ids": wiki,
                "ranking_hash": hashlib.sha256( ranking_text.encode( "utf-8" ) ).hexdigest(), "freshness": fresh }
        if expansion is not None: out[ "expansion" ] = expansion
        if expansion is not None: out[ "protected_head" ] = protected_head
        return out
