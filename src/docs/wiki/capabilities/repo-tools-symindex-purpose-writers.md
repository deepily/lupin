---
capability: repo-tools-symindex-purpose-writers
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.candidate_build.make_writer@f39e8ef9c1
  - cosa.repo.symindex.candidate_build.make_agy_writer@4b4de31477
  - cosa.repo.symindex.candidate_build.AgyPurposeWriter@643d1c3933
  - cosa.repo.symindex.candidate_build.writer_version_of@53cb34e0ca
  - cosa.repo.symindex.candidate_build.read_purpose_reply@57346215e3
---
# Purpose-line writers
Which model writes the purpose lines of a vector build ([[repo-tools-symindex-vectors-refresh]]).

## Choosing
- `make_writer` reads `external repo <name> model transport` for the main checkout's folder name. `claude`, the default, is `make_job_writer`, a bounded Claude Code job. `agy` is `make_agy_writer`, and nothing is submitted to the server.
- An unknown setting, a blank `symindex purpose writer agy model` or an unusable agy binary raises `DEPENDENCY_MISSING`.

## The agy writer
- `AgyPurposeWriter` reads each definition's source on the host and sends the batch in one agy call, each entry inside random-suffix tags.
- `source_of` returns a Python definition to its end, else 80 lines from its line, cut to 10,000 characters. An unreadable entry is not sent.
- `writer_version_of` stores its lines as `agy-1` and every other writer's as `bounded-cc-1`.

## Reading a reply
- `read_purpose_reply( send, where )` asks twice at most. A reply that is not valid JSON is saved under `io/json-recovery-failures`. A second bad one, or a reply that is not a list of `{ id, purpose }`, raises `ValueError`.
