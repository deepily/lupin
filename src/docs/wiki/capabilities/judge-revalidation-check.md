---
capability: judge-revalidation-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.judge_revalidation_check.load_config@8a2c16b37d
  - scripts.judge_revalidation_check.read_cards@906977b3ee
  - scripts.judge_revalidation_check.read_forecasts@bd51e660a8
  - scripts.judge_revalidation_check.eligible_pairs@eea1b3e9df
  - scripts.judge_revalidation_check.class_estimate@b9607d2b6b
  - scripts.judge_revalidation_check.count_classes@22d5decb79
  - scripts.judge_revalidation_check.arrival_buckets@db489e96d7
  - scripts.judge_revalidation_check.arrivals@bcfc649267
  - scripts.judge_revalidation_check.row_payload@27436505b3
  - scripts.judge_revalidation_check.RevalidationStore@f653212e35
  - scripts.judge_revalidation_check.file_rows@bc590f729e
  - scripts.judge_revalidation_check.build_report@6e02ba9420
  - scripts.judge_revalidation_check.live_store@9f972b7b40
  - scripts.judge_revalidation_check.live_sessions@7cd2870d91
  - scripts.judge_revalidation_check.main@b2bcc91822
---
# Judge revalidation check
`src/scripts/judge_revalidation_check.py` files a task row when a class of the answer judge that was never tested has enough new data to be validated. The judge was validated on yes answers only ([[judge-validation]]). Nothing schedules it. The `judge-revalidation` job left the job registry on 17 December 2026. The code is kept for a different kind of principle learning, so run it by hand.
- `load_config` reads the committed constants from `src/conf/judge-revalidation.json`: the cutoff, an aware time, and the classes.
- `live_sessions` opens the database in a read-only transaction that is rolled back. `read_cards` reads the cards the owner answered in the user interface after the cutoff, for the four judged card types. A blank or cancelled answer is left out.
- `read_forecasts` reads the live baseline's full-answer forecasts of the yes/no and multiple-choice cards. `eligible_pairs` builds the judge's pairs and keeps those the blind draw's own `eligible` filter keeps.
- The check has no labels, so each class is an estimate. `class_estimate` adds the validation's labelled count to the new count times the pairs per card times the share that validation measured. Pairs per card is 1 except for a class that counts cards, such as 203/68 for open-ended cards. It fires when the smallest estimate reaches the scoring floor of 30 per class.
- `count_classes` estimates every class of the config. A class counts either eligible pairs, of its card type and stance, or answered cards of its type.
- `arrival_buckets` groups the cards whose arrival is reported; no and neither are yes/no cards with that stance. `arrivals` counts what is new since the last run and the rate per week since the cutoff.
- `build_report` puts one run's figures together. `row_payload` writes the row at P5 keyed `epic:answer-signal-revalidate-` plus the class name with each colon and underscore made a dash, such as `epic:answer-signal-revalidate-yes-no-no`. Its body gives the count, the estimates, the arrivals and the floor, and says an estimate is not a label.
- `RevalidationStore` is the librarian tick's store adapter, filing under this check's own name. `live_store` builds it on the hooks' task-store client.
- `file_rows` files one row per firing class. A class whose key already has a row, in any state, is not filed again. A refused or failed store call raises.
- `main` prints the report, files rows, and writes the state file and job summary under `io/jobs/judge-revalidation/`. `--dry-run` writes and files nothing and takes no lock. A run that finds the lock held does nothing and returns 0.
- It returns 1 when no owner account is configured or the store fails, and leaves the state file as it was.
