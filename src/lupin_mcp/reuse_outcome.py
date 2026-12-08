"""
Read the `REUSE-OUTCOME` lines of a review or plan document.

The line ties a lookup to what the diff did with it. It reads:

```text
REUSE-OUTCOME <receipt id> :: <search id> :: REUSED <symbol> | EXTENDED <symbol> | WROTE_NEW <difference> :: <plan path>#<step>
```
`REUSED` and `EXTENDED` take one symbol token and no free text after it. `WROTE_NEW` takes text with no " :: " in it.
This module reads the shape and gives the tokens `excluded` and `unindexed` their meaning.
It also checks that a real receipt and its search are in the call log, and that each outcome kind pairs with the ruling kind.
It also names the new definitions that have no outcome line.
It is handed what the log readers return and reads no log itself.
Nothing here sends anything or runs a model.
"""
import pathlib
import re

from cosa.repo.symindex.spec import SCRIPT_SUFFIXES, repo_keys, skipped, spec_for
from lupin_mcp.reuse_exit_gate import EXCLUDED_PREFIX, EXCLUDED_TOKEN, NO_CANDIDATE, unparsed_ruling_lines

UNINDEXED_TOKEN  = "unindexed"                                      # the receipt and search token for a file outside the index
LOCALS_MARK      = "<locals>"                                       # the index's mark of a function nested in a function
KIND_PAIRS      = { "DUPLICATE": "REUSED", "EXTEND": "EXTENDED", "DISTINCT": "WROTE_NEW" }   # a ruling kind and the outcome kind that goes with it (reviewer skill, step 4)

TEMPLATE_RECEIPT = "<receipt id>"                                   # the receipt slot of the skill's template line
TEMPLATE_SEARCH  = "<search id>"                                    # the search slot of the same line
STEP_PATTERN     = r"\d+(?:\.\d+)*-[A-Za-z0-9]+|diff"                # a section, a dash, then the step id such as 12.3-D1, or diff for a task row with no plan

OUTCOME_LEAD_RE = re.compile( r"^\s*REUSE-OUTCOME\b" )
TEMPLATE_RE     = re.compile( r"^\s*REUSE-OUTCOME\s+" + re.escape( TEMPLATE_RECEIPT ) + r"\s+::\s+" + re.escape( TEMPLATE_SEARCH ) + r"(?=\s)" )
OUTCOME_RE      = re.compile(
    r"^\s*REUSE-OUTCOME\s+(?P<receipt>[0-9a-f]{16}|excluded|unindexed)\s+::\s+(?P<search>rs-[0-9a-f]{10}|unindexed)\s+::\s+"
    r"(?:(?P<kind>REUSED|EXTENDED)\s+(?P<symbol>(?!::\s)\S+)|(?P<new>WROTE_NEW)\s+(?P<difference>\S(?:(?!\s::\s).)*?))"
    r"\s+::\s+(?P<plan>[^\s#]+)#(?P<step>" + STEP_PATTERN + r")\s*$" )


def parse_outcomes( text ):
    """
    Read the outcome lines of a document.

    Requires:
        - text is a string
    Ensures:
        - returns, in document order, one { receipt, search, outcome, detail, plan, step, line } dict per line that matches OUTCOME_RE
        - outcome is `REUSED`, `EXTENDED` or `WROTE_NEW`; detail is the symbol token, or the difference text for `WROTE_NEW`
        - line is the stripped text, so a later check can name it
        - lines inside a code fence are read like any other line
        - a template line and every line that does not open with the keyword are ignored
    """
    out = []
    for line in text.splitlines():
        m = OUTCOME_RE.match( line )
        if m: out.append( { "receipt": m.group( "receipt" ), "search": m.group( "search" ), "outcome": m.group( "kind" ) or m.group( "new" ),
                            "detail": m.group( "symbol" ) or m.group( "difference" ), "plan": m.group( "plan" ), "step": m.group( "step" ), "line": line.strip() } )
    return out


def unparsed_outcome_lines( text ):
    """
    Find the lines that open as an outcome line and do not read as one.

    Requires:
        - text is a string
    Ensures:
        - returns the stripped text of every line that opens with the keyword, is not a template line, and that OUTCOME_RE does not match, in document order
        - a template line is one whose receipt slot and search slot are both the template text; a line with only one placeholder is refused and listed
        - a line that does not open with the keyword is never returned
    """
    return unparsed_ruling_lines( text, OUTCOME_LEAD_RE, ( TEMPLATE_RE, OUTCOME_RE ) )


def is_indexed( path, root, config=None, name=None ):
    """
    Say whether the symbol index holds a file, by the indexer's own rule.

    Requires:
        - root is a repository root; path is a file path, relative to root or absolute
        - config and name are both None, which reads the process's own manager for root, or both given
    Ensures:
        - returns True when the path lies under a Python root with a .py suffix, a script root with a script suffix, or a Dart root with a .dart suffix
        - and the indexer's skip rule (a skipped directory name, file pattern or suffix) does not drop it
        - the roots, suffixes and skip rule are spec_for's and iter_files's own, so a file in a root that the index drops is not indexed
        - a path outside the tree is not indexed; the path need not exist
        - reads only the paths, not the tests scope, which the index builds separately
    """
    if config is None: config, name = repo_keys( root )
    spec  = spec_for( root, config, name )
    where = ( spec.root / path ).resolve()
    if not where.is_relative_to( spec.root.resolve() ): return False
    if skipped( where.relative_to( spec.root.resolve() ).as_posix(), spec.skip_parts, spec.skip_globs ): return False
    kinds = ( ( spec.py_roots, ( ".py", ) ), ( spec.js_roots, SCRIPT_SUFFIXES ), ( spec.dart_roots, ( ".dart", ) ) )
    return any( where.suffix in suffixes and where.is_relative_to( base.resolve() ) for bases, suffixes in kinds for base in bases )


def token_refusals( outcomes, exclusions, root ):
    """
    Refuse the `excluded` and `unindexed` lines that have no backing.

    Requires:
        - outcomes comes from parse_outcomes
        - exclusions is what reuse_exit_gate.exclusions_by_symbol returns for the call log
        - root is a repository root
    Ensures:
        - the key of a line is the first word of its detail text
        - an `excluded` receipt passes only when the log holds an `EXCLUDED_` refusal for exactly that key
        - an `unindexed` receipt passes only with `unindexed` in the search slot and a key the symbol index does not hold
        - an `unindexed` search beside any other receipt is refused
        - returns [ { line, reason } ] in document order; every other line is left alone
        - the reason for a missing refusal says to re-run the lookup and check the log folder, because a swallowed log write looks the same
    """
    out = []
    for o in outcomes:
        key = o[ "detail" ].split()[ 0 ]
        if o[ "receipt" ] == EXCLUDED_TOKEN:
            if key not in exclusions: out.append( { "line": o[ "line" ], "reason": f"{key} has no {EXCLUDED_PREFIX} refusal in the log; re-run the lookup and check the log folder, since a failed log write looks the same" } )
        elif o[ "receipt" ] == UNINDEXED_TOKEN:
            if o[ "search" ] != UNINDEXED_TOKEN: out.append( { "line": o[ "line" ], "reason": f"{UNINDEXED_TOKEN} goes in both id slots" } )
            elif is_indexed( key, root ): out.append( { "line": o[ "line" ], "reason": f"{key} is a file the symbol index holds, so look it up instead" } )
        elif o[ "search" ] == UNINDEXED_TOKEN: out.append( { "line": o[ "line" ], "reason": f"{UNINDEXED_TOKEN} in the search slot needs {UNINDEXED_TOKEN} in the receipt slot" } )
    return out


def log_refusals( outcomes, receipts, searches ):
    """
    Refuse the outcome lines whose receipt or search is not in the call log.

    Requires:
        - outcomes comes from parse_outcomes
        - receipts is what reuse_exit_gate.receipts_by_id returns; searches is what searches_by_receipt returns
    Ensures:
        - a line passes when its receipt is a `check_exists` or `fetch_similar` call that logged no error and its search is a `record_search` on that same receipt
        - the check is that the receipt is in the log, not that it is about this definition
        - a line with the `excluded` or `unindexed` token is left to token_refusals; so is a search slot holding `unindexed`
        - returns [ { line, reason } ] in document order
        - the reason says "not in the log", never that anything was made up, and says to re-run the lookup and check the log folder
        - the reason says a failed log write makes a real receipt look absent, because the log middleware swallows its own errors
    """
    advice = "re-run the lookup and check the log folder; a failed log write makes a real receipt look absent"
    out    = []
    for o in outcomes:
        if o[ "receipt" ] in ( EXCLUDED_TOKEN, UNINDEXED_TOKEN ): continue
        if o[ "receipt" ] not in receipts: out.append( { "line": o[ "line" ], "reason": f"receipt {o[ 'receipt' ]} is not in the log; {advice}" } )
        elif o[ "search" ] != UNINDEXED_TOKEN and o[ "search" ] not in searches.get( o[ "receipt" ], {} ):
            out.append( { "line": o[ "line" ], "reason": f"search {o[ 'search' ]} is not in the log for receipt {o[ 'receipt' ]}; {advice}" } )
    return out


def pairing_refusals( outcomes, rulings ):
    """
    Refuse the outcome lines whose kind does not pair with the ruling on the same receipt.

    Requires:
        - outcomes comes from parse_outcomes
        - rulings is what reuse_exit_gate.parse_rulings returns
    Ensures:
        - the pairs are `DUPLICATE` with `REUSED`, `EXTEND` with `EXTENDED` and `DISTINCT` with `WROTE_NEW`, joined by receipt id
        - an outcome line passes when some ruling on its receipt pairs with it
        - an outcome line whose receipt no ruling cites is refused as having no ruling line
        - a line with the `excluded` or `unindexed` token is left alone, because many definitions share the token and a receipt id cannot pair them
        - returns [ { line, reason } ] in document order, the reason naming the symbols and kinds that disagree
    """
    by_receipt = {}
    for symbol, rows in rulings.items():
        for row in rows: by_receipt.setdefault( row[ "receipt" ], [] ).append( ( symbol, row[ "ruling" ].split()[ 0 ] ) )
    out = []
    for o in outcomes:
        if o[ "receipt" ] in ( EXCLUDED_TOKEN, UNINDEXED_TOKEN ): continue
        cited = by_receipt.get( o[ "receipt" ] )
        if not cited: out.append( { "line": o[ "line" ], "reason": f"receipt {o[ 'receipt' ]} has an outcome line and no ruling line" } )
        elif not any( KIND_PAIRS.get( kind ) == o[ "outcome" ] for _, kind in cited ):
            seen = ", ".join( f"{symbol} is {kind}" for symbol, kind in cited )
            out.append( { "line": o[ "line" ], "reason": f"the outcome is {o[ 'outcome' ]} but the ruling on receipt {o[ 'receipt' ]} disagrees ({seen}); DUPLICATE goes with REUSED, EXTEND with EXTENDED, DISTINCT with WROTE_NEW" } )
    return out


def missing_outcome_refusals( added, outcomes, rulings ):
    """
    Name the new definitions that have no outcome line.

    Requires:
        - added is the `added` list of a symbol index diff; the caller handles a diff that reports algorithm_changed, which has none
        - outcomes comes from parse_outcomes; rulings is what reuse_exit_gate.parse_rulings returns
    Ensures:
        - a definition has an outcome line when a ruling on it cites a receipt that an outcome line cites
        - or when an `excluded` outcome line names it as the first word of its text
        - the receipt ids counted are real ones; a ruling that cites a token is not met by some other definition's token line
        - returns [ { symbol, reason } ] in the order of added, one per definition with neither
        - a definition with no ruling line is refused too, since nothing ties it to an outcome line
    """
    tokens       = ( EXCLUDED_TOKEN, UNINDEXED_TOKEN )
    with_outcome = { o[ "receipt" ] for o in outcomes if o[ "receipt" ] not in tokens } | { o[ "detail" ].split()[ 0 ] for o in outcomes if o[ "receipt" ] == EXCLUDED_TOKEN }
    return [ { "symbol": sym, "reason": f"{sym} is new in the diff and has no outcome line" }
             for sym in added if sym not in with_outcome and not any( row[ "receipt" ] in with_outcome for row in rulings.get( sym, [] ) ) ]


def missing_searched_refusals( rulings, searched, shortlists, search_candidates, root=None ):
    """
    Name the ruled definitions whose `SEARCHED` lines do not match the lookups they cite.

    Requires:
        - rulings is what reuse_exit_gate.parse_rulings returns; searched is what parse_searched returns, over the same added documents
        - shortlists is { receipt id: [ candidate ids ] or None }, what reuse_exit_gate.receipt_shortlist returns for the receipts the rulings cite
        - search_candidates is { search id: [ candidate ids ] }, the candidates each logged `record_search` call recorded
        - root is the repository root, or None to exempt no definition
    Ensures:
        - a definition with no search under its symbol id is named once, as before; a `none` line counts as a search
        - except that none is owed when every ruling on it cites `unindexed` and its `<file>#<name>` id cannot be searched
        - that is a file the symbol index does not hold, or a name nested in a function (`<locals>`)
        - otherwise its shortlist is the union of the readable shortlists of the receipts its rulings cite, in order
        - each shortlisted candidate with no `SEARCHED` line under the symbol is named, so lines written only from a word-match search are refused
        - the ruled definition itself is never owed a line, since a receipt taken after the code landed can shortlist it
        - each `SEARCHED` candidate that is in neither that shortlist nor the recorded candidates of the search its line cites is named
        - a definition whose rulings cite no readable receipt (a token, or a file the log names and the folder lacks) is judged on presence alone
        - returns [ { symbol, reason } ] in the order of rulings, then shortlist order, then document order
        - the lines judged are the ones the caller read, so a ruling from before the gate's `since` commit is never here
    """
    out = []
    for sym, rows in rulings.items():
        lines = searched.get( sym )
        if not lines:
            path, mark, name = sym.partition( "#" )
            if root is not None and mark and all( row[ "receipt" ] == UNINDEXED_TOKEN for row in rows ) and ( LOCALS_MARK in name or not is_indexed( path, root ) ): continue
            out.append( { "symbol": sym, "reason": f"{sym} has a RULING line and no SEARCHED line; the reviewer skill needs one per shortlisted candidate, or a `none` line for an empty search" } )
            continue
        cited = [ row[ "receipt" ] for row in rows if shortlists.get( row[ "receipt" ] ) is not None ]
        if not cited: continue
        shortlist = list( dict.fromkeys( c for rid in cited for c in shortlists[ rid ] if c != sym ) )
        named     = { c for cands in lines.values() for c in cands if c != NO_CANDIDATE }
        receipts  = ", ".join( dict.fromkeys( cited ) )
        out += [ { "symbol": sym, "reason": f"{sym}: {c} is on the shortlist of receipt {receipts} and has no SEARCHED line" } for c in shortlist if c not in named ]
        for sid, cands in lines.items():
            out += [ { "symbol": sym, "reason": f"{sym}: SEARCHED names {c}, which is neither on the shortlist of receipt {receipts} nor a recorded candidate of {sid}" }
                     for c in cands if c != NO_CANDIDATE and c not in shortlist and c not in search_candidates.get( sid, [] ) ]
    return out
