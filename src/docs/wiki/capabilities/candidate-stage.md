---
capability: candidate-stage
status: built; used by check_exists on the packed live path
plan: src/rnd/v0.2.2/2026.09.30-wiki-and-jev-for-code-reuse-review/2026.10.14-reuse-lookup-candidate-stage-plan.md
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.candidates.storage_paths.shortlist_size@4587ee8530
---
# Candidate stage

The candidate stage ranks the symbol index so that `check_exists` asks Jev about a shortlist, not every entry. The code exists. This page is the map; each part has its own page.

## Where each part lives
- Ranking (BM25, rank fusion, the wiki page list): [[repo-tools-candidate-ranking]] in `cosa.repo.symindex.candidates`.
- Vectors: [[repo-tools-candidate-vector-store]], [[repo-tools-candidate-vector-build]] and [[repo-tools-candidate-vector-freshness]]. Purpose lines: [[repo-tools-candidate-purpose-lines]].
- Search and the resident process: [[repo-tools-candidate-search]] and [[repo-tools-candidate-stage-and-resident]]. Paths and keys: [[repo-tools-candidate-storage-paths]].
- Shadow audit of "write new" verdicts: [[repo-tools-candidate-shadow-audit]] and [[repo-tools-candidate-shadow-audit-queue]].
- Offline comparison of the five arms: [[repo-tools-candidate-arms-wiring]], with its metrics, run-inputs, measure and report pages.

## How the lookup uses it
- `lupin_mcp.reuse_tools` builds a `CandidateStage` client (`lupin_mcp.reuse_candidates`) only on the packed path, when `LUPIN_REUSE_JEV_PACK_SIZE` is set. Without it every `check_exists` sweeps all entries.
- The client reads the live vector set from the INI storage folders. It asks the Lupin server's resident search for the shortlist, because the cosa-voice process cannot import numpy.
- K, the shortlist size, is the INI key `reuse candidate shortlist size`, 128 as shipped, read by `shortlist_size`. It has no default, and a missing key fails the lookup.
- It defaults to the concat-vector arm (Rick's ruling). The INI key `reuse candidate shortlist arm`, or the variable `LUPIN_REUSE_CANDIDATE_ARM`, names another arm; `B2w` is the one that takes the wiki list. A policy with a band asks again at K 512 when the first sweep sits near a cut-off, and sweeps the extra entries. The shipped policy has no band, so it never does. Rick ruled the band off. The 0.076 fit stays in the policy header comment of `verdict.py`.
- **Need expansion (on by default).** The INI key `reuse candidate need expansion enabled` turns it on, and the variable `LUPIN_REUSE_CANDIDATE_NEED_EXPANSION` overrides it. Each lookup then makes one text-only model call (`lupin_mcp.reuse_expansion`, tools off, the need sentence only). It returns three paraphrases and five identifier words. The client embeds them and sends them as `extra_queries`. The resident search fuses their lists with the need's own into the same shortlist of K, so the judge packs stay the same. The expansion is recorded in the receipt's `candidate_stage` block. A replay and a widening reuse it and ask no model. A failed or unreadable reply searches without expansion. See [[reuse-need-expansion]]. The INI key `reuse candidate need expansion protected head` defaults to 64 and is read only when the switch is on. It keeps the plain need's own first 64 ids in the shortlist, so the expansion cannot push them out. With the switch false nothing changes. Offline on the 70 real answers, 60 reached the shortlist before and 69 after, with none of the 60 hits lost.
- `check_exists` and `fetch_similar` sweep only the shortlist, route `candidates`. A sweep-only call, an `include_tests` call and the `provides` question sweep every entry, route `full`.
- A stage that fails on its first call answers `UNCERTAIN_READ_SOURCE` with `CALL_FAILED` in its causes, and nothing is swept. If only the widening call fails, the first sweep's decision stands with `CALL_FAILED` added. The receipt's `candidate_stage` block names the error.
- `lupin_mcp.reuse_redact` blanks emails, URLs, IP addresses, absolute paths and credential-shaped tokens in the need before anything is asked. Known lupin routes are kept.
- `page_candidates` in `reuse_tools` lists the wiki pages that feed the wiki list of arm `B2w`.

## Don't
- Don't expect a replay after a vector-set rebuild to work. It raises `VECTOR_SET_REPLACED` when the manifest hash on disk differs from the receipt's.
- A widening that was answered from another vector set than the first search records that set's hash as `widened_manifest_hash`. One whose freshness differs from the first search's records it as `widened_freshness`. Neither key is written when the two searches agree. A replay reads only `widened_manifest_hash`, never `widened_freshness`. It raises `WIDENED_FROM_ANOTHER_SET` when the hash is there, because the widened ids cannot be rebuilt from the first set.
- Don't catch a message. Catch the `CandidateError` code.
- Don't expect the shadow audit to run by itself. Nothing in `lupin_mcp` or the server calls it yet.
- See [[reuse-search-tools]] for what a lookup sends to Jev.
