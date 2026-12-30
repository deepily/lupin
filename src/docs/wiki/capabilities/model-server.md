---
capability: model-server
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_model_server.main.lifespan@0393cbf19b
  - lupin_model_server.main.require_api_key@6fa99107ab
  - lupin_model_server.main.health@f0e80048af
  - lupin_model_server.main.transcribe@7365f88f5a
  - lupin_model_server.main.embeddings_generate@7dac0affde
  - lupin_model_server.main.embeddings_batch@d3df19befa
  - lupin_model_server.main.embeddings_info@ee147063c7
  - lupin_model_server.main.admin_metrics@461a1ce807
  - lupin_model_server.main.EmbedRequest@5fa532c188
  - lupin_model_server.main.EmbedBatchRequest@009757bda5
---
# Model server

A standalone FastAPI app in `src/lupin_model_server/main.py` that holds Whisper and two text encoders on one GPU. Compute containers call it over HTTP. Client routing is in [[speech-to-text-routing]] and [[embedding-pipeline]]; container lifecycle is [[dev-server-lifecycle]].

## What it does
- `lifespan` installs the API key, then loads Whisper, the code encoder and the prose encoder in turn. A failed load is recorded in `load_errors`; the app still starts.
- `health` needs no key. It answers 200 only when all three models are loaded, `load_errors` is empty and no CUDA fault is recorded. Otherwise it answers 503, with the error list in the body. Its `status` is `ready`, `loading` or `faulted`, and `cuda_fault` holds the first 200 characters of the fault, or null.
- `transcribe` takes an uploaded `audio` file and returns `{"text": ...}`. On a CUDA out-of-memory error it frees the cache and retries once. A CUDA error other than out of memory, in transcription or in an embedding encode, is answered with 503 and recorded as the fault. The first one schedules the process to exit with code 3 one second later, so Cloud Run replaces the instance. Out of memory is not a fault: it can be one oversized request.
- `embeddings_generate` takes `text` and `content_type` (`code` or `prose`, default `prose`) and returns `embedding` and `dim`. `embeddings_batch` takes `texts` and returns `embeddings`, `count` and `dim`. Both take an optional `role`, `query` or `document`, and echo it back. A role picks the prefix: the prose engine adds one for either role, the code engine for `query` only. The vector is normalised. `EmbedRequest` and `EmbedBatchRequest` are the two body models; `text` must be non-empty, and `content_type` must be `code` or `prose`.
- `embeddings_info` reports the two model names and whether each is loaded. Its `engines` block adds, per engine, the revision, dtype, device, prefixes and dimensions, plus the device class and library versions. `admin_metrics` serves Prometheus text.
- Settings are env vars read at import: `LUPIN_MODEL_SERVER_DEVICE`, `_WHISPER_ID`, `_CODE_EMBED`, `_PROSE_EMBED`, `_WARMUP_MP3`, `_PORT`, `_KEYS_DIR` and `_API_KEY_NAME`. The Dockerfile starts it with uvicorn on 7998.
- `speech_to_text_provider.py` and `embedding_provider.py` in `src/cosa/memory` call it. Both read `LUPIN_MODEL_SERVER_URL`, then the INI key `model server url`. In model-server mode only, `src/lupin_app/main.py` also reads the URL and polls `health` at startup. It waits up to 60 s, the code default, then logs a timeout and continues. `cosa.repo.symindex.model_server_power` switches a Cloud Run service on for scheduled embeds, then back. The INI key `model server cloud run service` names it. It acts only when `/api/embeddings/upstream` names that service.

## Don't
- Don't call it without `X-API-Key`. Every route except `health` and FastAPI's own docs routes runs `require_api_key`, which gives 401 for a missing, mis-shaped or wrong key. A request with an invalid body gets 422 before that check.
- Don't expect auth to work after a bad key file. A missing or malformed file leaves no hash, so those routes return 503 instead of 401.
- Don't send an empty `texts` list to the batch route. It returns 400.
- Don't read the key from the code default. `lifespan` uses the code default `notification-api-claude-code-dev`, but compose sets `model-server-api`, and both clients default to that.
- Don't read the shipped INI as "everything remote". Its Development section sets `speech to text provider = model-server` but `embedding provider = local`.

## Invariants
- `require_api_key` matches the `ck_live_` format, then checks the key with `bcrypt.checkpw` against one hash made at boot. The plaintext is deleted after hashing.
- `health` serves a short sha256 fingerprint of the loaded key, so two instances can be compared. It is null when no key was loaded.
- `transcribe` checks the key first, then returns 503 if the models are not all ready. It deletes its temp audio file even on failure.
- The embedding routes do not check overall readiness. They return 503 when the chosen encoder is missing, or from `require_api_key` when no key hash was loaded.
