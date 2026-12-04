"""
Lupin's stdlib-only doc-lint rule modules, under the code_health package name.

Each name listed below is the same module object as `cosa.repo.doc_lint.<name>`, not a copy, so
the word list keeps one state. For now the files stay in cosa. A later change may move them here
and make the cosa names the re-exports.
"""
import importlib
import sys

SOURCE  = "cosa.repo.doc_lint"
MODULES = ( "rule_lists", "text_rules", "marker_counts", "dartdoc_lint", "md_lint", "links", "changed_ranges", "cli", "word_list" )

for _name in MODULES:
    _module = importlib.import_module( f"{SOURCE}.{_name}" )
    sys.modules[ f"{__name__}.{_name}" ] = _module
    globals()[ _name ] = _module
