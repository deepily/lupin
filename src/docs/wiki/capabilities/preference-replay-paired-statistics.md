---
capability: preference-replay-paired-statistics
pin_algorithm: py3.13.xaad549/ts5.9.3
pins:
  - cosa.research.preference_replay.pairing.pair_by_ask@038666c1d2
  - cosa.research.preference_replay.power.minimum_detectable_gain@b778a9985d
  - cosa.research.preference_replay.power.power@697cd916db
  - cosa.research.preference_replay.report_lint.ReportRefused@0f8bfef095
  - cosa.research.preference_replay.report_lint.check_report@07c8f88a0e
  - cosa.research.preference_replay.report_lint.refuse_archive_cohort@5a2927432b
  - cosa.research.preference_replay.report_lint.table_findings@3b44fe3acb
---
# Preference replay: pairing, power and report lint

Three small pure modules for the retrospective re-score of two forecasting arms. The reports around them are [[preference-replay-reports]].

## What it does
- `pairing.pair_by_ask( records_a, records_b )` puts the second arm's replay records in the first arm's ask order. It pairs by ask id within one snapshot, never by position, and raises `ValueError` when the two lists differ.
- `power.power( gain, disagreement, cards )` gives the chance that a two-sided paired test finds a gain of that size. The figures come from the share of cards on which exactly one arm is right.
- `power.minimum_detectable_gain( disagreement, cards )` returns the smallest gain the cards detect at the target power, or None with the reason.
- `report_lint.table_findings` lists what is wrong with one report table, such as a missing unit, denominator or interval. `check_report` raises `ReportRefused` naming every finding.
- `report_lint.refuse_archive_cohort` lets only the prospective window into a confirmatory path.

## Don't
- Don't read the power figures as exact. They use a normal approximation and treat cards as independent, which one owner's cards are not.
