---
capability: db-repositories
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.db.repositories.base.BaseRepository@ce36f54f9a
  - cosa.rest.db.repositories.base.BaseRepository.create@992f632f47
  - cosa.rest.db.repositories.base.BaseRepository.update@72bd449052
  - cosa.rest.db.database.get_db@63596843e9
  - cosa.rest.db.repositories.vector_search.dot_topk@0e6969973e
---
# Database repositories

Most Postgres tables have one repository class built on one generic base. Seven have no class: `job_history`, `server_lifecycle`, `task_events`, `task_promotion_tickets`, `preference_principles`, `preference_evidence` and `prediction_arm_forecast`. `TaskRepository` writes the `task_events` rows itself, and `arm_forecast_repository` holds functions only. `AnswerMeaningRepository` is not built on the base. This page is a map from each repository to the capability that uses it. The behaviour of a repository is described by the capability, not here. The engine, the models and schema drift belong to [[db-session-and-schema]].

## What it does
- `BaseRepository( model, session )` gives every table `get_by_id`, `get_all`, `create`, `update`, `delete`, `count` and `exists`. Each subclass adds the queries its capability needs.
- `create` and `update` call `flush()`, so the new id is visible, but never `commit()`. `update` sets only attribute names the model has and skips the rest without an error.
- `get_db()` is the commit point: it commits when the block exits cleanly and always closes the session. It rolls back on any `Exception`; a `BaseException` such as `KeyboardInterrupt` skips the rollback.
- `vector_search.dot_topk` is the nearest-neighbour query shared by `InputAndOutputRepository`, `PredictionDecisionRepository` and `SolutionSnapshotRepository`.

## Who uses which repository
| Repository | Capability |
|---|---|
| `UserRepository`, `ApiKeyRepository`, `RefreshTokenRepository`, the other token, login-attempt and audit repositories | [[auth-and-accounts]] |
| `TaskRepository` | [[task-store]] |
| `ApprovalSettingRepository` | [[task-promotion-gate]] |
| `NotificationRepository`, `FcmTokenRepository` | [[notification-delivery]] |
| `PredictionDecisionRepository` | [[rest-data-repos-proxy-predictions]] |
| `SolutionSnapshotRepository`, `QuestionEmbeddingRepository`, `EmbeddingCacheRepository`, `CanonicalSynonymRepository`, `GistCacheRepository` | [[solution-memory]], [[question-gist-and-synonyms]] |
| `InputAndOutputRepository`, `QueryLogRepository`, `PredictionLogRepository` | the `cosa.memory` tables of those names and the prediction engine |

## Invariants
- A repository never commits. Open the session with `get_db()`, or commit it yourself, or the write is lost.
- `dot_topk` ranks by inner product by default, and `similarity_pct` is `dot * 100`. That equals cosine only when both vectors have unit length.
- Pass `metric="cosine"` when either side may be unnormalized. Any other metric value raises `ValueError`.
- `dot_topk` does not check vector length. The in-process engines in `cosa.memory.local_embedding_engine` return unit-length vectors. `lupin_model_server` does not normalize. A live dev probe returned norms of 22.35 (prose) and 24.47 (code). The default metric is wrong for those vectors, and `embedding_regeneration` accepts a band of 5.0 to 60.0. The `vector_search` docstring records a query norm of 19.809 against stored rows at 1.000 that turned a true cosine of 0.517 into 1024.15%.

## How to extend
- Subclass `BaseRepository[ThatModel]` under `cosa.rest.db.repositories`. One module per repository is the convention. Put its model in `cosa.rest.postgres_models` or `cosa.rest.db.vector_store_models`. The first holds the tasks, notifications, auth, approval-setting, push-token, prediction-log, job-history and server-lifecycle models. The second holds the input-and-output rows, embeddings, snapshots, query log, gist cache, synonyms and prediction decisions.
- The package `__init__` re-exports only eight names (the base and the auth and token repositories), loaded lazily. Import any other repository from its submodule.
