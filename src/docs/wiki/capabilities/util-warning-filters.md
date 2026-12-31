---
capability: util-warning-filters
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.warning_filters.ignore_pydub_invalid_escape@88398f666b
---
# Warning filters for third-party code

`cosa.utils.warning_filters` silences warnings from code we cannot edit. Each filter names one module, so it never hides a warning from our own code.

## What it does
- `ignore_pydub_invalid_escape` ignores `SyntaxWarning` for `pydub/utils` alone. pydub 0.25.1 has unescaped regex strings and no newer release.
- Call it before `import pydub`, because the warning fires while the module compiles. The podcast audio stitcher does.
- Calling it more than once is harmless.
