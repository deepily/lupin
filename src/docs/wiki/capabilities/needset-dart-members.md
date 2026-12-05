---
capability: needset-dart-members
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_needset.strip.dart_placeholders@6bc002892b
  - lupin_mcp.reuse_needset.strip.dart_strip@63012bbd70
  - lupin_mcp.reuse_needset.strip.dart_results@0d6aab6322
---
# Need set: Dart members

Reads and strips Dart members for the need set, so a repo written in Dart can be drawn from. The other languages are on [[needset-member-text]].

## Reading
- `dart_results` gives, for Dart records, the result shapes `script_results` gives for script records: text, shape or strip.
- In strip mode, a Dart kind the need form has no opening for takes the nearest form (`DART_FORMS`). A constructor is a method; an enum, mixin or extension is a class. Text and shape keep the record's own kind.
- It makes one call of the Dart extractor with bodies, and finds each member by file, name and line. An empty list starts no Dart process.
- A class has no body entry. It comes back as not ok, or raises `STRIP_FAILED` when strict is set.

## Stripping
- `dart_placeholders` gives the script step's placeholders. The member is `NAME` and its class `CLASS`.
- Each folder and the file stem is `MODULE`, and the declared names are `ARG1` onwards.
- A name keeps the first placeholder it is given. Names under three characters are not replaced.
- `dart_strip` replaces those names as whole identifiers, also right after an interpolation `$`, and lists the forbidden names longest first.
