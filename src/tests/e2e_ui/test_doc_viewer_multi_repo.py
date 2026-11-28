"""
E2E UI tests for the multi-repo doc viewer's external-scope handling.

Validates that `/app/docs?path=<external>/<rel>` browses files in
externally-mounted repos, such as claude-plans and planning-is-prompting.
Those go beyond the legacy `docs` / `io` built-ins. The path carries the scope
as its first segment. The `?scope=` query param is retired. An external scope's
root listing needs a trailing slash, as in `?path=claude-plans/`.

Auth note: /api/docs/file is JWT-gated; an unauthenticated visit must
redirect to `/app/login?next=<original-url>`.

Venue: :8000 (scheduled monopolize-mode via /api/v2/submit).

Design doc: src/rnd/v0.1.7/2026.05.12-multi-repo-doc-viewer.md §5 (E2E)

Run:
    Manual: pytest src/tests/e2e_ui/test_doc_viewer_multi_repo.py -v
    Scheduled: POST /api/v2/submit with test_types="e2e" + pytest_args="-k doc_viewer_multi_repo"
"""

from .conftest import BASE_URL


# The test container mounts ~/.claude/plans read-only, and that folder is often empty on the host. So rendering is
# checked against an external git repo, whose workflow/ folder always holds markdown. The claude-plans mount itself is
# checked by src/tests/smoke/test_external_scopes.py, which runs on the host and can make its own file there.
_POPULATED_SCOPE = "planning-is-prompting"


class TestExternalScopeRendering:
    """Each registered external scope renders a clickable listing."""

    def test_external_scope_lists_its_folder( self, logged_in_page ):
        """Browse a folder in an external scope → a directory listing with entries."""
        logged_in_page.goto( f"{BASE_URL}/app/docs?path={_POPULATED_SCOPE}/workflow" )
        logged_in_page.wait_for_load_state( "networkidle" )

        listing = logged_in_page.locator( ".doc-dir-listing" )
        assert listing.count() == 1, "expected one .doc-dir-listing"

        entries = logged_in_page.locator( ".doc-dir-entry" )
        assert entries.count() >= 1, f"{_POPULATED_SCOPE}/workflow listing was empty"

    def test_lupin_scope_lists_src_subtree( self, logged_in_page ):
        """Browsing a folder of the lupin scope renders its listing."""
        logged_in_page.goto( f"{BASE_URL}/app/docs?path=lupin/src/rnd" )
        logged_in_page.wait_for_load_state( "networkidle" )
        assert logged_in_page.locator( ".doc-dir-listing" ).count() == 1
        assert logged_in_page.locator( ".doc-dir-entry" ).count() >= 1

    def test_external_scope_entry_href_carries_scope( self, logged_in_page ):
        """Each entry's href carries the project path-prefix so navigation stays in-scope."""
        logged_in_page.goto( f"{BASE_URL}/app/docs?path={_POPULATED_SCOPE}/workflow" )
        logged_in_page.wait_for_load_state( "networkidle" )

        first_entry = logged_in_page.locator( ".doc-dir-entry a" ).first
        href = first_entry.get_attribute( "href" )
        assert href is not None, "first entry has no href"
        # Hrefs are project-prefixed path-only (the ?scope= param is retired).
        assert f"path={_POPULATED_SCOPE}" in href, f"entry href should carry the scope path-prefix; got {href!r}"


class TestExternalScopeFileRendering:
    """Clicking a file in an external scope renders its content."""

    def test_external_markdown_file_renders( self, logged_in_page ):
        """An .md file in an external scope renders as markdown content."""
        # Navigate to the listing first to find a real file (avoids hardcoding a filename)
        logged_in_page.goto( f"{BASE_URL}/app/docs?path={_POPULATED_SCOPE}/workflow" )
        logged_in_page.wait_for_load_state( "networkidle" )

        md_entry = logged_in_page.locator( f'.doc-dir-entry a[href*="path={_POPULATED_SCOPE}"][href$=".md"]' ).first
        assert md_entry.count() == 1, f"no .md entry in the {_POPULATED_SCOPE}/workflow listing"

        href = md_entry.get_attribute( "href" )
        logged_in_page.goto( f"{BASE_URL}{href}" )
        logged_in_page.wait_for_load_state( "networkidle" )

        # File mode → no directory listing; .doc-viewer-content rendered
        assert logged_in_page.locator( ".doc-dir-listing" ).count() == 0
        assert logged_in_page.locator( ".doc-viewer-content" ).count() == 1

    def test_external_python_file_renders_as_pre( self, logged_in_page ):
        """A .py file in the lupin scope renders as plain <pre>, without highlighting."""
        logged_in_page.goto(
            f"{BASE_URL}/app/docs"
            f"?path=lupin/src/cosa/rest/routers/_scope_registry.py"
        )
        logged_in_page.wait_for_load_state( "networkidle" )

        # Plain-text renderer uses <pre class="doc-code-content">
        assert logged_in_page.locator( "pre.doc-code-content" ).count() == 1
        # Content includes module-level identifier
        pre = logged_in_page.locator( "pre.doc-code-content" )
        text = pre.inner_text()
        assert "ScopeConfig" in text, "expected ScopeConfig in rendered Python source"


class TestAuthGateRedirect:
    """Unauthenticated visits get redirected to /app/login?next=..."""

    def test_no_auth_redirects_to_login( self, page ):
        """Visiting /app/docs with no auth token in localStorage → redirected to login."""
        # Ensure no token in localStorage before the visit
        page.goto( f"{BASE_URL}/app/login" )
        page.evaluate( 'localStorage.removeItem( "lupin_access_token" )' )

        target = f"{BASE_URL}/app/docs?path=claude-plans/"
        page.goto( target )
        page.wait_for_load_state( "networkidle" )

        # The viewer JS sees 401 and redirects to /app/login?next=<encoded-original>
        current = page.url
        assert "/app/login" in current, f"expected login redirect, got {current}"
        # The `next=` query carries the original URL
        assert "next=" in current, f"login URL missing next= param: {current}"


class TestExternalScopeVisual:
    """Visual regression for the directory-listing chrome.

    The snapshot is of a committed fixture folder, so its height cannot change between runs.
    A live external folder grows, and the image sizes then differ.
    The listing renderer is the same for every scope.
    TestExternalScopeRendering checks external repos without a snapshot.
    """

    # Frozen fixture served via the lupin scope (its .docview.yml whitelists src/).
    _FIXTURE_PATH = "lupin/src/tests/e2e_ui/fixtures/docview_listing_fixture_external"

    def test_visual_external_scope_listing( self, logged_in_page, assert_snapshot ):
        """Snapshot the directory-listing chrome via a frozen fixture dir."""
        logged_in_page.goto( f"{BASE_URL}/app/docs?path={self._FIXTURE_PATH}" )
        logged_in_page.wait_for_load_state( "networkidle" )
        # fonts.ready + 2 RAFs so the NotoColorEmoji entry-kind glyphs (📁/📄 —
        # the entry-kind icons in document-viewer.html) are loaded before the pixel snapshot
        # (emoji font-race, per 3c7e0aab / task_editing.py).
        logged_in_page.evaluate( "() => document.fonts.ready" )
        logged_in_page.evaluate( "() => new Promise( resolve => requestAnimationFrame( () => requestAnimationFrame( resolve ) ) )" )
        # The 🗂 Roots panel (ticket 416d4b00) shows the LIVE count of registered repos, so
        # it would break this frozen snapshot whenever a repo is registered. Its behaviour
        # is pinned in test_doc_viewer_folder_roots_upload.py; the pixels here are the listing.
        logged_in_page.evaluate( "() => document.querySelectorAll( '.doc-roots' ).forEach( e => e.remove() )" )
        listing_container = logged_in_page.locator( ".doc-viewer-container" )
        assert_snapshot(
            listing_container,
            name = "doc_viewer_external_scope_listing_frozen.png",
        )
