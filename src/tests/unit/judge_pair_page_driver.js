// Runs the script of the forecast-pair page on a fake DOM; prints one JSON line.

/* Usage: node judge_pair_page_driver.js <page.html> <steps.json> [<saved-state.json>]
   Each step is [ name, argument... ]: go <index>, choose <value>, note <text>, click <element id>,
   button <n> (the n-th choice button), again <element id or n> (a second click at once; click and button
   wait a second first, on the page's own clock),
   key <key> [<tag name of the focused element>] [<modifier>], restore <text>, restorefile <text or null>, or view.
   A view appends what the page shows. The line holds views, export (the export lines), saved (the stored
   state) and key (the storage key). The saved state "THROWS" makes the browser's storage throw. */
const fs    = require( "fs" );
const vm    = require( "vm" );
const html  = fs.readFileSync( process.argv[ 2 ], "utf8" );
const steps = JSON.parse( fs.readFileSync( process.argv[ 3 ], "utf8" ) );
const data  = html.match( /<script type="application\/json" id="data">([\s\S]*?)<\/script>/ )[ 1 ];
const code  = [ ...html.matchAll( /<script>([\s\S]*?)<\/script>/g ) ].map( m => m[ 1 ] ).join( "\n" );
const els   = {};
function make( id ) {
  const el = { id, style: {}, className: "", value: "", files: [], children: [], disabled: false, open: false, innerHTML: "", text: id === "data" ? data : "",
               appendChild( c ) { this.children.push( c ); }, click() {}, focus() {}, select() {}, setSelectionRange() {} };
  Object.defineProperty( el, "textContent", { get() { return this.text; }, set( v ) { this.text = String( v ); this.children = []; } } );
  return el;
}
const el = id => els[ id ] || ( els[ id ] = make( id ) );
let downloads = 0, downloadName = "", onKey = null, clock = 1000000;
Date.now = () => clock;
const storage = {};
let storageKey = null;
const raw    = process.argv[ 4 ] ? fs.readFileSync( process.argv[ 4 ], "utf8" ) : null;
const broken = raw === "\"THROWS\"";
global.document = { getElementById: el, createElement: tag => { const e = make( "new" ); if ( tag === "a" ) e.click = () => { downloads++; downloadName = e.download; }; return e; },
                    body: { appendChild() {}, removeChild() {} }, addEventListener: ( name, f ) => { onKey = f; } };
global.window   = { scrollTo() {}, localStorage: {
  getItem( k ) { if ( broken ) throw new Error( "private" ); return k in storage ? storage[ k ] : raw; },
  setItem( k, v ) { if ( broken ) throw new Error( "private" ); storageKey = k; storage[ k ] = v; } } };
global.FileReader = function () { this.readAsText = f => { if ( f.text === null ) return this.onerror(); this.result = f.text; this.onload(); }; };
vm.runInThisContext( code + "\n;globalThis.page = { go: go, choose: choose, lines: exportLines, restore: restoreText };",
                     process.env.PAGE_SCRIPT_NAME ? { filename: process.env.PAGE_SCRIPT_NAME } : {} );
const page  = globalThis.page;
const views = [];
function view() {
  const text  = id => el( id ).textContent;
  const shown = id => el( id ).style.display !== "none";
  const out   = { screens: [ "startscreen", "itemscreen", "part2screen", "donescreen" ].filter( shown ), downloads, downloadName };
  for ( const id of [ "start", "length", "part", "done", "saved", "question", "said", "saidpred", "comment", "actual", "forecast", "answer", "options", "readers", "ruling", "locknote",
                      "donetitle", "missing", "exportstatus", "restorestatus" ] ) out[ id ] = text( id );
  for ( const id of [ "allyes", "means", "tools", "questionbox", "optionsbox", "readersbox", "rulingbox", "lockedbox", "goblind", "ask", "missingbox" ] ) out[ id + "_shown" ] = shown( id );
  out.card      = el( "card" ).innerHTML;
  out.abstract  = el( "abstract" ).innerHTML;
  out.choices   = el( "choices" ).children.map( b => ( { text: b.textContent, chosen: b.className === "chosen", disabled: b.disabled } ) );
  out.note      = el( "note" ).value;
  out.note_disabled = el( "note" ).disabled;
  out.note_open     = el( "notebox" ).open;
  out.prev_disabled = el( "prev" ).disabled;
  out.fill          = el( "fill" ).style.width;
  out.exporttext    = el( "exporttext" ).value;
  views.push( out );
}
for ( const [ name, a, b, c ] of steps ) {
  if ( name === "go" ) page.go( a );
  else if ( name === "choose" ) page.choose( a );
  else if ( name === "button" ) { clock += 1000; el( "choices" ).children[ a ].onclick(); }
  else if ( name === "again" ) ( typeof a === "number" ? el( "choices" ).children[ a ] : el( a ) ).onclick();
  else if ( name === "note" ) { el( "note" ).value = a; el( "note" ).oninput(); }
  else if ( name === "click" ) { clock += 1000; el( a ).onclick(); }
  else if ( name === "key" ) { const event = { key: a, target: b ? { tagName: b } : null, repeat: c === "repeat" }; if ( c && c !== "repeat" ) event[ c ] = true; onKey( event ); }
  else if ( name === "restore" ) page.restore( a );
  else if ( name === "paste" ) { el( "restoretext" ).value = a; el( "restore" ).onclick(); }
  else if ( name === "restorefile" ) { el( "restorefile" ).files = a === undefined ? [] : [ { text: a } ]; el( "restorefile" ).onchange(); }
  else if ( name === "view" ) view();
  else throw new Error( "unknown step " + name );
}
console.log( JSON.stringify( { views, export: page.lines(), saved: storageKey ? JSON.parse( storage[ storageKey ] ) : null, key: storageKey } ) );
