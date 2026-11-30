/* c8 ignore next */ // tsx phantom-branch artifact, file header.
// The multiplexer's fleet map wiring.
//
// The overlay itself is shared/fleet-map.js, the same file the legacy client loads.

import { createFleetMap, FLEET_MAP_EVENT, type FleetMap, type FleetMapApproveLinks } from "../../shared/fleet-map.js";
import type { ApiClient } from "../api/ApiClient";
import type { EventBus } from "../shared/EventBus";
import type { ApproveSender, TaskReader } from "./approveLink";

/** What the launcher is built from. */
export interface FleetMapLauncherOptions {
  doc          : Document;
  api          : Pick<ApiClient, "get" | "post">;
  eventBus     : EventBus;
  sender       : ApproveSender;
  reader       : TaskReader;
  approveLinks : FleetMapApproveLinks;
}

/**
 * Wire the globe button and the push event to one overlay.
 *
 * Requires:
 *   - the page carries `#fleet-map-globe-btn`
 *
 * Ensures:
 *   - a click on the globe opens the overlay
 *   - the globe, which the page ships disabled, is enabled once its click is wired
 *   - each `fleet_report_update` frame is handed to it
 *   - a missing button throws, so a page that lost its globe fails at boot
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line.
export function mountFleetMap( opts: FleetMapLauncherOptions ): FleetMap {
  const globe = opts.doc.querySelector<HTMLButtonElement>( "#fleet-map-globe-btn" );
  if ( globe === null ) throw new Error( "multiplexer: #fleet-map-globe-btn not found" );
  const map = createFleetMap( {
    doc          : opts.doc,
    request      : ( method, path ) => method === "GET" ? opts.api.get( path ) : opts.api.post( path, undefined ),
    approveLinks : () => opts.approveLinks,
    sender       : opts.sender,
    reader       : opts.reader,
  } );
  globe.addEventListener( "click", () => map.open() );
  globe.disabled = false;
  opts.eventBus.on( FLEET_MAP_EVENT, ( e ) => map.handleEvent( e.payload ) );
  return map;
}
