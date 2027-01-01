/**
 * Composition root for the process explainer's preview viewer.
 *
 * Binds the logic in `./explainerPreview` to the real window, document, auth manager and API client. This file is the
 * esbuild entry (see `src/scripts/build-explainer-preview.sh`) and carries no logic of its own; everything is tested
 * through `explainerPreview.ts`.
 */
import { eventBus } from "../shared/EventBus";
import { storage } from "../shared/StorageService";
import { createAuthManager } from "../auth/AuthManager";
import { createApiClient } from "../api/ApiClient";
import { bindExplainerPreview, loadTimeFormatter, videoLoader } from "./explainerPreview";

const authManager = createAuthManager( { refreshUrl : "/auth/refresh", defaultTimeoutMs : 10_000, storage, bus : eventBus } );

const api = createApiClient( { baseUrl : window.location.origin, defaultTimeoutMs : 10_000, authManager } );

// The page is bound once the server zone is known, so no time is ever drawn in another zone first.
void loadTimeFormatter( api ).then( ( formatTime ) => bindExplainerPreview( {
  win         : window,
  doc         : document,
  api,
  loadVideo   : videoLoader( () => authManager.getToken(), window.fetch.bind( window ), URL ),
  revokeVideo : ( address ) => URL.revokeObjectURL( address ),
  formatTime,
  store       : storage,
} ) );
