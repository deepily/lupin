---
capability: rest-routers-reuse-candidates-search
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.reuse_candidates.StageUpload@825f2bbe37
  - cosa.rest.routers.reuse_candidates.data_root@3e7351b0eb
  - cosa.rest.routers.reuse_candidates.resident@465e1798aa
  - cosa.rest.routers.reuse_candidates.extra_roots@1cc4e9bc9d
  - cosa.rest.routers.reuse_candidates.published_repo_count@c04899919a
  - cosa.rest.routers.reuse_candidates.failure@0f3434cd0a
  - cosa.rest.routers.reuse_candidates.put_stage@4cce7743ab
  - cosa.rest.routers.reuse_candidates.search@074dc779a6
---
# Reuse candidates search router

The `/api/reuse-candidates` door to the resident candidate search. A client uploads the entries of one index once, then searches by key. See [[reuse-search-tools]].

## What it does
- `put_stage` (`PUT /api/reuse-candidates/stage`) holds one stage. The body is `StageUpload` (`key`, `entries`, optional `purposes` and `fusion`), and the answer is `{ key, entries }`. Uploading a held key replaces it.
- `search` (`POST /api/reuse-candidates/search`) takes a JSON object with `stage_key`, `need` and `K`, and optionally `vectors_dir`, `query_vectors`, `wiki` and `expect_manifest_hash`. It ranks the need against the held stage and returns the shortlist.
- `resident` returns the one `ResidentSearch` of this process, made on first use under a lock. It holds 2 stages and 2 vector sets for each repo `published_repo_count` finds.
- `extra_roots` lists the further folders of `LUPIN_REUSE_REVIEW_EXTRA_ROOTS`, separated by `:`. Only the search reads it. A relative entry raises `PATH_REFUSED`.
- `published_repo_count` counts the repos in `external repos` that are a Lupin tree or have a published index, and returns at least 1.
- `data_root` names the first folder a vectors folder may sit under. `LUPIN_REUSE_REVIEW_DATA_ROOT` wins, and otherwise it is the repository's reuse-review data directory.
- `failure` turns a `CandidateError` into `{ error, detail }`. The status is 422 for a bad upload or search and 409 for an unknown stage or a replaced vector set. A refused path is 403, and anything else is 503.
- Both routes accept an API key or a JWT.

## Don't
- Don't search before uploading. An unknown key answers 409, so upload again.

## Invariants
- Held stages live in this process's memory only, shared by every request. A restart or a newer upload pushing one out (the limit is 2 per published repo) makes search answer 409, so upload again. A repo published after the first request gets its own room only after a restart.
