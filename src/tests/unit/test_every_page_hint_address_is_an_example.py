"""
No served page or script carries a real person's email address.

Everyone who opens a page sees its hints, and so does every demo video that records it.
An address in a served HTML page must be in a domain reserved for examples. So must an
address in a hint that a served script writes, and an address inside a mock login token.
"""

import re
import subprocess

import pytest

import cosa.utils.util as cu

STATIC_DIR     = "src/lupin_app/static"
LOGIN_PAGE     = f"{STATIC_DIR}/html/auth/login.html"
SCRIPT_ENDINGS = ( ".js", ".ts" )
ADDRESS        = re.compile( r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})" )
SCRIPT_HINT    = re.compile( r"""\b(?:placeholder|title|alt|aria-label)["']?\s*[=:,]\s*(["'`])(.*?)\1""" )
MOCK_TOKEN     = re.compile( r"mock_token_email_[A-Za-z0-9._%+@-]+" )
EXAMPLE_DOMAIN = re.compile( r"(?:^|\.)example\.(?:com|org|net)$", re.IGNORECASE )


def real_address_lines( path, text ):
    """
    The line numbers of a served file that carry an address outside the example domains.

    Requires:
        - path ends in .html, .js or .ts, and text is that file's content

    Ensures:
        - an HTML page is checked whole; a script is checked inside its hint strings and mock login tokens
        - returns the 1-based line numbers, never the address, so a failure does not repeat it
    """
    found = []
    for number, line in enumerate( text.splitlines(), 1 ):
        shown = [ line ] if path.endswith( ".html" ) else [ m.group( 2 ) for m in SCRIPT_HINT.finditer( line ) ] + MOCK_TOKEN.findall( line )
        if any( not EXAMPLE_DOMAIN.search( domain ) for part in shown for domain in ADDRESS.findall( part ) ):
            found.append( number )
    return found


def served_files():
    """
    The tracked pages and scripts under the static folder.

    Ensures:
        - returns repo-relative paths ending in .html, .js or .ts
    """
    listed = subprocess.run( [ "git", "ls-files", "-z", STATIC_DIR ], cwd=cu.get_project_root(), capture_output=True, text=True, check=True )
    return [ p for p in listed.stdout.split( "\0" ) if p.endswith( ( ".html", ) + SCRIPT_ENDINGS ) ]


def test_every_served_page_shows_only_example_addresses():

    paths = served_files()
    assert LOGIN_PAGE in paths
    assert any( p.endswith( SCRIPT_ENDINGS ) for p in paths )

    offenders = []
    for path in paths:
        with open( f"{cu.get_project_root()}/{path}", encoding="utf-8" ) as handle:
            offenders += [ f"{path}:{number}" for number in real_address_lines( path, handle.read() ) ]

    assert offenders == [], "use an address such as you@example.com on: " + ", ".join( offenders )


@pytest.mark.parametrize( "path, line", [
    ( "page.html", '<input placeholder="someone@mail.invalid">' ),
    ( "page.html", "<p>Write to someone@mail.invalid</p>" ),
    ( "page.html", '<input placeholder="someone@notexample.com">' ),
    ( "view.ts",   'input.placeholder = "someone@mail.invalid";' ),
    ( "view.ts",   'input.setAttribute( "placeholder", "someone@mail.invalid" );' ),
    ( "view.js",   "const attrs = { title: 'someone@mail.invalid' };" ),
    ( "view.js",   '`<input aria-label="someone@mail.invalid">`' ),
    ( "view.js",   "'Authorization': 'Bearer mock_token_email_someone@mail.invalid'" ),
    ( "view.ts",   '"Authorization": "Bearer mock_token_email_some.one+x@mail.invalid",' ),
] )
def test_a_real_address_is_reported( path, line ):

    assert real_address_lines( path, f"first\n{line}\n" ) == [ 2 ]


@pytest.mark.parametrize( "path, line", [
    ( "page.html", '<input placeholder="you@example.com">' ),
    ( "page.html", '<input placeholder="you@mail.example.org">' ),
    ( "page.html", "use @PersonaName: lines" ),
    ( "view.ts",   'const sender = "claude.code@lupin.deepily.ai";' ),
    ( "view.js",   "'Authorization': 'Bearer mock_token_email_you@example.com'" ),
    ( "view.js",   "const token = `mock_token_email_${email}`;" ),
] )
def test_an_example_or_unshown_address_is_accepted( path, line ):

    assert real_address_lines( path, line ) == []
