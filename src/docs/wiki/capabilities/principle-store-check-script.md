---
capability: principle-store-check-script
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - scripts.check_principle_store_speed.module_at@469e250ab2
  - scripts.check_principle_store_speed.old_code@61f1985332
  - scripts.check_principle_store_speed.archive_copy@1a65c3fc99
  - scripts.check_principle_store_speed.shape@5d0c57dbc2
  - scripts.check_principle_store_speed.timed@0c5d5b40c3
  - scripts.check_principle_store_speed.retrieve_both@8fd2dc08d4
  - scripts.check_principle_store_speed.compare_card@7053fe98ff
  - scripts.check_principle_store_speed.stored_cards@102f97ce77
  - scripts.check_principle_store_speed.run_check@d0194f59da
  - scripts.check_principle_store_speed.main@32759be74e
---
# Principle store check script

`src/scripts/check_principle_store_speed.py` replays an archive run's cards through the principle retrieval and status code of an earlier commit and of this tree, and compares them. What the compared code does is on [[principle-retrieval]] and [[principle-status-derivation]].

## Run it
- `check_principle_store_speed.py --archive <folder> --base <commit> [--every N] [--offset K] [--limit N]`, pinned to a tree.
- The folder holds `archive.sqlite` and `embeddings.json`. With `--every N`, offsets 0 to N-1 split a full run.
- `main` prints the summary as JSON. It returns 1 when any card differs, else 2 when no card kept a principle, else 0.

## How it compares
- `module_at` executes one source file as a commit holds it, as a new module. `old_code` loads that commit's status and retrieval modules and rebinds retrieval's status names to the commit's own.
- `archive_copy` copies the database to a temporary folder, adds the columns the models hold and the archive lacks, and removes the copy on exit.
- `stored_cards` lists the principles forecast rows, oldest ask first.
- `run_check` takes each card's query vector from the archive's embedding cache. A card with none is counted and skipped, so nothing is embedded.
- `retrieve_both` gives both sides one shared cosine search, each in its own session. `timed` times the retrieval without that search.
- `shape` is what is compared: kept ids with similarity, status, conditions and caveat, the available count, short, the dropped list and the prompt block.
- `compare_card` compares retrieval with the applicability check and caveats off and on. It then compares every status, once with the INI switches and once with condition keys and source dedup both on.

## Don't
- Don't read exit 2 as a pass. No principle was kept, so nothing was shown.
- Don't read `stored_selection_equal` as a pass condition. It only counts cards whose selection equals the ids the run stored.

## Invariants
- The archive is only read, and no model or embedding service is called by the script's own code.
