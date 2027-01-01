/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line (same as docPodcast.ts:1).
/**
 * The explainer viewer's tabs: the opening's, then one per scene, over its words.
 *
 * Every scene's words and note box stay in the page and the ones not chosen are hidden, so Submit still reads every box. The tab
 * of the scene now playing is marked. A tab can be dragged to another place. The choice follows the video to a new scene, except while a box or a switch has the focus.
 * The arrow keys, Home and End move between tabs.
 */

/** One tab's content: a scene's name, panel and note box. The opening is the panel named "". */
export interface ScenePanel {
  name  : string;
  panel : HTMLElement;
  note  : HTMLElement;
}

/** What a tab says about its scene besides its number. */
export interface TabMarks {
  unsent  : boolean;
  refused : boolean;
  dropped?: boolean;
}

/** The handle {@link createSceneTabs} returns. */
export interface SceneTabs {
  render : ( panels: ScenePanel[] ) => void;
  select : ( name: string ) => void;
  follow : ( name: string | null ) => void;
  mark   : ( name: string, marks: TabMarks ) => void;
}

/**
 * Build the tab strip's handler on one element.
 *
 * Requires:
 *   - strip is the element the tabs go in, and it is in doc
 *   - move puts one scene where another is; it may refuse by doing nothing
 *
 * Ensures:
 *   - render draws one tab per panel and keeps the chosen one when it is still there, else chooses the first scene
 *   - the panel named "" is the opening: its tab says so, takes no number and cannot be dragged or dropped on
 *   - render gives the focus back to the tab of the scene whose tab had it, when that scene is still there
 *   - select shows that scene's panel and note box and hides the others; an unknown name changes nothing
 *   - follow marks the playing scene's tab, and chooses it when the playing scene is a new one and no text box or switch of a
 *     scene has the focus
 *   - a tab dropped on another asks move to put its scene there
 *   - mark sets a tab's marks and says them in its accessible name
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line (same as bindExplainerPreview).
export function createSceneTabs( doc: Document, strip: HTMLElement, move: ( name: string, onto: string ) => void ): SceneTabs {
  let panels: ScenePanel[]      = [];
  let tabs: HTMLButtonElement[] = [];
  let chosen: string | null     = null;
  let playing: string | null    = null;
  let dragged: string | null    = null;

  const indexOf = ( name: string | null ): number => panels.findIndex( ( one ) => one.name === name );

  function show(): void {
    panels.forEach( ( one, index ) => {
      const on = one.name === chosen;
      one.panel.hidden = !on;
      one.note.hidden  = !on;
      tabs[ index ]!.setAttribute( "aria-selected", String( on ) );
      tabs[ index ]!.tabIndex = on ? 0 : -1;
    } );
  }

  function select( name: string ): void {
    if ( indexOf( name ) < 0 ) return;
    chosen = name;
    show();
  }

  function markPlaying(): void {
    panels.forEach( ( one, index ) => { tabs[ index ]!.classList.toggle( "is-playing", one.name === playing ); } );
  }

  function step( event: KeyboardEvent ): void {
    const at    = indexOf( chosen );
    const last  = panels.length - 1;
    const moves: Record<string, number> = { ArrowLeft: at === 0 ? last : at - 1, ArrowRight: at === last ? 0 : at + 1, Home: 0, End: last };
    const to    = moves[ event.key ];
    if ( to === undefined ) return;
    event.preventDefault();
    select( panels[ to ]!.name );
    tabs[ to ]!.focus();
  }

  function render( next: ScenePanel[] ): void {
    const had = strip.contains( doc.activeElement ) ? ( doc.activeElement as HTMLElement ).dataset.scene as string : null;
    panels = next;
    const lead = panels[ 0 ]?.name === "" ? 1 : 0;   // scenes are numbered from 1 after the opening
    tabs   = panels.map( ( one, index ) => {
      const number       = index + 1 - lead;
      const key          = one.name === "" ? "opening" : String( number );
      const tab          = doc.createElement( "button" );
      tab.type           = "button";
      tab.className      = "explainer-tab";
      tab.dataset.testid = one.name === "" ? "explainer-tab-opening" : "explainer-tab";
      tab.dataset.scene  = one.name;
      tab.id             = `explainer-tab-${key}`;
      tab.textContent    = one.name === "" ? "Opening" : key;
      tab.title          = one.name || "The opening";
      tab.setAttribute( "role", "tab" );
      tab.setAttribute( "aria-controls", `explainer-panel-${key}` );
      tab.addEventListener( "click", () => { select( one.name ); } );
      tab.addEventListener( "keydown", step );
      one.panel.id = `explainer-panel-${key}`;
      one.panel.setAttribute( "role", "tabpanel" );
      one.panel.setAttribute( "aria-labelledby", tab.id );
      if ( one.name === "" ) return tab;
      tab.draggable      = true;
      tab.addEventListener( "dragstart", ( event ) => {
        dragged = one.name;
        event.dataTransfer?.setData( "text/plain", one.name );   // Firefox starts no drag without data
      } );
      tab.addEventListener( "dragover", ( event ) => { if ( dragged !== null ) event.preventDefault(); } );
      tab.addEventListener( "drop", ( event ) => {
        event.preventDefault();
        if ( dragged !== null && dragged !== one.name ) move( dragged, one.name );
        dragged = null;
      } );
      tab.addEventListener( "dragend", () => { dragged = null; } );
      return tab;
    } );
    strip.replaceChildren( ...tabs );
    if ( indexOf( chosen ) < 0 ) chosen = panels[ lead ]?.name ?? panels[ 0 ]?.name ?? null;
    panels.forEach( ( one ) => { mark( one.name, { unsent: false, refused: false } ); } );
    markPlaying();
    show();
    tabs[ indexOf( had ) ]?.focus();
  }

  function follow( name: string | null ): void {
    const moved = name !== null && name !== playing;
    playing = name;
    markPlaying();
    const typing = /^(TEXTAREA|SELECT|INPUT)$/.test( doc.activeElement?.tagName as string ) && panels.some( ( one ) => one.panel.contains( doc.activeElement ) || one.note.contains( doc.activeElement ) );
    if ( moved && !typing ) select( name );
  }

  function mark( name: string, marks: TabMarks ): void {
    const at = indexOf( name );
    if ( at < 0 ) return;
    const tab = tabs[ at ]!;
    tab.dataset.unsent  = String( marks.unsent );
    tab.dataset.refused = String( marks.refused );
    tab.dataset.dropped = String( marks.dropped === true );
    const words = [ name === "" ? "Opening" : `Scene ${at + 1 - ( panels[ 0 ]!.name === "" ? 1 : 0 )}: ${name}` ];
    if ( marks.dropped ) words.push( "dropped" );
    if ( marks.unsent ) words.push( "unsent changes" );
    if ( marks.refused ) words.push( "a check refused something" );
    tab.setAttribute( "aria-label", words.join( ", " ) );
  }

  return { render, select, follow, mark };
}
