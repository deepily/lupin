---
capability: rest-data-vector-store-models
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.rest.db.vector_store_models.InputAndOutput@7a1dd8d380
  - cosa.rest.db.vector_store_models.QuestionEmbedding@13408158ca
  - cosa.rest.db.vector_store_models.EmbeddingCache@ff2aa39221
  - cosa.rest.db.vector_store_models.GistCache@b1cd39113b
  - cosa.rest.db.vector_store_models.CanonicalSynonym@0265d10e94
  - cosa.rest.db.vector_store_models.QueryLog@63c01a1e29
  - cosa.rest.db.vector_store_models.PredictionDecision@26dc60cb5a
  - cosa.rest.db.vector_store_models.SolutionSnapshot@cf2912b408
---
# Vector store models

Eight SQLAlchemy models for the pgvector tables, registered on the same `Base` as `cosa.rest.postgres_models`, so alembic autogenerate and the empty-database bootstrap see them. Every vector column is 768 wide (`EMBEDDING_DIM`). The repositories that query them are in [[db-repositories]], the engine and migrations in [[db-session-and-schema]].

## What it does
| Model | Table | Key | Holds |
|---|---|---|---|
| `InputAndOutput` | `input_and_output` | `id`, bigint | one input with its `output_raw` and `output_final` text, the vectors `input_embedding` and `output_final_embedding`, and a nullable text `user_id`, the account the row was written for (null for a caller with no signed-in user and for rows older than the column) |
| `QuestionEmbedding` | `question_embeddings` | `id`, bigint | question text and one vector; btree on `question` |
| `EmbeddingCache` | `embedding_cache` | `id`, bigint | `normalized_text` and one vector; btree on the text |
| `GistCache` | `gist_cache` | `id`, bigint | verbatim, normalized and gist questions, no vector |
| `CanonicalSynonym` | `canonical_synonyms` | `id`, string | three embeddings and a confidence for exact-match lookup |
| `QueryLog` | `query_log` | `id`, string | query telemetry with three unsearched vectors and cache-hit flags |
| `PredictionDecision` | `prediction_decisions` | `id`, string | the forecaster's question, category, value and `question_embedding` |
| `SolutionSnapshot` | `solution_snapshots` | `id_hash`, string | answer, code and summary text with seven vectors |

## Don't
- Don't build an index for cosine. The HNSW indexes use `vector_ip_ops`, the class for the `<#>` inner-product operator, and the module rules out cosine `<=>`.
- Don't expect an index on every vector. Only `prediction_decisions.question_embedding` and the snapshot `question_embedding` and `code_embedding` carry HNSW indexes (`HNSW_DOT_INDEXES`).
- Don't assume date columns are timestamps. `GistCache.created_date` and `last_accessed`, `PredictionDecision.created_at` and the snapshot dates are text.

## Invariants
- `input_and_output.input_embedding` has no vector index: most rows are duplicates, which gave wrong neighbours under HNSW, and an exact scan returns the right ones.
- `SolutionSnapshot.code` and `non_synonymous_questions` are text arrays; `synonymous_questions` is one string.
