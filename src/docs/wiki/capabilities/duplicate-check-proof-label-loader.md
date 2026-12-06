---
capability: duplicate-check-proof-label-loader
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.duplicate_check.proof.label_load.key_rows@18eed9d6c1
  - cosa.repo.duplicate_check.proof.label_load.pair_key_labels@83ea19795a
  - cosa.repo.duplicate_check.proof.label_load.third_votes@ce4a654a08
  - cosa.repo.duplicate_check.proof.label_load.disputed_items@61090437b8
  - cosa.repo.duplicate_check.proof.label_load.supplement_rows@dd327fdd98
  - cosa.repo.duplicate_check.proof.label_load.resolved_labels@b0ccccd123
  - cosa.repo.duplicate_check.proof.label_load.fingerprints@76469ea0e3
  - cosa.repo.duplicate_check.proof.label_load.unsure_pair_keys@51041bcc53
---
# Duplicate checker proof: the label loader

Turns the reviewers' pair labels and the answer key into the `{ pair key: bool }` that `proof_run` takes. The packets and key come from [[duplicate-check-proof-label-packets]]; the label rule is in [[labelling-pair-labels]].

## What it does
- `key_rows` reads the item rows of the answer key.
- `pair_key_labels` turns one reviewer's labels file into `{ pair key: bool }`, with the key written as `label_key` writes it. An unsure label counts at its leaning choice.
- `pair_key_labels` refuses labels for an item the key does not know.
- `resolved_labels( ..., excluded=() )` settles every pair from two reviewers with `resolve_label`. A third rater's file may settle each disagreement; that rater labels only the disputed pairs.
- A supplement is labels for pairs the run's key lacks. It lives in files of its own, so the frozen labels files stay as they were. `supplement_rows` reads its key. It refuses an item id or pair the run's key holds, and anything but two labels files. `resolved_labels` needs both reviewers on those pairs too. A split takes the supplement's third file if it names one, else a ruling. That file must label every disputed supplement pair and no other.
- `fingerprints` gives the sha256 of each label file used and of the answer key. It adds the rulings and third files when given, the supplement's key, files and third file when given, and the tree root. It hashes each file with `file_sha256` from [[utils-file-hash]]. `unsure_pair_keys` lists the pairs either reviewer's latest answer marks unsure, a supplement's included.
- `disputed_items` lists the items the two reviewers labelled differently. `third_votes` turns the third rater's file into votes on them, and an unsure label is a vote of `None`.
- A sure third label outranks a ruling. An unsure one leaves the pair to the ruling, passed in as `{ pair key: bool }`.

- `excluded` holds pair keys to leave out, each a disagreement that neither a majority nor a ruling settles. An excluded pair is not in the result. An unsettled disagreement that is not excluded still refuses, and an excluded pair that is not an unsettled disagreement raises `ValueError` naming it.

## Don't
- Don't start a proof run on one reviewer's labels. `resolved_labels` names the pairs either reviewer has not labelled, and the disagreements that have no ruling, and returns nothing until both are settled.
