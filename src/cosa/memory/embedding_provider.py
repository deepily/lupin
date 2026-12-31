"""
Embedding provider routing layer with performance metrics.

Routes embedding generation to the configured engine:
- "openai" -> existing EmbeddingManager (768 dims via MRL truncation)
- "local"  -> CodeEmbeddingEngine or ProseEmbeddingEngine (768 dims)
- "local" + non-FastAPI process -> HTTP route to /api/embeddings/{generate,batch}

Callers specify content_type="prose" or content_type="code" to route
to the appropriate engine when provider is "local".

Process-aware routing:
    Inside the FastAPI process, which loaded the GPU engine singletons at
    startup, `generate_embedding()` calls those singletons directly. In any
    other process (scripts, tests, CC subagents, MCP), the same call routes
    via HTTP to the FastAPI server's /api/embeddings/{generate,batch}
    endpoints. The server URL is resolved at call time from the
    LUPIN_APP_SERVER_URL environment variable. A test running on the
    :8000 test server therefore hits :8000, not the :7999 dev server.

    The toggle is the class-level flag `_is_in_process_engine_owner`.
    FastAPI's main.py sets it True at startup after the engines are loaded.
    It defaults to False, so no other caller accidentally grabs the GPU.
"""

import os
from threading import Lock
from typing import List, Dict, Any, Optional

import cosa.utils.util as du
import cosa.utils.util_stopwatch as sw
from cosa.config.configuration_manager import ConfigurationManager
from cosa.utils.testing_server import in_testing_server
from cosa.repo.symindex.model_server_power import SWITCHED_OFF


EMBEDDING_ROLES = ( "query", "document" )


class EmbeddingRoleUnsupported( RuntimeError ):
    """
    A role was asked of a service that cannot honour it.

    Only the FastAPI embeddings router takes a role. A call that sets one and
    resolves to lupin-model-server is refused here, so a vector is never built
    with the wrong prefix. It subclasses RuntimeError like its sibling.
    """


class EmbeddingProviderUnreachable( RuntimeError ):
    """
    The embedding service could not be reached at all, a transport failure.

    Raised only after every configured retry and backoff is spent. It means
    the service is not answering: DNS failure, connection refused,
    unroutable host, or a timeout that never completed a request.

    Callers that shrink the request on retry (batch splitters, adaptive
    budgets) must tell "request too large" from "nothing is listening".
    A smaller retry fixes the first. Every retry
    fails the same way on the second, so a splitter would make one doomed
    retry per row.

    It subclasses RuntimeError so every existing `except RuntimeError` and
    `except Exception` caller keeps working. Only callers that want the
    distinction have to ask for it.
    """


def embedding_dimensions( config_mgr ):
    """
    Read the standardized embedding dimension from config.

    Requires:
        - config_mgr is a ConfigurationManager

    Ensures:
        - Returns the "embedding dimensions" value as an int
        - Returns 768 when the key is unset; the default lives here only
    """
    return int( config_mgr.get( "embedding dimensions", default="768" ) )


def init_embedding_table_config( table, debug, verbose ):
    """
    Set the four attributes every embedding-backed table starts with.

    Requires:
        - table is a table instance being constructed
        - LUPIN_CONFIG_MGR_CLI_ARGS names the configuration, as ConfigurationManager needs

    Ensures:
        - table.debug and table.verbose hold the arguments
        - table._config_mgr is a new ConfigurationManager on LUPIN_CONFIG_MGR_CLI_ARGS
        - table._embedding_dim is embedding_dimensions( table._config_mgr )

    Raises:
        - ConfigurationManager errors propagated
    """
    table.debug          = debug
    table.verbose        = verbose
    table._config_mgr    = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    table._embedding_dim = embedding_dimensions( table._config_mgr )


class EmbeddingProvider:
    """
    Routing layer that delegates embedding generation to the configured engine.

    Provides a unified interface for all embedding operations with
    content-type-aware routing and performance metrics collection.

    Config-driven toggling via 'embedding provider' key:
      - "openai" -> existing EmbeddingManager (1536 dims)
      - "local"  -> CodeEmbeddingEngine or ProseEmbeddingEngine (768 dims) when
        running inside the FastAPI process; HTTP route otherwise.
    """

    _instance = None
    _lock     = Lock()

    # Class-level flag controlling local-engine routing. Default False so any
    # process that imports this module routes via HTTP and does NOT lazy-load
    # GPU models. Flipped True only by FastAPI main.py after the in-process
    # engines have been eagerly loaded — ensures the GPU is owned by exactly
    # one process and every other caller HTTP-fetches embeddings from it.
    _is_in_process_engine_owner = False

    @classmethod
    def declare_in_process_engine_owner( cls ):
        """
        Mark this process as the owner of the in-process GPU engine singletons.

        Called by `src/lupin_app/main.py` after the engines finish warmup.
        This process then uses the engines directly. Every other process
        keeps the flag False and routes via HTTP. Idempotent.

        Ensures:
            - Class-level flag is True after this call returns
            - All EmbeddingProvider instances in this process see the change
              (singleton + class-level flag means there's at most one instance
              and it picks up the new value at next routing decision)
        """
        cls._is_in_process_engine_owner = True

    def __new__( cls, debug=False, verbose=False ):
        """
        Create or return singleton instance.

        Requires:
            - Nothing

        Ensures:
            - Returns the single instance of EmbeddingProvider
            - Initializes components only once
        """
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__( cls )
                    cls._instance._initialized = False
        return cls._instance

    def __init__( self, debug=False, verbose=False ):
        """
        Initialize the embedding provider routing layer.

        Requires:
            - LUPIN_CONFIG_MGR_CLI_ARGS environment variable is set

        Ensures:
            - Reads 'embedding provider' from config
            - Lazily initializes the appropriate engine(s)
            - Sets up metrics collection

        Raises:
            - ConfigurationManager errors if env var not set
        """
        if self._initialized:
            return

        self.debug   = debug
        self.verbose = verbose

        self._config_mgr    = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        self._provider      = self._config_mgr.get( "embedding provider", default="openai" ).strip().lower()

        # Lazy engine references
        self._openai_engine = None
        self._code_engine   = None
        self._prose_engine  = None

        # Metrics storage: { "openai_prose": { "count": 0, "total_ms": 0, "min_ms": inf, "max_ms": 0 }, ... }
        self._metrics       = {}
        self._metrics_lock  = Lock()

        if self.debug:
            print( f"EmbeddingProvider initialized: provider={self._provider}" )

        self._initialized = True

    def _get_openai_engine( self ):
        """
        Lazy-load the OpenAI embedding manager.

        Ensures:
            - returns the one cached EmbeddingManager

        Raises:
            - RuntimeError on the testing server, which makes no paid OpenAI call
        """
        if self._openai_engine is None:
            if in_testing_server():
                raise RuntimeError( "OPENAI_REFUSED_ON_TESTING_SERVER: the openai embedding provider is switched off here; use 'embedding provider = local'." )
            from cosa.memory.embedding_manager import EmbeddingManager
            self._openai_engine = EmbeddingManager( debug=self.debug, verbose=self.verbose )
        return self._openai_engine

    def _get_code_engine( self ):
        """Lazy-load the local code embedding engine."""
        if self._code_engine is None:
            from cosa.memory.local_embedding_engine import get_code_engine
            self._code_engine = get_code_engine( debug=self.debug, verbose=self.verbose )
        return self._code_engine

    def _get_prose_engine( self ):
        """Lazy-load the local prose embedding engine."""
        if self._prose_engine is None:
            from cosa.memory.local_embedding_engine import get_prose_engine
            self._prose_engine = get_prose_engine( debug=self.debug, verbose=self.verbose )
        return self._prose_engine

    @staticmethod
    def _resolve_server_url() -> str:
        """
        Resolve the FastAPI server URL at call time, not at module load.

        Reads `LUPIN_APP_SERVER_URL` on every call, so a test on the :8000
        server can retarget HTTP routing without a restart.
        The default is `http://localhost:7999`.

        Ensures:
            - Returns the env value when set and non-empty (stripped)
            - Returns "http://localhost:7999" otherwise
            - Never raises
        """
        url = os.environ.get( "LUPIN_APP_SERVER_URL", "" ).strip()
        return url if url else "http://localhost:7999"

    @staticmethod
    def _resolve_model_server_url() -> Optional[ str ]:
        """
        Resolve the lupin-model-server URL at call time, or None if neither source is set.

        Tries the `LUPIN_MODEL_SERVER_URL` env var, then the `model server url` INI key.
        The INI key covers `docker restart`, which skips compose, so the env var may be unset. Without that fallback the compute path would call itself on the FastAPI fallback URL, compute to compute to compute, until it timed out.
        See: src/rnd/v0.1.7/2026.05.16-model-server-carveout/01-design.md

        Ensures:
            - Returns the env value when set and non-empty
            - Otherwise returns the INI value when set and non-empty
            - Otherwise returns None (legacy FastAPI fallback)
            - Never raises (ConfigurationManager errors caught + None returned)
        """
        url = os.environ.get( "LUPIN_MODEL_SERVER_URL", "" ).strip()
        if url:
            return url
        try:
            from cosa.config.configuration_manager import ConfigurationManager
            cfg = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
            ini = cfg.get( "model server url", default="", silent=True ).strip()
            return ini if ini else None
        except Exception:
            return None

    @staticmethod
    def _http_api_key() -> Optional[str]:
        """
        Load the X-API-Key value used for the model server's embeddings endpoint.

        Not prediction_engine's credential: that one goes to Lupin's server and its
        per-host `api_keys` table. This one goes to the model server, which hashes
        one mounted secret. The name comes from `LUPIN_MODEL_SERVER_API_KEY_NAME`, the same variable the model server reads, so the two ends cannot drift apart when only one is edited.

        Requires:
            - nothing

        Ensures:
            - Returns the API key string if the file is present and readable
            - Returns None if the file is missing or empty
            - Never raises
        """
        try:
            key_name = os.environ.get( "LUPIN_MODEL_SERVER_API_KEY_NAME", "model-server-api" )
            return du.get_api_key( key_name )
        except Exception:
            return None

    @staticmethod
    def _fastapi_api_key() -> Optional[str]:
        """
        Load the X-API-Key value the FastAPI server accepts.

        The model server's key is a different one, and FastAPI answers it with 401.
        The name comes from `LUPIN_FASTAPI_API_KEY_NAME`, and defaults to the key every
        other host-side caller of the FastAPI routes already uses.

        Ensures:
            - Returns the key string if the file is present and readable
            - Returns None if the file is missing or empty
            - Never raises
        """
        try:
            return du.get_api_key( os.environ.get( "LUPIN_FASTAPI_API_KEY_NAME", "notification-api-claude-code-dev" ) )
        except Exception:
            return None

    @classmethod
    def _resolve_http_target( cls, pin_fastapi=False ) -> tuple:
        """
        Pick the HTTP target for embedding fallback calls.

        Uses lupin-model-server when its URL resolves, else the FastAPI server.
        pin_fastapi=True skips that lookup, so nothing reroutes the call.
        It also sends the FastAPI key. The model server's key is not that key.

        Returns:
            tuple[str, Optional[str], str]: (base_url, api_key, endpoint_prefix)
                - base_url: where to POST
                - api_key: X-API-Key header value (or None → caller handles)
                - endpoint_prefix: "/embeddings" for model-server,
                                   "/api/embeddings" for the FastAPI path
                  (model-server omits the `/api/` prefix per its leaner routing)
        """
        model_server_url = None if pin_fastapi else cls._resolve_model_server_url()
        if model_server_url:
            return ( model_server_url, cls._http_api_key(), "/embeddings" )
        key = cls._fastapi_api_key() if pin_fastapi else cls._http_api_key()
        return ( cls._resolve_server_url(), key, "/api/embeddings" )

    @classmethod
    def _check_role( cls, role, pin_fastapi ):
        """
        Refuse a role that is not one of the two the services know.

        Requires:
            - role is None, "query" or "document"

        Ensures:
            - returns None when role is None or a known role

        Raises:
            - ValueError: role is not one of EMBEDDING_ROLES
        """
        if role is None: return
        if role not in EMBEDDING_ROLES:
            raise ValueError( f"role must be one of {EMBEDDING_ROLES}, got {role!r}" )

    @classmethod
    def _require_role_echo( cls, role, prefix, body, url ):
        """
        Refuse an answer from lupin-model-server that did not apply the role asked for.

        A model server older than role support ignores the field.
        Its vectors would be of the wrong kind, so the answer must name the role it applied.

        Requires:
            - role is None, "query" or "document"
            - prefix is the endpoint prefix the call went to
            - body is the decoded JSON answer

        Ensures:
            - returns None when role is None, or the call went to the FastAPI router
            - returns None when the model server's answer names the same role

        Raises:
            - EmbeddingRoleUnsupported: ROLE_UNSUPPORTED_ON_MODEL_SERVER
        """
        if role is None or prefix != "/embeddings": return
        if body.get( "role" ) != role:
            raise EmbeddingRoleUnsupported(
                f"ROLE_UNSUPPORTED_ON_MODEL_SERVER: {url} did not apply role {role!r}; "
                f"its answer named {body.get( 'role' )!r}. It predates role support."
            )

    # HTTP status codes worth a second attempt. A 5xx is the server failing to
    # answer a request it accepted; 429 is explicit backpressure. Everything
    # else in the 4xx family is a CONTRACT error — a 401 from a wrong API key
    # retries into the identical rejection, so it is raised on the first try.
    _RETRYABLE_STATUS = ( 429, 500, 502, 503, 504 )

    def _http_retry_config( self ) -> tuple:
        """
        Resolve (retries, backoff_seconds) for the embedding HTTP fallbacks.

        Requires:
            - self._config_mgr is a live ConfigurationManager

        Ensures:
            - returns ( int retries >= 0, float backoff >= 0.0 )
            - a negative configured retry count is clamped to 0 rather than
              silently inverting the loop's meaning
        """
        retries = int( self._config_mgr.get( "embedding http retries", default="2" ) )
        backoff = float( self._config_mgr.get( "embedding http retry backoff seconds", default="2.0" ) )
        return ( max( 0, retries ), max( 0.0, backoff ) )

    @staticmethod
    def _switched_off_note( response ) -> str:
        """
        Say that the service is switched off, when Cloud Run's own page says so.

        A service scaled to zero instances answers at once with a 503 page holding "Service is disabled"
        (measured 30 Dec 2026). The model server's own 503 does not hold it.

        Ensures:
            - returns a sentence for such an answer, else ""
        """
        if response.status_code != 503 or "Service is disabled" not in response.text: return ""
        return f"{SWITCHED_OFF} (Cloud Run says the service is disabled: manual scaling, 0 instances), not slow to start."

    def _post_with_retry( self, url: str, payload: dict, api_key: str, timeout: float, label: str, retries=None ):
        """
        POST to an embedding endpoint, retrying transport failures and 5xx/429.

        The model server is a scale-to-zero Cloud Run GPU service with a cold
        start of 31.5 to 66.0 seconds. Retries let the first attempt absorb
        the warm-up and a later one reach the warm instance.

        Requires:
            - url is the fully-qualified endpoint
            - payload is the JSON body
            - api_key is a non-empty X-API-Key value
            - timeout is the per-ATTEMPT read timeout, not a total budget
            - label names the caller for the raised message
            - retries, when given, replaces the configured retry count

        Ensures:
            - returns the requests.Response on the first attempt that is
              neither a transport failure nor a retryable status
            - sleeps backoff * 2**n between attempts, never after the last
            - makes exactly (1 + retries) attempts at most

        Raises:
            - RuntimeError naming the url, the attempt count, and the final
              failure, after every attempt has been spent
        """
        import time

        import requests

        configured, backoff = self._http_retry_config()
        if retries is None: retries = configured
        attempts         = retries + 1
        last_failure     = None
        off_note         = ""

        for attempt in range( attempts ):
            try:
                response = requests.post(
                    url,
                    json    = payload,
                    headers = { "X-API-Key": api_key },
                    timeout = timeout
                )
                if response.status_code not in self._RETRYABLE_STATUS:
                    return response
                last_failure = f"HTTP {response.status_code}: {response.text[ :200 ]}"
                off_note     = self._switched_off_note( response )
            except requests.RequestException as e:
                off_note     = ""
                last_failure = f"{type( e ).__name__}: {e}"

            if attempt < attempts - 1:
                delay = backoff * ( 2 ** attempt )
                if self.debug: print( f"[{label}] attempt {attempt + 1}/{attempts} failed ({last_failure}); retrying in {delay:.1f}s" )
                time.sleep( delay )

        if off_note:
            raise EmbeddingProviderUnreachable( f"{label} unreachable at {url} after {attempts} attempt(s): {off_note} Last answer: {last_failure}" )

        raise EmbeddingProviderUnreachable(
            f"{label} unreachable at {url} after {attempts} attempt(s): {last_failure}. "
            f"Per-attempt timeout was {timeout}s — if the model server is scale-to-zero, "
            f"a cold start has been measured at 31.5-66.0s, so raise "
            f"'embedding http timeout seconds' / 'embedding http retries' rather than "
            f"assuming the service is down (bug 574fd1dc)."
        )

    def _generate_embedding_via_http( self, text: str, content_type: str, role=None, pin_fastapi=False, timeout_seconds=None ) -> List[float]:
        """
        Single-text embedding via HTTP fallback to /api/embeddings/generate.

        Used when this process does not own the in-process engine, typically
        a test, script, or CC subagent. The server's loaded GPU singleton
        does the work, so this process never takes the GPU.

        Requires:
            - text is a non-empty string
            - content_type is "prose" or "code"
            - LUPIN_APP_SERVER_URL is reachable (default http://localhost:7999)
            - The model-server API key (`model-server-api` unless
              `LUPIN_MODEL_SERVER_API_KEY_NAME` names another) is readable

        Ensures:
            - with timeout_seconds, makes one attempt with that timeout in place of the configured policy
            - Returns list[float] embedding vector on success
            - Raises RuntimeError with a clear message on any failure
              (no API key, connection refused, non-200, malformed response)

        Raises:
            RuntimeError: when HTTP routing cannot complete the request
        """
        # Phase 3.1 of the model-server carve-out: when LUPIN_MODEL_SERVER_URL
        # is set, this resolves to (model-server URL, ck_internal_* key,
        # "/embeddings"). Otherwise falls through to the existing FastAPI
        # path with the notification key + "/api/embeddings" prefix.
        # See: src/rnd/v0.1.7/2026.05.16-model-server-carveout/01-design.md
        self._check_role( role, pin_fastapi )
        base_url, api_key, prefix = self._resolve_http_target( pin_fastapi )
        if not api_key:
            raise RuntimeError(
                "EmbeddingProvider HTTP fallback: no API key found. Expected one of: "
                "src/conf/keys/notification-api-claude-code-dev "
                "(used by both the FastAPI and lupin-model-server HTTP paths). "
                "Either provision the matching key file or call "
                "EmbeddingProvider.declare_in_process_engine_owner() from the GPU-loading process."
            )

        url     = f"{base_url}{prefix}/generate"
        # Was a hardcoded `timeout = 10`, which 12 of 12 measured cold starts
        # (31.5-66.0s) defeated. Config-driven now; see bug 574fd1dc.
        bounded = timeout_seconds is not None
        timeout = timeout_seconds if bounded else float( self._config_mgr.get( "embedding http timeout seconds", default="90" ) )

        payload = { "text": text, "content_type": content_type }
        if role is not None: payload[ "role" ] = role

        response = self._post_with_retry(
            url, payload,
            api_key, timeout, "EmbeddingProvider HTTP fallback",
            **( { "retries": 0 } if bounded else {} )
        )

        if response.status_code != 200:
            raise RuntimeError(
                f"EmbeddingProvider HTTP fallback returned {response.status_code} from {url}: "
                f"{response.text[:200]}"
            )

        try:
            body   = response.json()
            vector = body[ "embedding" ]
        except ( KeyError, ValueError ) as e:
            raise RuntimeError(
                f"EmbeddingProvider HTTP fallback: malformed response from {url}: {e}"
            )
        self._require_role_echo( role, prefix, body, url )
        return vector

    def _generate_embeddings_batch_via_http( self, texts: List[str], content_type: str, role=None, pin_fastapi=False ) -> List[List[float]]:
        """
        Batch embedding via HTTP fallback to /api/embeddings/batch.

        Same routing/auth contract as the single-text helper above, but uses
        the batch endpoint for throughput parity with in-process engine batch.

        Requires:
            - texts is a non-empty list of strings
            - content_type is "prose" or "code"

        Ensures:
            - Returns list of embedding vectors, in input order
            - Raises RuntimeError with a clear message on any failure

        Raises:
            RuntimeError: when HTTP routing cannot complete the request
        """
        # Phase 3.1 carve-out: same resolver as the single-text path above.
        self._check_role( role, pin_fastapi )
        base_url, api_key, prefix = self._resolve_http_target( pin_fastapi )
        if not api_key:
            raise RuntimeError(
                "EmbeddingProvider HTTP batch fallback: no API key found. Expected one of: "
                "src/conf/keys/notification-api-claude-code-dev "
                "(used by both the FastAPI and lupin-model-server HTTP paths)."
            )

        url     = f"{base_url}{prefix}/batch"
        # Was a hardcoded `timeout = 30` — the right ORDERING versus the single
        # path (a batch is more work) at a magnitude every cold start defeated.
        timeout = float( self._config_mgr.get( "embedding http batch timeout seconds", default="120" ) )

        payload = { "texts": texts, "content_type": content_type }
        if role is not None: payload[ "role" ] = role

        response = self._post_with_retry(
            url, payload,
            api_key, timeout, "EmbeddingProvider HTTP batch fallback"
        )

        if response.status_code != 200:
            raise RuntimeError(
                f"EmbeddingProvider HTTP batch fallback returned {response.status_code} from {url}: "
                f"{response.text[:200]}"
            )

        try:
            body    = response.json()
            vectors = body[ "embeddings" ]
        except ( KeyError, ValueError ) as e:
            raise RuntimeError(
                f"EmbeddingProvider HTTP batch fallback: malformed response from {url}: {e}"
            )
        self._require_role_echo( role, prefix, body, url )
        return vectors

    def _encode_local( self, texts, content_type, role ):
        """
        Encode with the in-process engine, choosing the encoder by content type and role.

        Requires:
            - this process owns the engines
            - role is None, "query" or "document"

        Ensures:
            - role None keeps today's choice: encode_code for code, encode_query for prose
            - "query" uses the query prefix, "document" the document prefix (none for code)
        """
        if content_type == "code":
            engine = self._get_code_engine()
            if role == "query": return engine.encode_query( texts )
            return engine.encode_code( texts )
        engine = self._get_prose_engine()
        if role == "document": return engine.encode_document( texts )
        return engine.encode_query( texts )

    @classmethod
    def read_info( cls, pin_fastapi=True, get=None ):
        """
        Read the embeddings service's info body: its engines, device class and libraries.

        Requires:
            - get is None, or stands in for requests.get with the same ( url, headers, timeout ) call

        Ensures:
            - returns the parsed JSON body of the service's info route
            - pin_fastapi=True sends the FastAPI key to the FastAPI server, never to the model server
            - loads no model and takes no GPU

        Raises:
            - RuntimeError when no API key resolves or the answer is not 200
        """
        return cls._read_route( "info", pin_fastapi, get )

    @classmethod
    def read_upstream( cls, pin_fastapi=True, get=None ):
        """
        Read where the FastAPI server sends its embeds, without reaching the model server.

        Ensures:
            - returns the model server's address, or None when that server embeds by itself

        Raises:
            - RuntimeError when no API key resolves or the answer is not 200
        """
        return cls._read_route( "upstream", pin_fastapi, get )[ "model_server_url" ]

    @classmethod
    def _read_route( cls, route, pin_fastapi, get ):
        """GET one embeddings route and give its parsed body; see read_info for the contract."""
        base_url, api_key, prefix = cls._resolve_http_target( pin_fastapi )
        if not api_key: raise RuntimeError( f"embeddings {route}: no API key found" )
        if get is None:
            import requests
            get = requests.get
        response = get( f"{base_url}{prefix}/{route}", headers={ "X-API-Key": api_key }, timeout=30 )
        if response.status_code != 200:
            raise RuntimeError( f"embeddings {route} answered {response.status_code}: {response.text[ :200 ]}" )
        return response.json()

    def upstream_url( self ):
        """
        Say where this process sends its embeds.

        Ensures:
            - returns the model server's address when this process embeds through one, else None
        """
        if self._provider == "openai" or self._is_in_process_engine_owner: return None
        return self._resolve_model_server_url()

    def _describe_engines_via_http( self ):
        """
        Read the engines block from lupin-model-server's /embeddings/info.

        Requires:
            - a model server URL resolves and its API key is readable

        Ensures:
            - returns the engines dict the model server reports

        Raises:
            - RuntimeError when there is no key, the answer is not 200, or it has no engines block
        """
        import requests

        base_url, api_key, prefix = self._resolve_http_target( False )
        if not api_key:
            raise RuntimeError( "EmbeddingProvider engines info: no API key found for lupin-model-server" )
        url      = f"{base_url}{prefix}/info"
        timeout  = float( self._config_mgr.get( "embedding http timeout seconds", default="90" ) )
        response = requests.get( url, headers={ "X-API-Key": api_key }, timeout=timeout )
        if response.status_code != 200:
            off_note = self._switched_off_note( response )
            if off_note: raise RuntimeError( f"EmbeddingProvider engines info: {off_note} (503 from {url})" )     # the note goes first: callers cut long answers
            raise RuntimeError( f"EmbeddingProvider engines info returned {response.status_code} from {url}: {response.text[ :200 ]}" )
        body = response.json()
        if "engines" not in body:
            raise RuntimeError( f"EmbeddingProvider engines info: {url} reports no engines block; it predates role support" )
        return body[ "engines" ]

    def describe_engines( self ):
        """
        Report the settings that decide what a vector means, without loading a model.

        Ensures:
            - returns { code, prose, device_class, libraries }
            - code and prose are each engine's describe() dict
            - libraries holds torch, transformers, sentence-transformers and numpy
              versions, None for a package that is not installed
            - never loads a model
        - a process that does not own the engines, with a model server to ask, reports the
          model server's engines block instead of its own unloaded engines
        """
        if not self._is_in_process_engine_owner and self._resolve_model_server_url():
            return self._describe_engines_via_http()
        from importlib import metadata
        from cosa.memory.local_embedding_engine import device_class

        libraries = {}
        for package in ( "torch", "transformers", "sentence-transformers", "numpy" ):
            try:
                libraries[ package ] = metadata.version( package )
            except metadata.PackageNotFoundError:
                libraries[ package ] = None

        code  = self._get_code_engine().describe()
        prose = self._get_prose_engine().describe()
        return {
            "code"         : code,
            "prose"        : prose,
            "device_class" : device_class( code[ "device" ] ),
            "libraries"    : libraries
        }

    def generate_embedding( self, text, content_type="prose", normalize_for_cache=True, role=None, pin_fastapi=False, timeout_seconds=None ):
        """
        Embed one text with the configured provider, in-process or over HTTP.

        Provider "openai" uses the OpenAI engine, whatever the flag says.
        Provider "local" uses the in-process engine if this process owns it,
        else HTTP to /api/embeddings/generate (URL from LUPIN_APP_SERVER_URL).

        Requires:
            - text is a non-empty string
            - content_type is "prose" or "code"
            - normalize_for_cache is boolean (passed through to OpenAI engine only)

        Ensures:
            - Returns list[float] embedding vector
            - Dimensions depend on provider (1536 for openai, 768 for local)
            - Records timing metrics for benchmarking
            - In non-owner contexts, no GPU model is loaded in this process
            - timeout_seconds bounds the HTTP route to one attempt; the OpenAI and in-process routes ignore it

        Args:
            text: Input text to embed
            content_type: "prose" or "code" - determines which local engine to use
            normalize_for_cache: Passed through to OpenAI engine only

        Returns:
            list[float] - embedding vector

        Raises:
            RuntimeError: when HTTP routing cannot complete (no API key,
                connection refused, non-200 response). Clear failure beats
                silently grabbing GPU.
        """
        timer = sw.Stopwatch( silent=True )

        if self._provider == "openai":
            if role is not None:
                raise EmbeddingRoleUnsupported( "ROLE_UNSUPPORTED_ON_OPENAI: the OpenAI provider has no role field." )
            if content_type == "code":
                print( "WARNING: OpenAI provider does not support code-specific embeddings. "
                       "Using text-embedding-3-small for code content." )
            embedding = self._get_openai_engine().generate_embedding( text, normalize_for_cache=normalize_for_cache )
        elif self._is_in_process_engine_owner:
            # In-process owner: use the loaded engine singletons directly.
            # role None keeps today's choice (code: encode_code, prose: encode_query).
            self._check_role( role, True )
            embedding = self._encode_local( [ text ], content_type, role )[ 0 ]
        else:
            # Non-owner: HTTP route. No GPU touch in this process.
            embedding = self._generate_embedding_via_http( text, content_type, role=role, pin_fastapi=pin_fastapi, timeout_seconds=timeout_seconds )

        delta_ms = timer.get_delta_ms()
        self._record_metric( content_type, self._provider, delta_ms, len( embedding ) if embedding else 0 )

        if self.debug and self.verbose:
            print( f"[EmbeddingProvider] {self._provider}/{content_type}: {len( embedding ) if embedding else 0} dims in {delta_ms:.1f} ms" )

        return embedding

    def generate_embeddings_batch( self, texts, content_type="prose", role=None, pin_fastapi=False ):
        """
        Embed a batch of texts, using the same routing as generate_embedding().

        A process that does not own the engines calls /api/embeddings/batch over HTTP.

        Requires:
            - texts is a list of non-empty strings
            - content_type is "prose" or "code"

        Ensures:
            - Returns list of embedding vectors
            - More efficient than calling generate_embedding() in a loop for local engines
            - In non-owner contexts, no GPU model is loaded in this process

        Args:
            texts: List of input texts to embed
            content_type: "prose" or "code"

        Returns:
            list[list[float]] - list of embedding vectors

        Raises:
            RuntimeError: when HTTP routing cannot complete in non-owner context
        """
        timer = sw.Stopwatch( silent=True )

        if self._provider == "openai":
            if role is not None:
                raise EmbeddingRoleUnsupported( "ROLE_UNSUPPORTED_ON_OPENAI: the OpenAI provider has no role field." )
            if content_type == "code":
                print( "WARNING: OpenAI provider does not support code-specific embeddings. "
                       "Using text-embedding-3-small for code content." )
            # OpenAI engine doesn't support batch - loop
            embeddings = [ self._get_openai_engine().generate_embedding( t ) for t in texts ]
        elif self._is_in_process_engine_owner:
            self._check_role( role, True )
            embeddings = self._encode_local( texts, content_type, role )
        else:
            embeddings = self._generate_embeddings_batch_via_http( texts, content_type, role=role, pin_fastapi=pin_fastapi )

        delta_ms = timer.get_delta_ms()
        self._record_metric( content_type, self._provider, delta_ms, len( embeddings[ 0 ] ) if embeddings and embeddings[ 0 ] else 0 )

        return embeddings

    @property
    def provider( self ):
        """Return the current provider name."""
        return self._provider

    @property
    def dimensions( self ):
        """
        Return the standardized embedding dimension from config.

        Ensures:
            - Returns the configured embedding dimensions (default 768)
            - Same value for all providers (OpenAI uses MRL truncation)
        """
        return embedding_dimensions( self._config_mgr )

    @property
    def code_dimensions( self ):
        """Return the embedding dimension for the code engine."""
        return embedding_dimensions( self._config_mgr )

    def _record_metric( self, content_type, provider, delta_ms, dims ):
        """Record timing metric for a provider/content_type pair."""
        key = f"{provider}_{content_type}"
        with self._metrics_lock:
            if key not in self._metrics:
                self._metrics[ key ] = { "count": 0, "total_ms": 0.0, "min_ms": float( "inf" ), "max_ms": 0.0, "dims": dims }
            m = self._metrics[ key ]
            m[ "count" ]    += 1
            m[ "total_ms" ] += delta_ms
            m[ "min_ms" ]    = min( m[ "min_ms" ], delta_ms )
            m[ "max_ms" ]    = max( m[ "max_ms" ], delta_ms )
            m[ "dims" ]      = dims

    def get_metrics_summary( self ):
        """
        Return timing metrics as a dict for benchmarking.

        Ensures:
            - Returns dict keyed by "provider_contenttype"
            - Each value has count, avg_ms, min_ms, max_ms, dims

        Returns:
            Dict of metrics per provider/content_type pair
        """
        summary = {}
        with self._metrics_lock:
            for key, m in self._metrics.items():
                count = m[ "count" ]
                summary[ key ] = {
                    "count"  : count,
                    "avg_ms" : round( m[ "total_ms" ] / count, 1 ) if count > 0 else 0,
                    "min_ms" : round( m[ "min_ms" ], 1 ) if m[ "min_ms" ] != float( "inf" ) else 0,
                    "max_ms" : round( m[ "max_ms" ], 1 ),
                    "dims"   : m[ "dims" ],
                }
        return summary

    def reset_metrics( self ):
        """Reset all collected metrics."""
        with self._metrics_lock:
            self._metrics.clear()


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------

def get_embedding_provider( debug=False, verbose=False ):
    """
    Get singleton instance of EmbeddingProvider.

    Requires:
        - LUPIN_CONFIG_MGR_CLI_ARGS environment variable is set

    Ensures:
        - Returns singleton EmbeddingProvider instance
    """
    return EmbeddingProvider( debug=debug, verbose=verbose )


# ---------------------------------------------------------------------------
# Smoke test
# ---------------------------------------------------------------------------

def quick_smoke_test():
    """Run quick smoke test for EmbeddingProvider routing layer."""
    du.print_banner( "EmbeddingProvider Smoke Test", prepend_nl=True )

    try:
        # Test 1: Initialize provider
        print( "Test 1: EmbeddingProvider initialization..." )
        provider = get_embedding_provider( debug=True, verbose=True )
        print( f"  Provider: {provider.provider}" )
        print( f"  Prose dimensions: {provider.dimensions}" )
        print( f"  Code dimensions: {provider.code_dimensions}" )
        print( "  Initialization OK" )

        # Test 2: Singleton
        print( "\nTest 2: Singleton verification..." )
        provider_2 = get_embedding_provider()
        assert provider is provider_2, "Singleton broken!"
        print( "  Singleton OK" )

        # Test 3: Prose embedding
        print( "\nTest 3: Prose embedding generation..." )
        prose_emb = provider.generate_embedding( "What time is it?", content_type="prose" )
        print( f"  Prose embedding: {len( prose_emb )} dims" )
        assert len( prose_emb ) == provider.dimensions, f"Expected {provider.dimensions}, got {len( prose_emb )}"
        print( "  Prose embedding OK" )

        # Test 4: Code embedding
        print( "\nTest 4: Code embedding generation..." )
        code_emb = provider.generate_embedding( "def hello(): return 'world'", content_type="code" )
        print( f"  Code embedding: {len( code_emb )} dims" )
        assert len( code_emb ) == provider.code_dimensions, f"Expected {provider.code_dimensions}, got {len( code_emb )}"
        print( "  Code embedding OK" )

        # Test 5: Metrics
        print( "\nTest 5: Metrics collection..." )
        # Generate a few more embeddings
        provider.generate_embedding( "Hello world", content_type="prose" )
        provider.generate_embedding( "sorted( my_list )", content_type="code" )

        metrics = provider.get_metrics_summary()
        print( f"  Metrics keys: {list( metrics.keys() )}" )
        for key, m in metrics.items():
            print( f"    {key}: count={m[ 'count' ]}, avg={m[ 'avg_ms' ]:.1f}ms, min={m[ 'min_ms' ]:.1f}ms, max={m[ 'max_ms' ]:.1f}ms, dims={m[ 'dims' ]}" )
        print( "  Metrics OK" )

        # Test 6: Batch encoding
        print( "\nTest 6: Batch encoding..." )
        batch_embs = provider.generate_embeddings_batch(
            [ "first text", "second text", "third text" ],
            content_type="prose"
        )
        print( f"  Batch result: {len( batch_embs )} embeddings, each {len( batch_embs[ 0 ] )} dims" )
        assert len( batch_embs ) == 3, f"Expected 3, got {len( batch_embs )}"
        print( "  Batch OK" )

        print( "\nAll EmbeddingProvider smoke tests PASSED" )

    except Exception as e:
        print( f"  Error during smoke test: {e}" )
        du.print_stack_trace( e, explanation="Smoke test failed", caller="embedding_provider.quick_smoke_test()" )

    print( "\nEmbeddingProvider smoke test completed" )


if __name__ == "__main__":
    quick_smoke_test()
