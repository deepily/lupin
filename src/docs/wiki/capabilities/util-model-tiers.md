---
capability: util-model-tiers
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.model_spec.resolve_model@4bba8f094f
  - cosa.utils.model_spec.tier_model_id@646bb8470a
---
# Model tier names

A model setting in `lupin-app.ini` holds a tier name or a full model id. These two functions turn it into the id to call.

## What it does
- The tier names are haiku, sonnet, opus and fable.
- `resolve_model( value )` returns the tier's model id for a tier name, in any case. Any other value is returned stripped, and no INI key is read.
- `tier_model_id( tier )` reads the INI key `model tier <name>` each time it is called.
- With no configuration manager passed, one is built for the process, and its banner goes to stderr.

## Don't
- Don't write a full id into a setting that should follow its tier. Moving a tier to a newer model is then no longer a one-line INI edit.

## Invariants
- A blank value or an unknown tier raises `ValueError`. An absent tier key raises `MissingConfigKeyError`.
