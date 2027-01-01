/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line (same as docPodcast.ts:1).
/**
 * Keeps what was typed in the explainer viewer and not sent, through a refusal or a reload.
 *
 * It is kept in this browser, per run. Each field is remembered with the words it held when it was typed over. It goes
 * back by itself only over those same words. Over other words it is offered beside the field instead.
 */

import type { StorageService } from "../shared/StorageService";

/** The version of the stored shape. */
export const TYPED_VERSION = 1;

/** The key a run's unsent words are kept under. */
export const typedKey = ( runId: string ): string => `explainer_typed:${runId}`;

/** The two kinds of field the viewer keeps. */
export type FieldKind = "box" | "note";

/** One field's unsent words: what it held when typed over, and what was typed. */
export interface Typed {
  saved : string;
  typed : string;
}

/** The handle {@link createTypedWords} returns. */
export interface TypedWords {
  open    : ( runId: string, answers: string | null ) => void;
  remember: ( kind: FieldKind, field: HTMLTextAreaElement ) => void;
  restore : ( kind: FieldKind, field: HTMLTextAreaElement ) => string | null;
  forget  : ( kind: FieldKind ) => void;
}

/** A field's name among a run's fields: a box by scene and number, a note by scene. */
const nameOf = ( kind: FieldKind, field: HTMLTextAreaElement ): string => `${kind}/${field.dataset.scene}/${field.dataset.number ?? ""}`;

/**
 * Keep one page's unsent words in the given store.
 *
 * Requires:
 *   - each field has dataset.scene and dataset.saved, and a box has dataset.number
 *
 * Ensures:
 *   - open reads the run's words once; a run with none that answers another takes that run's, and the old ones are removed
 *   - remember keeps a field that differs from its saved words and drops one that does not
 *   - restore puts the words back when the field still holds what they were typed over, drops them when the field
 *     already holds them, and otherwise changes nothing and returns them
 *   - forget drops every field of one kind
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line (same as bindExplainerPreview).
export function createTypedWords( store: Pick<StorageService, "getJSON" | "setJSON" | "remove"> ): TypedWords {
  let run: string | null           = null;
  let held: Record<string, Typed>  = {};

  function write(): void {
    if ( Object.keys( held ).length === 0 ) store.remove( typedKey( run as string ) );
    else store.setJSON( typedKey( run as string ), held, TYPED_VERSION );
  }

  function open( runId: string, answers: string | null ): void {
    if ( run === runId ) return;
    run = runId;
    const own = store.getJSON<Record<string, Typed>>( typedKey( runId ), TYPED_VERSION );
    const old = own === null && answers !== null ? store.getJSON<Record<string, Typed>>( typedKey( answers ), TYPED_VERSION ) : null;
    held = own ?? old ?? {};
    if ( old !== null ) {
      write();
      store.remove( typedKey( answers as string ) );
    }
  }

  function remember( kind: FieldKind, field: HTMLTextAreaElement ): void {
    const name = nameOf( kind, field );
    if ( field.value === field.dataset.saved ) delete held[ name ];
    else held[ name ] = { saved: field.dataset.saved as string, typed: field.value };
    write();
  }

  function restore( kind: FieldKind, field: HTMLTextAreaElement ): string | null {
    const name = nameOf( kind, field );
    const kept = held[ name ];
    if ( kept === undefined ) return null;
    if ( field.value === kept.typed ) {
      delete held[ name ];
      write();
      return null;
    }
    if ( field.value !== kept.saved ) return kept.typed;
    field.value = kept.typed;
    return null;
  }

  function forget( kind: FieldKind ): void {
    for ( const name of Object.keys( held ) ) if ( name.startsWith( `${kind}/` ) ) delete held[ name ];
    write();
  }

  return { open, remember, restore, forget };
}
