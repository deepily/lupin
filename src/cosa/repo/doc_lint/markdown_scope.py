"""
The page classes an onboarded repo gives its markdown pages, applied to Lupin's findings.

A repo names its scope file in `external repo <name> markdown scope file`.
Each line of that file is a class and one path, a `.md` file or a folder ending in a slash.
The longest matching entry wins, and an unlisted page is a reference page.
Both callers lint only touched lines, so a class changes which rules hold on those lines, not which lines are read.
The mobile app's own gate, tool/markdown_gate.py, defines the classes; this module reads the same file the same way.

Usage:
    entries, notice = markdown_scope.read_scope( root, "HEAD", "tool/data/markdown_scope.txt" )
    cli.run_linter( ..., keep=markdown_scope.scope_filter( entries, out ) )
"""
from .changed_ranges import PAGE_LEVEL_RULES
from .cli import shown
from .page_pairs import read_at

CLASSES       = ( "reference", "record", "record-lines", "warn", "exempt" )
DEFAULT       = "reference"
# A record exists to hold dates and ticket ids, and it is not a reference page with a word limit.
RECORD_ALLOWS = frozenset( { "iso-date", "bare-ref", "dated-banner", "reference-length" } )
RECORDS       = frozenset( { "record", "record-lines" } )
WHOLE_FILE    = frozenset( { "reference", "record" } )
WARN_MARK     = " (warn class, not refused)"


class ScopeError( ValueError ):
    """Raised when the scope file is not a list of classes; the message names the file and line."""


def parse_scope( text, where ):
    """
    Read the scope file's text into entries.

    Requires:
        - text is the file's content; where names the file in messages

    Ensures:
        - returns a list of ( path, class ) pairs in file order
        - blank lines and lines that start with # are skipped

    Raises:
        - ScopeError naming the line when it is not one known class and one path, when the path is neither a
          `.md` file nor a folder ending in a slash, or when the path is listed twice
    """
    entries, seen = [], set()
    for number, line in enumerate( text.split( "\n" ), 1 ):
        line = line.strip()
        if not line or line.startswith( "#" ): continue
        parts = line.split()
        if len( parts ) != 2 or parts[ 0 ] not in CLASSES:
            raise ScopeError( f"{where}:{number}: expected a class ({', '.join( CLASSES )}) and one path, got: {line}" )
        if not parts[ 1 ].endswith( ( "/", ".md" ) ): raise ScopeError( f"{where}:{number}: {parts[ 1 ]} must be a .md file or a folder that ends in a slash" )
        if parts[ 1 ] in seen: raise ScopeError( f"{where}:{number}: {parts[ 1 ]} is listed twice" )
        seen.add( parts[ 1 ] )
        entries.append( ( parts[ 1 ], parts[ 0 ] ) )
    return entries


def class_of( path, entries ):
    """
    Say which class a page belongs to.

    Requires:
        - path is a repo-relative posix path; entries come from parse_scope

    Ensures:
        - a folder entry matches every path under it, and a file entry matches that one file
        - the longest matching entry wins, and a page no entry matches is a reference page

    Raises:
        - nothing
    """
    best = None
    for pattern, cls in entries:
        hit = path.startswith( pattern ) if pattern.endswith( "/" ) else path == pattern
        if hit and ( best is None or len( pattern ) > len( best[ 0 ] ) ): best = ( pattern, cls )
    return best[ 1 ] if best is not None else DEFAULT


def read_scope( root, rev, rel ):
    """
    Read the scope file as one revision has it, so a change cannot loosen its own classes.

    Requires:
        - root is a git working tree; rev is a revision of it; rel is the file's path from the repo root

    Ensures:
        - returns ( entries, notice ); notice is a line to print, or None
        - when rev has no such file, returns no entries, so every page is a reference page, and notice says so

    Raises:
        - ScopeError when the file at rev is malformed
    """
    text = read_at( str( root ), rev, rel )
    if text is None: return [], f"NOTICE  {rel} is not in {rev[ :12 ]}; every markdown page is a reference page"
    return parse_scope( text, rel ), None


def scope_filter( entries, out ):
    """
    Build the keep callable for cli.run_linter that applies each page class.

    Requires:
        - entries come from parse_scope; out is a text stream

    Ensures:
        - the callable takes a list of Finding and returns the ones refused
        - exempt drops every finding; a record class drops the rules in RECORD_ALLOWS
        - a class outside WHOLE_FILE drops the page-level rules, so one changed line is not judged by the whole page
        - a warn finding that survives is printed with WARN_MARK and not returned

    Raises:
        - nothing
    """
    def keep( findings ):
        kept = []
        for f in findings:
            cls = class_of( f.path, entries )
            if cls == "exempt" or ( cls in RECORDS and f.rule in RECORD_ALLOWS ) or ( cls not in WHOLE_FILE and f.rule in PAGE_LEVEL_RULES ): continue
            if cls == "warn": out.write( f"{shown( f.path )}:{f.line}: {f.rule}: {f.message}{WARN_MARK}\n" )
            else:             kept.append( f )
        return kept
    return keep
