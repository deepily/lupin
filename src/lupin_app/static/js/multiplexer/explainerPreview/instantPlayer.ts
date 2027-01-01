/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line (same as docPodcast.ts:1).
/**
 * Plays one scene's drawings and captions in the video's place, without sound.
 *
 * They are drawn from the person's unsent changes.
 */

/** What the frames door answers for one scene; times are seconds from the scene's start. */
export interface Drawing {
  fps      : number;
  end      : number;
  font     : string;
  frames   : Array<{ at: number; svg: string }>;
  captions : Array<{ start: number; end: number; text: string; speaker: string }>;
}

/** The handle {@link createInstantPlayer} returns. */
export interface InstantPlayer {
  show  : ( drawing: Drawing ) => void;
  close : () => void;
}

/** The two timers the player needs of the window. */
export interface Timers {
  setTimeout   : ( callback: () => void, ms: number ) => unknown;
  clearTimeout : ( handle: number | undefined ) => void;
}

/**
 * Build the player beside the page's video.
 *
 * Requires:
 *   - video is in doc and has a parent; the drawings' words are escaped by the server that drew them
 *
 * Ensures:
 *   - show pauses the video, takes its place and plays the drawing from its start by the clock
 *   - the caption of the sentence being said names its speaker, and is empty between sentences
 *   - Play again starts the same drawing over; Close and close() give the video its place back
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line (same as bindExplainerPreview).
export function createInstantPlayer( doc: Document, video: HTMLVideoElement, win: Timers ): InstantPlayer {
  const make = <K extends keyof HTMLElementTagNameMap>( tag: K, testid: string, text = "" ): HTMLElementTagNameMap[ K ] => {
    const node          = doc.createElement( tag );
    node.dataset.testid = testid;
    node.className      = testid;
    node.textContent    = text;
    return node;
  };
  const box     = make( "div", "explainer-instant" );
  const stage   = make( "div", "explainer-instant-stage" );
  const caption = make( "p", "explainer-instant-caption" );
  const again   = make( "button", "explainer-instant-again", "Play again" );
  const shut    = make( "button", "explainer-instant-close", "Close" );
  for ( const button of [ again, shut ] ) {
    button.type      = "button";
    button.className = "btn btn-secondary";
  }
  box.hidden = true;
  box.append( stage, caption, make( "p", "explainer-instant-note", "Drawn from your unsent changes. It has no sound, and its timing is estimated." ), again, shut );
  video.before( box );

  let drawing: Drawing | null = null;
  let timer: number | undefined;
  let started = 0;
  let shown   = -1;

  function stop(): void {
    if ( timer !== undefined ) win.clearTimeout( timer );
    timer = undefined;
  }

  function tick( playing: Drawing ): void {
    const at    = ( Date.now() - started ) / 1000;
    const index = playing.frames.filter( ( frame ) => frame.at <= at ).length - 1;
    if ( index !== shown ) {
      shown = index;
      // The font comes once and goes just inside each drawing.
      stage.innerHTML = playing.frames[ index ]!.svg.replace( /<svg[^>]*>/, ( opening ) => `${opening}${playing.font}` );
    }
    const said          = playing.captions.find( ( one ) => one.start <= at && at < one.end );
    caption.textContent = said === undefined ? "" : `${said.speaker}: ${said.text}`;
    timer = undefined;
    if ( at < playing.end ) timer = win.setTimeout( () => { tick( playing ); }, 1000 / playing.fps ) as number;
  }

  function play(): void {
    stop();
    started = Date.now();
    shown   = -1;
    tick( drawing as Drawing );
  }

  function close(): void {
    stop();
    drawing    = null;
    box.hidden = true;
    stage.replaceChildren();
    box.parentElement!.classList.remove( "is-instant" );
  }

  again.addEventListener( "click", play );
  shut.addEventListener( "click", close );

  return {
    show( next ) {
      video.pause();
      drawing    = next;
      box.hidden = false;
      box.parentElement!.classList.add( "is-instant" );
      play();
    },
    close,
  };
}
