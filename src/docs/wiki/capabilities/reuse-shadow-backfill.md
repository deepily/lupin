---
capability: reuse-shadow-backfill
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_shadow_backfill.lookups_in_window@c82a6a1baa
  - lupin_mcp.reuse_shadow_backfill.audit_population@fcbb70e66a
  - lupin_mcp.reuse_shadow_backfill.backfill@e0224ad509
  - lupin_mcp.reuse_shadow_backfill.receipt_loader@9cf4c0def3
  - lupin_mcp.reuse_shadow_backfill.main@6ba5b572c3
---
# Reuse shadow audit backfill

`lupin_mcp.reuse_shadow_backfill` queues a seeded random draw of past lookups for the shadow audit ([[reuse-shadow-audit-wiring]]). The live sampler takes about 1 lookup in 100, so the miss-rate bound would otherwise wait weeks.

- `python -m lupin_mcp.reuse_shadow_backfill --seed <n>` queues a seeded random draw of recent lookups as random samples. Rick ruled it on 4 December 2026: 60 lookups from the last 7 days, which are the defaults of `--count` and `--days`. `--dry-run` draws and prints without writing.
- `lookups_in_window` dates each lookup by its call-log `ts`, because a receipt carries no time. It keeps `check_exists` calls with a receipt id and no error.
- `audit_population` keeps the lookups whose receipt loads, passes `audit_inputs` and is not held (`is_held`, [[repo-tools-candidate-shadow-audit-queue]]), one per lookup. It counts every lookup it leaves out under its reason.
- The draw is `duplicate_check_self_consistency.draw`, the seeded draw the sampling tools share, over the population sorted by receipt id. `backfill` writes `shadow-audit/backfill-<time>-seed<seed>.json`, holding the seed, the window, every population id and the picks, before it queues anything. So the file alone repeats the draw.
- Each pick goes through `enqueue_pending` with `known_miss` false and no lookup count, under the live queue cap `pending_cap`. A pick the cap refuses is counted in `queue_full`. The switch is per repo: `external repo <name> reuse shadow audit enabled`, for the repo that `--root` belongs to. It exits 3 when that audit is switched off and 1 when there is no call log.
