/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line (same as docPodcast.ts:1).
/**
 * Keeps what was typed in the explainer viewer and not sent, through a refusal or a reload.
 *
 * It is kept in this browser, per run. Each field is remembered with the words it held when it was typed over. It goes
 * back by itself only over those same words. Over other words, or with its field gone, it becomes an offer. An offer
 * stays until the person puts it back or discards it: sending and typing never drop one.
 */

import type { StorageService } from "../shared/StorageService";

/** The version of the stored shape. */
export const TYPED_VERSION = 1;

/** The key a run's unsent words are kept under. */
export const typedKey = ( runId: string ): string => `explainer_typed:${runId}`;

/** The kinds of field the viewer keeps. The opening's fields have the scene "". */
export type FieldKind = "box" | "note" | "speaker" | "order" | "pause" | "point" | "page" | "heading" | "lines" | "topic";

/** One field's unsent words: what it held when typed over, and what was typed. */
export interface Typed {
  saved : string;
  typed : string;
}

/** Words that could not go back by themselves, waiting for the person. */
export interface Offer {
  kind   : FieldKind;
  scene  : string;
  number : string;
  typed  : string;
}

/**
 * One sentence of a scene as the person has arranged it.
 *
 * `source` is the line number the view gave, or null for a sentence the person added. Only an added one keeps its words
 * and its speaker here; the others are kept as fields are.
 */
export interface Placed {
  source   : number | null;
  id       : string;
  removed  : boolean;
  text?    : string;
  speaker? : string;
}

/** A scene's arrangement, with the sentences it was made over. */
interface Shape {
  base : string[];
  rows : Placed[];
}

/** The scenes as the person ordered and dropped them, and the order they started from. */
export interface SceneOrder {
  base    : string[];
  order   : string[];
  dropped : string[];
}

/** What is stored for one run: the words in the fields now, and the offers. */
interface Held {
  live   : Record<string, Typed>;
  offers : Offer[];
  shapes?: Record<string, Shape>;
  scenes?: SceneOrder;
}

/** The handle {@link createTypedWords} returns. */
export interface TypedWords {
  open    : ( runId: string, answers: string | null ) => void;
  remember: ( kind: FieldKind, field: HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement ) => void;
  restore : ( kind: FieldKind, field: HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement ) => void;
  sweep   : ( kind: FieldKind, fields: Array<HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement> ) => void;
  offers  : () => Offer[];
  accept  : ( offer: Offer, field: HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement ) => void;
  discard : ( offer: Offer ) => void;
  forget  : ( kind: FieldKind, unsent?: string[] ) => void;
  arrange     : ( scene: string, base: string[], rows: Placed[] | null ) => void;
  arrangement : ( scene: string, base: string[] ) => Placed[] | null;
  settle      : ( scenes: string[] ) => void;
  clearOrder  : () => void;
  orderScenes : ( next: SceneOrder | null ) => void;
  sceneOrder  : ( base: string[] ) => SceneOrder | null;
}

/** A field's name among a run's fields, made of its kind, its scene and its number. */
const nameOf = ( kind: FieldKind, field: HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement ): string => `${kind}/${field.dataset.scene}/${field.dataset.number}`;

/** An offer's field, named as nameOf names it. */
const nameOfOffer = ( offer: Offer ): string => `${offer.kind}/${offer.scene}/${offer.number}`;

/**
 * Keep one page's unsent words in the given store.
 *
 * Requires:
 *   - each field has dataset.scene, dataset.saved and dataset.number, which is "" for a note, a setting or an opening field
 *
 * Ensures:
 *   - open reads the run's words once; a run with none that answers another takes that run's, and the old ones are removed
 *   - remember keeps a field that differs from its saved words and drops one that does not
 *   - restore puts the words back when the field still holds what they were typed over, drops them when the field
 *     already holds them, and otherwise changes nothing and makes them an offer
 *   - sweep makes an offer of each kept field of one kind that is not among the fields given
 *   - accept puts an offer's words in the field; words typed there meanwhile become an offer in its place
 *   - forget drops the kept fields of one kind and no offer; those of the scenes named as unsent become offers
 *   - arrange keeps a scene's order, and drops it when given null
 *   - arrangement gives the kept order over the same sentences; over others it drops it and offers each added one,
 *     with one more offer, of kind order, when a sentence had been moved or removed
 *   - settle does the same for a scene that is not among those given
 *   - clearOrder drops every kept order, of sentences and of scenes
 *   - orderScenes keeps the scenes' order and drops, and forgets them when given null
 *   - sceneOrder gives them over the same scenes; over others it forgets them and offers that they were lost
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line (same as bindExplainerPreview).
export function createTypedWords( store: Pick<StorageService, "getJSON" | "setJSON" | "remove"> ): TypedWords {
  let run: string | null = null;
  let held: Held         = { live: {}, offers: [] };

  function write(): void {
    if ( Object.keys( held.live ).length === 0 && held.offers.length === 0 && Object.keys( held.shapes ?? {} ).length === 0 && held.scenes === undefined ) store.remove( typedKey( run as string ) );
    else store.setJSON( typedKey( run as string ), held, TYPED_VERSION );
  }

  // The same words for the same field are offered once.
  function offerUp( name: string, typed: string ): void {
    const [ kind, scene, number ] = name.split( "/" ) as [ FieldKind, string, string ];
    if ( !held.offers.some( ( one ) => nameOfOffer( one ) === name && one.typed === typed ) ) held.offers.push( { kind, scene, number, typed } );
  }

  function open( runId: string, answers: string | null ): void {
    if ( run === runId ) return;
    run = runId;
    const own = store.getJSON<Held>( typedKey( runId ), TYPED_VERSION );
    const old = own === null && answers !== null ? store.getJSON<Held>( typedKey( answers ), TYPED_VERSION ) : null;
    held = own ?? old ?? { live: {}, offers: [] };
    if ( old !== null ) {
      write();
      store.remove( typedKey( answers as string ) );
    }
  }

  function remember( kind: FieldKind, field: HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement ): void {
    const name = nameOf( kind, field );
    if ( field.value === field.dataset.saved ) delete held.live[ name ];
    else held.live[ name ] = { saved: field.dataset.saved as string, typed: field.value };
    write();
  }

  function restore( kind: FieldKind, field: HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement ): void {
    const name = nameOf( kind, field );
    const kept = held.live[ name ];
    if ( kept === undefined ) return;
    if ( field.value === kept.saved ) {
      field.value = kept.typed;
      return;
    }
    if ( field.value !== kept.typed ) offerUp( name, kept.typed );
    delete held.live[ name ];
    write();
  }

  function sweep( kind: FieldKind, fields: Array<HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement> ): void {
    const there = new Set( fields.map( ( field ) => nameOf( kind, field ) ) );
    for ( const [ name, kept ] of Object.entries( held.live ) ) {
      if ( !name.startsWith( `${kind}/` ) || there.has( name ) ) continue;
      offerUp( name, kept.typed );
      delete held.live[ name ];
      write();
    }
  }

  const offers = (): Offer[] => [ ...held.offers ];

  function discard( offer: Offer ): void {
    held.offers = held.offers.filter( ( one ) => one !== offer );
    write();
  }

  function accept( offer: Offer, field: HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement ): void {
    if ( field.value !== field.dataset.saved ) offerUp( nameOf( offer.kind, field ), field.value );
    field.value = offer.typed;
    remember( offer.kind, field );
    discard( offer );
  }

  function forget( kind: FieldKind, unsent: string[] = [] ): void {
    for ( const [ name, kept ] of Object.entries( held.live ) ) {
      if ( !name.startsWith( `${kind}/` ) ) continue;
      if ( unsent.includes( name.split( "/" )[ 1 ] as string ) ) offerUp( name, kept.typed );
      delete held.live[ name ];
    }
    write();
  }

  function arrange( scene: string, base: string[], rows: Placed[] | null ): void {
    const shapes = { ...held.shapes };
    if ( rows === null ) delete shapes[ scene ];
    else shapes[ scene ] = { base, rows };
    held.shapes = shapes;
    write();
  }

  // An order that no longer fits is dropped. Each added sentence waits as an offer, and lost moves or removals are said.
  function give( scene: string ): void {
    const rows    = held.shapes![ scene ]!.rows;
    const sources = rows.flatMap( ( row ) => row.source === null ? [] : [ row.source ] );
    if ( rows.some( ( row ) => row.source !== null && row.removed ) || sources.some( ( source, index ) => source < ( sources[ index - 1 ] ?? 0 ) ) ) offerUp( `order/${scene}/`, "" );
    for ( const row of rows ) {
      if ( row.source === null && !row.removed && row.text ) offerUp( `box/${scene}/${row.id}`, row.text );
    }
    arrange( scene, [], null );
  }

  function arrangement( scene: string, base: string[] ): Placed[] | null {
    const shape = held.shapes?.[ scene ];
    if ( shape === undefined ) return null;
    if ( JSON.stringify( shape.base ) === JSON.stringify( base ) ) return shape.rows;
    give( scene );
    return null;
  }

  function settle( scenes: string[] ): void {
    for ( const scene of Object.keys( held.shapes ?? {} ) ) if ( !scenes.includes( scene ) ) give( scene );
  }

  function orderScenes( next: SceneOrder | null ): void {
    if ( next === null ) delete held.scenes;
    else held.scenes = next;
    write();
  }

  function sceneOrder( base: string[] ): SceneOrder | null {
    const kept = held.scenes;
    if ( kept === undefined ) return null;
    if ( JSON.stringify( kept.base ) === JSON.stringify( base ) ) return kept;
    offerUp( "order//", "" );
    orderScenes( null );
    return null;
  }

  function clearOrder(): void {
    delete held.scenes;
    held.shapes = {};
    write();
  }

  return { open, remember, restore, sweep, offers, accept, discard, forget, arrange, arrangement, settle, clearOrder, orderScenes, sceneOrder };
}
