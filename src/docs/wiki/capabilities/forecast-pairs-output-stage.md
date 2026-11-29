---
capability: forecast-pairs-output-stage
pin_algorithm: py3.13.xaad549/ts5.9.3
pins:
  - scripts.arm_forecast_pairs.arm_models@3a94da8813
  - scripts.arm_forecast_pairs.card_rows@093f8685f0
  - scripts.arm_forecast_pairs.count_table@b53db331be
  - scripts.arm_forecast_pairs.full_stage_forecasts@1ab61a1972
  - scripts.arm_forecast_pairs.history_rows@e119a6b9ce
  - scripts.arm_forecast_pairs.human_cards@f7782e5d61
  - scripts.arm_forecast_pairs.make_pairs@734fc6e575
  - scripts.arm_forecast_pairs.option_mismatch@fc50827933
  - scripts.arm_forecast_pairs.pair_id_of@c819f592f9
  - scripts.arm_forecast_pairs.refers_to_earlier@1fa90084bf
  - scripts.arm_forecast_pairs.run_pairs@4657bc6fcd
  - scripts.arm_forecast_pairs.stored_forecasts@57ecb49f72
  - scripts.arm_forecast_pairs.texts_of@ff735a037b
  - scripts.arm_forecast_pairs.write_outputs@01274f4efe
---
# Forecast pairs run script: the pairs stage

The `pairs` stage of [[forecast-pairs-run-script]] turns the stored forecasts into blinded pairs and a sealed key.

## What it does
- `run_pairs` reads `human_cards`, `stored_forecasts` and `full_stage_forecasts`.
- `make_pairs` builds the pairs with `texts_of`, `option_mismatch`, `refers_to_earlier` and `pair_id_of`. A pair never names its arm or model.
- `count_table` fills the receipt's counts. `history_rows` runs in the forecast stage, and its result reaches this receipt inside `forecast_run`.
- `main` builds the model ids with `arm_models`; `run_pairs` passes them to `make_pairs`, which puts them in the sealed key.
- `write_outputs` writes the pairs, key, receipt, the cards from `card_rows`, and a sha256 manifest.

## Don't
- Don't reuse an output folder: `write_outputs` raises `FileExistsError` rather than overwrite a drawn set.
