> Part 2 of 2 of the [Lupin Frontend Architecture](../lupin-mpa-frontend-architecture.md): the proxy UI pages and how to add a new page.

## Proxy UI Pages

The `/api/proxy` routes were retired in v0.2.5, together with the trust dashboard and ratification pages.
The pages `/app/admin/proxy-ratify` and `/app/admin/proxy-dashboard` no longer exist.

---

## Adding a New Page

### Checklist

1. **Create the HTML file** in the appropriate subdirectory under `static/html/`:
   ```
   static/html/auth/admin/my-page.html    # Admin page
   static/html/auth/my-page.html          # Auth-required page
   static/html/my-page.html               # Public page
   ```

2. **Set up the CSS cascade** in `<head>`:
   ```html
   <link rel="stylesheet" href="/static/css/lupin-base.css">
   <!-- Layer 2: domain CSS (pick one) -->
   <link rel="stylesheet" href="/static/html/auth/admin/css/admin.css">
   <!-- Layer 3: page-specific CSS (create if needed) -->
   <link rel="stylesheet" href="/static/html/auth/admin/css/my-page.css">
   <!-- Layer 4: navigation (always last) -->
   <link rel="stylesheet" href="/static/css/lupin-nav.css">
   ```

3. **Load scripts** at the bottom of `<body>`:
   ```html
   <script src="/static/js/lupin-nav.js" defer></script>
   <script src="/static/html/auth/js/auth.js"></script>
   <script src="/static/html/auth/admin/js/my-page.js"></script>
   ```

4. **Add the route** to `_ROUTE_TABLE` in `src/cosa/rest/routers/pages.py`:
   ```python
   _ROUTE_TABLE = {
       # ... existing routes ...
       "/app/admin/my-page" : "html/auth/admin/my-page.html",
   }
   ```
   Then add the corresponding route handler:
   ```python
   @router.get( "/app/admin/my-page", include_in_schema=False )
   async def page_admin_my_page():
       return _serve_file( _ROUTE_TABLE[ "/app/admin/my-page" ] )
   ```

5. **Add to navigation** (optional) — add an entry to `NAV_ITEMS` in `lupin-nav.js`:
   ```javascript
   { label: "My Page", url: "/app/admin/my-page", icon: "wrench", auth: true, admin: true }
   ```

6. **Create the page JS** following the standard structure:
   ```javascript
   // Auth gate
   requireAuth();

   // Initialize on DOM ready
   document.addEventListener( "DOMContentLoaded", async function() {
       const user = await getCurrentUser();
       await loadData();
   });
   ```

7. **Add standard HTML elements** — loading state, error/success messages, breadcrumb:
   ```html
   <div class="breadcrumb">
       <a href="/app">Home</a> <span class="separator">></span>
       <a href="/app/admin">Admin</a> <span class="separator">></span>
       <span class="current">My Page</span>
   </div>
   <div class="error-message" id="error-message"></div>
   <div class="success-message" id="success-message"></div>
   <div class="loading" id="loading">
       <div class="spinner"></div>
       <p class="mt-2">Loading...</p>
   </div>
   <div id="main-content" style="display: none;">
       <!-- Page content -->
   </div>
   ```

8. **Update integration tests** — add the new URL to `test_navigation_links.py`:
   ```python
   # In the @pytest.mark.parametrize list:
   "/app/admin/my-page",
   ```

---

## Related Documentation

- **WebSocket Architecture**: `src/docs/websocket-architecture.md`
- **WebSocket Events**: `src/docs/websocket-events.md`
- **Notification API**: `src/docs/notification-api.md`
- **UI Design Spec (Proxy)**: `src/rnd/v0.1.4/2026.02.14-swe-team-phase-4-decision-proxy-architecture/04-ui-design-ratification-dashboard.md`
- **Testing Validation**: `src/rnd/v0.1.4/2026.02.14-swe-team-phase-4-decision-proxy-architecture/06-testing-validation.md`
