---
capability: doc-lint-onboarded-repo-markdown
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.doc_lint.markdown_scope.ScopeError@57fb43978a
  - cosa.repo.doc_lint.markdown_scope.parse_scope@b624121a8e
  - cosa.repo.doc_lint.markdown_scope.class_of@dd21e018e0
  - cosa.repo.doc_lint.markdown_scope.read_scope@69f11686d0
  - cosa.repo.doc_lint.markdown_scope.scope_filter@46c1327541
  - cosa.repo.doc_lint.md_lint.page_waivers@d6338d8aa8
  - cosa.repo.doc_lint.md_lint.lint_source_with_waivers@f416078ac5
---
# Doc-lint for an onboarded repo's Markdown
The page classes and waivers that apply to another repo's Markdown. The linter itself is on [[doc-lint-markdown-comments-and-tools]]; the key naming the scope file is on [[repo-tools-code-health-gate-settings]].

## Page classes (`markdown_scope`)
- Each scope-file line is a class and one path, a `.md` file or a folder ending in a slash. The classes are `reference`, `record`, `record-lines`, `warn` and `exempt`.
- `parse_scope` returns `( path, class )` pairs and raises `ScopeError` for a bad or repeated line. `class_of` takes the longest match; an unlisted page is `reference`.
- `read_scope( root, rev, rel )` reads the file as `rev` has it, so a change cannot loosen its own classes. A missing file gives no entries and a notice.
- `scope_filter( entries, out )` builds the `keep` callable of `cli.run_linter`. `exempt` drops every finding. Both record classes drop `iso-date`, `bare-ref`, `dated-banner` and `reference-length`. `warn` prints findings without refusing. Page-level rules hold only for `reference` and `record`.

## Waivers (`md_lint`)
- `page_waivers` reads `<!-- doc-lint: waive <rule> -- <reason> -->` markers. The reason needs a word of three letters, and a marker in a closed fence or a code span is text.
- `lint_source_with_waivers` is `lint_source` less the findings a same-line marker names. The onboarded-repo gates use it; Lupin's own commit gate does not.
