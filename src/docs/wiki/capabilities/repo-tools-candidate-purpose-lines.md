---
capability: repo-tools-candidate-purpose-lines
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.candidates.purpose_lines.prompt_hash@b1400b5db7
  - cosa.repo.symindex.candidates.purpose_lines.default_screen@e2d75b75f7
  - cosa.repo.symindex.candidates.purpose_lines.load_lines@4f72b6cb2a
  - cosa.repo.symindex.candidates.purpose_lines.judge_purpose@3442c440e7
  - cosa.repo.symindex.candidates.purpose_lines.write_purpose_lines@49caa2c5e0
  - cosa.repo.symindex.build.attach_purposes@52c5bc3b00
  - cosa.repo.symindex.candidates.purpose_lines.read_rows@7b707ec6e3
---
# Candidate purpose lines

A purpose line is one sentence that says what an index entry is for. The writer is asked for at most 25 words, starting with a verb. It is written once per pin by a bounded Claude Code job and never regenerated on read. The prose index and the prose vectors use it.

## Store
- Rows are JSON lines in `purpose.jsonl`: `pin`, `purpose`, `prompt_hash` and `writer_version`.
- `load_lines( store_path )` returns `{ pin: row }`. A missing file is `{}` and the first row for a pin wins. It reads through `read_rows( path, torn=None )`, the one reader of the file, which skips a torn last line and appends it to `torn`.
- `prompt_hash()` is the first 16 hex characters of the sha256 of the prompt text, so a prompt change is visible in every row.

## Writing
- `write_purpose_lines( entries, writer, store_path, writer_version, screen, batch_size=25 )` sends only entries that pass the sendable screen and have no stored line. The writer receives ids only, never source text. It returns `written`, `kept`, `dropped_screen`, `dropped_output` and `missing`. Stored rows are never rewritten; a changed pin gets a new row.
- `judge_purpose( purpose, hits )` returns None for an acceptable line, else `not_text`, `empty`, `too_long` (over 25 words) or `screen:<kinds>`. The verb start is not checked. A rejected line is listed, never stored.
- `default_screen()` returns the index's own `sendable` and `c1_hits` from `lupin_mcp.reuse_tools`, imported on first use.
- `attach_purposes` adds each record's stored purpose line to a copy of it, keyed by pin. It takes `{ pin: line }` or the stored rows `load_lines` returns, and attaches the text either way. A record with no line comes back as the same object, and none is changed in place.
