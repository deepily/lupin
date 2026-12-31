---
capability: forecast-pairs-run-script
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.arm_forecast_pairs.add_missing_columns@81c1da4734
  - scripts.arm_forecast_pairs.archive_ids@f0114b6c7e
  - scripts.arm_forecast_pairs.eligible_without_meaning@0e60805269
  - scripts.arm_forecast_pairs.forecast_all@e0a138878e
  - scripts.arm_forecast_pairs.full_sample@5ae9b16224
  - scripts.arm_forecast_pairs.import_live@6a5c9a71c1
  - scripts.arm_forecast_pairs.main@71b6fd13c1
  - scripts.arm_forecast_pairs.matched_budget@9ea1fb5677
  - scripts.arm_forecast_pairs.prepare_work@3e9a66e07b
  - scripts.arm_forecast_pairs.record_sample@640c78f808
  - scripts.arm_forecast_pairs.run_forecast@aa2dedcaf6
  - scripts.arm_forecast_pairs.run_full@e336a00a80
  - scripts.arm_forecast_pairs.sample_open_ids@a2fbf2652c
  - scripts.arm_forecast_pairs.store_of@04ffbe1ece
---
# Forecast pairs run script: forecast and full stages

`src/scripts/arm_forecast_pairs.py` runs every forecasting arm on a scratch copy of the archive, for [[judge-validation]]. The live database is only read. The third stage is [[forecast-pairs-output-stage]].

## What it does
- `forecast` (`run_forecast`): `prepare_work` copies the run 2 database and vector cache. `add_missing_columns` and `import_live` bring the copy up to date. `forecast_all` runs each missing forecast. Both principles arms take their version suffix from `principles_forecast.version_suffix()`, and a progress line prints after every hundredth card and after the last.
- The cards are `archive_ids` and `sample_open_ids`. `matched_budget` measures the evidence budget the principles arm uses.
- `full` (`run_full`): two full-reply arms on a seeded sample from `full_sample`. `record_sample` writes the sample down before any model call.
- `store_of` builds the answer history arm's case store. `eligible_without_meaning` replaces its eligibility rule.
- `main` runs one of the three stages.

## Don't
- Don't reuse a work folder for another sample: `record_sample` raises `ValueError`.
