---
capability: repo-tools-candidate-shadow-audit
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.candidates.shadow_audit.is_sampled@9cad6051f6
  - cosa.repo.symindex.candidates.shadow_audit.need_hash@b8cda2ce7e
  - cosa.repo.symindex.candidates.shadow_audit.compare@6b83df603b
  - cosa.repo.symindex.candidates.shadow_audit.audit_receipt@dc7affb22b
  - cosa.repo.symindex.candidates.shadow_audit.tally@28496707d6
  - cosa.repo.symindex.candidates.shadow_audit.audit_bound@944b3f8725
  - cosa.repo.symindex.candidates.shadow_audit.bound_for_verdict@1b3623f3cf
---
# Candidate shadow audit: sampling and bound

The shadow audit sweeps every symbol for a small share of lookups and compares the answer with the shortlist the stage kept. The receipts give an upper bound on how often the stage misses a true match. Nothing here makes a live call: the sweep transport is passed in. The queue half is in [[repo-tools-candidate-shadow-audit-queue]]. Each repo has its own receipts, queue and settings, so its bound measures its own lookups ([[reuse-shadow-audit-wiring]]).

## Sampling and judging
- `is_sampled( need, generation, rate=0.01 )` hashes the generation and need into 10,000 buckets, so a lookup is always in or always out. A rate outside 0 to 1 raises `AUDIT_RATE_INVALID`.
- `need_hash( need )` is the sha256 of a need, so a receipt names a need without keeping its words.
- `compare( live_verdict, full_verdict, causal_ids, candidate_ids )` returns `miss` when the full sweep matched and none of its causal ids was kept. It returns `inconclusive` when the sweep could not decide or matched with no causal id, and `ok` otherwise. An optional `full_cause` of `NO_MATCH` marks a sweep that found nothing as decided, not inconclusive. Rick ruled on 4 December 2026 that some uncertain sweeps are scored on their shortlist. That is an `UNCERTAIN_READ_SOURCE` sweep whose only cause, in `full_causes`, is `LOW_CONFIDENCE`. It is `uncertain_miss` when the stage did not keep the shortlist's first id, and `uncertain_ok` when it did. An empty shortlist or any other cause beside it stays `inconclusive`.
- `audit_receipt( need, language, generation, index_sha, live, sweep, today, known_miss=False, exclude_id=None, tie=None )` builds the receipt dict. It carries `known_miss`, `exclude_id` and `tie` as given and passes the sweep's cause and causes to `compare` when it has them. It stores them as `cause` and `causes`, so an inconclusive receipt says why. Both are None when the sweep gave none, and in a receipt written before they existed. On an `uncertain_miss`, `missed_ids` holds the shortlist's first id. Its id is 16 hex characters of a hash of need hash, generation, index sha and excluded id, so a repeat is one receipt.

## The bound
- `tally( receipts, language, generation, known_miss=False, tie=None )` returns `audits` (full-confidence `miss` and `ok` only), `misses`, `inconclusive` and `bound`. It counts the audits scored on a low-confidence shortlist apart, as `uncertain_audits` and `uncertain_misses`. Those never reach the bound. Receipts of another language or generation are not counted. Only receipts whose `known_miss` equals the argument are counted, so the random-sample bound never mixes in audits of found duplicates. With `tie`, only known-miss receipts of that tie kind are counted.
- `audit_bound( misses, n )` is the 95% one-sided upper bound on the miss share. It is 1.0 for no audits, `1 - 0.05 ** ( 1 / n )` for no misses, and the Wilson bound otherwise. Bad counts raise `AUDIT_COUNTS_INVALID`.
- `bound_for_verdict( data_dir, language, generation )` is `tally` over the receipts on disk.
