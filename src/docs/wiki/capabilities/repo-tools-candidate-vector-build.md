---
capability: repo-tools-candidate-vector-build
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.candidates.vector_build.EndpointClient@fe582c9a12
  - cosa.repo.symindex.candidates.vector_build.entry_texts@f1e5053a5e
  - cosa.repo.symindex.candidates.vector_build.build_vectors@d79e7527e6
  - cosa.repo.symindex.candidates.vector_build.reuse_mismatches@702e022da1
  - cosa.repo.symindex.candidates.vector_build.embed_all@9d3ea53667
  - cosa.repo.symindex.candidates.vector_build.saturated_message@ca28a70e59
  - cosa.repo.symindex.candidates.vector_store.check_engines@608e588f45
  - cosa.repo.symindex.candidates.vector_store.query_key@36f39c90b7
  - cosa.repo.symindex.candidates.vector_store.query_vectors@d84dea1e07
  - cosa.repo.symindex.candidates.vector_store.clear_stale_queries@781f2043d4
---
# Candidate vector build and query vectors

The build embeds every index entry three ways by posting batches to the FastAPI embeddings endpoints. It loads no model itself. No function body is embedded.

## Build
- `EndpointClient( provider=None, get=None )` has `embed( texts, content_type, role )`, `info()` and `upstream()`, which reads where the app server sends embeds. `info()` calls `EmbeddingProvider.read_info` and raises `RuntimeError` for no key or a non-200 answer. Calls are pinned to FastAPI.
- `entry_texts( entry, purpose )` returns `code` (path, name, signature), `prose` (name, purpose, docstring) and `concat` (code, then prose).
- `build_vectors( entries, purposes, client, out_dir, ..., reuse=None, stats=None )` sorts entries by id and warms both engines. It embeds through `embed_all`, in batches of at most 16 texts with a 0.5 s pause. A batch closes early when its rows times its longest text would pass 32,000 characters. A batch the server refuses is retried in halves, down to one text, so a GPU shared with another process still gets every text. With `on_batch`, `embed_all` calls it as `on_batch( start, vectors )` when each batch returns. A caller can then keep the work done if a later batch fails. With `refusal_limit`, every refused call counts, halves included. The pass raises `SERVICE_SATURATED` once the count passes the limit or a single text is refused. `saturated_message` names the service, the count, the limit and the error type, and asks nobody to touch the hardware. It writes three matrices and a row-text sidecar, and returns the sealed manifest. If every row is reusable and the model server is switched off, nothing is embedded and the old engines are kept unchecked. It raises `ENGINE_NOT_LOADED` when a revision is still null and `EMBEDDING_SHAPE` for a wrong count or ragged row. The caller swaps the folder in.
- The build driver passes `build_vectors` only the entries `screen.sendable` keeps, which is the list the lookup uploads as the stage. A vector id the stage does not hold is refused with `VECTOR_IDS_NOT_INDEX`, so a row for a dropped entry would make every lookup fail.
- `reuse_mismatches( old_manifest, info )` returns `[]` when the live set's engines, device class, libraries and roles match a build made now. Otherwise it names the failing clauses, or `[ "manifest" ]` for a malformed manifest. Only on `[]` are rows with an equal id and text hash copied.

## Query vectors
- `check_engines( manifest, info )` returns None when the server's engines and roles match the set's. It raises `ENGINE_NOT_LOADED` when an engine reports no revision, or `ENGINE_MISMATCH` naming each field that differs.
- `query_vectors( redacted_need, client, cache_dir, manifest, cache_only )` returns `{ prose, code, concat }`. `query_key( need )` is the sha256 that names the cache file. A cache file serves only under the same manifest hash. One that a build deletes before it is read counts as a miss. On a miss the engines are checked, then the vectors are embedded and cached. Each cache write uses its own temporary name, so two runs of one need cannot collide. An unreadable cache file, or one with no hash or no vectors, raises `QUERY_CACHE_CORRUPT`. With `cache_only` the call never embeds or writes. A need with no file, or a file made under another set, raises `QUERY_VECTOR_MISSING`. The reuse lookup's candidate stage reads its cache this way.
- `clear_stale_queries( cache_dir, current_hash )` deletes cache files made under another set, or unreadable, and returns the count.
