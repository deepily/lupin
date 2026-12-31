// A bad email on the auth pages is refused in words.
//
// The forms are novalidate, so the page scripts are the only check before the server.
// A malformed email must be refused in words, and a 422 list from the server must read as its message.
//
// The shipped auth.js and the shipped inline script of login.html run together in a vm with a stub DOM.
//
// Run via: npx tsx --test src/tests/unit/auth_pages/the_auth_pages_show_a_readable_refusal_for_a_bad_email.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createContext, runInContext } from "node:vm";

const AUTH       = new URL( "../../../lupin_app/static/html/auth/", import.meta.url );
const AUTH_JS    = readFileSync( new URL( "js/auth.js", AUTH ), "utf8" );
const LOGIN_HTML = readFileSync( new URL( "login.html", AUTH ), "utf8" );
const PW         = "Aa1!aaaaaaaa";

interface StubElement {
    value            : string;
    textContent      : string;
    style            : Record<string, string>;
    listeners        : Record<string, ( event: { preventDefault: () => void } ) => Promise<void>>;
    addEventListener : ( name: string, listener: ( event: { preventDefault: () => void } ) => Promise<void> ) => void;
    focus            : () => void;
}

/** Return a page context holding auth.js, with a fetch answering one status and body. */
function page( status: number, body: unknown ) {
    const elements = new Map<string, StubElement>();
    const requests : string[] = [];
    const element  = ( id: string ): StubElement => {
        const found = elements.get( id ) ?? {
            value: "", textContent: "", style: {}, listeners: {},
            addEventListener( name, listener ) { this.listeners[ name ] = listener; },
            focus() {},
        };
        elements.set( id, found );
        return found;
    };
    const context = createContext( {
        document        : { getElementById: element },
        window          : { location: { origin: "http://x", search: "", pathname: "/app/auth/login", href: "" } },
        localStorage    : { getItem: () => null, setItem() {}, removeItem() {} },
        console         : { log() {}, warn() {}, error() {} },
        URLSearchParams,
        setTimeout      : () => 0,
        fetch           : async ( url: string ) => {
            requests.push( url );
            return { ok: status < 400, status, statusText: "", json: async () => body };
        },
    } );
    runInContext( AUTH_JS, context );
    return { context, element, requests };
}

/** Submit the login form with one email and return the page. */
async function submitLogin( email: string, status: number, body: unknown ) {
    const loaded  = page( status, body );
    const scripts = [ ...LOGIN_HTML.matchAll( /<script>([\s\S]*?)<\/script>/g ) ];
    assert.equal( scripts.length, 1, "login.html must hold exactly one inline script" );
    runInContext( scripts[ 0 ]![ 1 ]!, loaded.context );
    loaded.element( "email" ).value    = email;
    loaded.element( "password" ).value = PW;
    await loaded.element( "login-form" ).listeners[ "submit" ]!( { preventDefault() {} } );
    return loaded;
}

const LIST_422 = { detail: [ { loc: [ "body", "email" ], msg: "value is not a valid email address", type: "value_error" } ] };

test( "login refuses a malformed email in words and sends nothing", async () => {
    const loaded = await submitLogin( "abc", 422, LIST_422 );
    assert.equal( loaded.element( "error-message" ).textContent, "Please enter a valid email address" );
    assert.deepEqual( loaded.requests, [] );
} );

test( "login shows the server's message when the server refuses an email the page lets through", async () => {
    const loaded = await submitLogin( "a(b@example.com", 422, LIST_422 );
    assert.equal( loaded.requests.length, 1 );
    assert.equal( loaded.element( "error-message" ).textContent, "value is not a valid email address" );
} );

test( "apiCall keeps a text detail and falls back when a list holds no message", async () => {
    const call = "apiCall( '/auth/register', 'POST', {}, false ).catch( error => error.message )";
    assert.equal( await runInContext( call, page( 400, { detail: "Email already registered" } ).context ), "Email already registered" );
    assert.equal( await runInContext( call, page( 422, { detail: [] } ).context ), "API call failed" );
} );
