"""
The five reuse tool descriptions a seat reads, word for word from the voice server.

Both servers register the tools of reuse_mcp_server.py, which pass these texts as descriptions.
They are string constants, so the docstring rules do not rewrite them.
The fixture src/tests/unit/fixtures/reuse-tool-descriptions.json holds the same texts, and a test compares them.
"""

CHECK_EXISTS = """Should this be built? Gives a verdict and the existing symbols that may do it.

Describe the need in one or two sentences before writing new code. The answer carries a
shortlist of existing symbols, the nearest entries, and a receipt_id to cite. UNCERTAIN_READ_SOURCE
always carries a `cause`; it means read the source of the shortlist and nearest entries, and is
never a guess. The cause NO_MATCH (nothing relevant found) does not rule the need distinct: read the nearest entries first.

The language argument is mandatory: py, ts, dart, or all. The search covers that language only,
and all is the explicit choice to look across languages. A call without it answers LANGUAGE_REQUIRED.

Args:
    need: what the new code would do
    language: py, ts, dart or all (required; there is no default)
    root: repository root to check; default is the git root of the working directory
    include_tests: also ask the test files (default false); the call then sweeps every record, so it is slower and dearer"""

FETCH_SIMILAR = """What does this symbol resemble? Returns the shortlist of similar existing symbols and a receipt_id.

Use it on each new definition in a diff. `entry` is the symbol id as listed in the index, for
example "cosa.rest.task_store_owed.park_reason_is_stale". The symbol itself is excluded.

The language argument is mandatory: py, ts, dart, or all. It is never inferred from the entry,
so a language other than the entry's own is a deliberate cross-language look. A call without it answers LANGUAGE_REQUIRED.

For a Python entry the answer also holds same_body. It lists definitions whose body matches once names and
docstrings are ignored. The code is compared, not judged by the model. Read each one. null means nothing was compared.

Args:
    entry: symbol id
    language: py, ts, dart or all (required; there is no default)
    root: repository root; default is the git root of the working directory
    include_tests: also look among the test files (default false), and accept a test definition as the entry"""

READ_CAPABILITY = """Read capability pages from the code wiki by slug. No model call; returns the page text and a receipt_id.

Args:
    names: capability slugs, for example ["task-store"]
    root: repository root; default is the git root of the working directory"""

RECORD_SEARCH = """Search the tree for the nearest existing code and record the search. No model call.

Run it before ruling that new code is distinct. It searches the working tree for three to six terms
and returns the five nearest definitions and a search_id to cite. Read each candidate's source.
Give exactly one of receipt_id and entry. An entry has no receipt, so it needs a language: py, ts, dart or all, with no default.

Args:
    receipt_id: id returned by check_exists or fetch_similar
    entry: symbol id, when there is no receipt
    extra_terms: terms to add to the derived ones, three to six in all
    language: for an entry search only; py, ts, dart or all
    root: repository root; default is the git root of the working directory"""

REPLAY = """Re-check a receipt_id: the stored result, a re-run against the frozen index, and a re-run at HEAD.

The frozen re-run tests that the receipt's inputs reproduce its result. The HEAD re-run tests
whether the code or the model still agrees. A damaged or missing input answers with a named
error and never a verdict.

Args:
    receipt_id: id returned by another reuse tool
    root: repository root; default is the git root of the working directory"""

DESCRIPTIONS = {
    "check_exists"    : CHECK_EXISTS,
    "fetch_similar"   : FETCH_SIMILAR,
    "read_capability" : READ_CAPABILITY,
    "record_search"   : RECORD_SEARCH,
    "replay"          : REPLAY,
}
