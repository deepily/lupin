---
capability: duplicate-check-proof-label-packets
pin_algorithm: py3.13.x58e977/ts5.9.3
pins:
  - cosa.repo.duplicate_check.proof.label_prep.monolith_every_definition@66a96b13cc
  - cosa.repo.duplicate_check.proof.label_prep.monolith_definitions@d2e7965311
  - cosa.repo.duplicate_check.proof.label_prep.monolith_candidates@8ede1031bb
  - cosa.repo.duplicate_check.proof.label_prep.unordered_key@73bdda79d6
  - cosa.repo.duplicate_check.proof.label_prep.item_id@b6a2e0ea4f
  - cosa.repo.duplicate_check.proof.label_prep.pair_item@b3d5b13847
  - cosa.repo.duplicate_check.proof.label_prep.prepare@089967022e
  - cosa.repo.duplicate_check.proof.label_prep.save_doc@8e644e313a
  - cosa.repo.duplicate_check.proof.label_prep.source_provenance@f107c02e10
  - cosa.repo.duplicate_check.proof.label_prep.run@629e685568
  - cosa.repo.duplicate_check.proof.label_prep.tree_definitions@a8ea64d913
  - cosa.repo.duplicate_check.proof.label_prep.live_wiring@7b6b6b3789
  - cosa.repo.duplicate_check.proof.label_prep.main@efb8faa1a2
---
# Duplicate checker proof: blind packets and the answer key

The second half of `label_prep.py`: the monolith pairs, the blind items, the packets and the command. Planting is on [[duplicate-check-proof-label-planting]]. The labelling tools are on [[labelling-tools]].

## Monolith pairs
- `monolith_every_definition( root )` refuses unless `notifications.js` is the pinned blob. It copies the file to a temporary tree at the same path and returns every definition, of any size.
- `monolith_definitions( root, min_nodes )` returns those of that many nodes or more.
- `monolith_candidates` builds candidate pairs from two sources. The structural source is jscpd and `dups` over the copy, merged, up to 30 pairs. `dups` is handed every definition, not only the large ones, because it numbers a repeated name before its own size cut. Nearest neighbours by body vector then fill the list to 60. It returns the definitions, the pairs and the blob sha.

## Blind items
- `unordered_key( a, b )` joins two ids sorted. `item_id` hashes that key into an opaque `pair-` id, so an item says nothing about its source, stratum or order.
- `pair_item( first, second, seed )` makes one item holding only the two texts. The seed and the pair key decide which text is a. A key row names the id that is a.

## Packets and key
- `prepare` builds one item per planted pair and monolith pair. It writes `packets/packet-<reviewer>.jsonl`, with the same items in a different order each, and `key/answer-key.json` once. It raises `FileExistsError` if the key exists, before anything is written.
- The key maps each item id to its ids, which side is a, its kind and its stratum or source. It also records the `source_commit` and `index_generation` the pairs were cut from, and `prepare` refuses to write without them. `source_provenance( root )` reads them from the tree: the full id of HEAD and the live generation folder name. Its spec comes from the repo's `index *` keys. It refuses a tree with uncommitted tracked changes. It also refuses an index that `is_fresh` calls stale. So the commit is the one the index was built from. A packet holds the item ids and texts only.

## Command
- `save_doc` writes the planted document to a temporary file and renames it. The file holds the old document or the new one, never half of either.
- `run` plants 60 pairs, 60 percent script and 40 percent Python, unless the pool holds Dart, when each language gets the share `select_pools` drew. Only a Lupin checkout has monolith pairs; any other repo's samples all come from its own pool and its key records no monolith blob. A pool that holds Dart also reports counts by judged kind and the kinds with no planted pair. A failed pair is replaced by the next original in the order. `top_up_alikes` then adds work-alikes, so the total can pass 60. It saves them to `key/planted.json` before the monolith step, and after each top-up wave, so a later failure costs no model call. The file also records the seed, count and config hash. A run that finds a file made for other values, or for none, raises `ValueError` before any model call. A tree that cannot name its commit and index generation raises `PROVENANCE_MISSING` first. It then returns the packets and key path. It also returns planted and failed counts by stratum, and monolith pair counts.
- `tree_definitions( root, config=None )` reads only files of the repo's `duplicate check languages`, under its spec's source dirs and exclude. `server_defs` are the Python files of the spec. In a Lupin checkout `client_defs` are the tracked script files of the client folder except the monolith. In any other tree they are the spec's script and Dart files. It raises `EXTRACT_INCOMPLETE` naming a Dart file that did not parse or whose account does not close. `live_wiring` adds the three model asks (Fable rewrites, the need-writer model, Opus work-alikes) and the shape readers, keyed `py`, `ts` and `dart`.
- `main` takes `--out`, an optional `--claude-cli-path` and an optional `--root`, the checkout of the repo to prove (else the project root). It checks the frozen configuration against the live one, runs, prints JSON and returns 0. It raises `CONFIG_DRIFT` if they differ.
