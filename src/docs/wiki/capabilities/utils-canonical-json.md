---
capability: utils-canonical-json
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.canonical_json.canonical_json@9966002cf4
---
# Canonical JSON text

`canonical_json( value )` writes one stable JSON text, so equal values hash equally. The reuse tools and the answer sheet hash or compare this text.

- Keys are sorted, no optional whitespace is written, and non-ASCII characters are kept as they are.
- Writers that pass `ensure_ascii=True` give different bytes for non-ASCII input, so their hashes do not match this one.
