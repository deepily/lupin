"""Label preparation for the proof: planted and monolith pairs, blind packets, answer key."""
import argparse
import collections
import concurrent.futures
import functools
import hashlib
import json
import pathlib
import random
import re
import shutil
import subprocess
import tempfile

import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs
from cosa.repo.doc_lint import model_transport
from cosa.repo.doc_lint.quota_split import quotas
from cosa.repo.labelling import items as lb_items
from cosa.repo.labelling import errors as lb_errors
from cosa.repo.labelling import packets as lb_packets
from cosa.repo.duplicate_check import blind, body_vectors, extract, frozen, structural
from cosa.repo.duplicate_check import config as cfg_mod
from cosa.repo.duplicate_check.proof import monolith_pairs, plant
from cosa.repo.symindex import dart_extractor, dups, js_index, need_input, need_writer
from cosa.repo.symindex import spec as sp
from cosa.repo.symindex import build as sx_build
from cosa.repo.symindex import paths as sx_paths
from cosa.repo.symindex.candidates import vector_build

MONOLITH_FILE  = "src/lupin_app/static/js/notifications.js"
MONOLITH_BLOB  = "f7473f11b19d552da34966cb5bb04bd3ed6bb3cb"
CLIENT_DIR     = "src/lupin_app/static/js"
PLANTED_COUNT  = 60
ALIKE_EVERY    = 3
PER_SOURCE     = 30
MONOLITH_TOTAL = 60
TOP_UP_WAVES   = 6
THREADS        = 6
STRATA         = ( "fable-planted", "opus-work-alike" )
LANG_NAMES     = { "py": "Python", "ts": "TypeScript", "dart": "Dart" }
SHAPE_KEYS     = { "script": "ts", "python": "py", "dart": "dart" }
FENCE          = re.compile( r"^```[A-Za-z]*\s*\n(.*?)\n?```\s*$", re.DOTALL )
ALIKE_SYSTEM   = "You write one function from a short description. Reply with the function source only, in the language named, with no comments about the description."
KEY_FILE       = "answer-key.json"
WRAPPER        = "PlantedWrapper"
PLANTED_FILE   = "planted.json"
SEED           = 20261025
REVIEWERS      = ( "rick", "reviewer-2" )


def make_ask( complete, model ):
    """
    Wrap the async model call as the sync ask that plant_rewrite takes.

    Requires:
        - complete is model_transport.complete or a stand-in with its ( model, system, user ) signature; model is a model id

    Ensures:
        - returns ask( system, user ) giving the reply text, each call run to the end before it returns
    """
    ask = model_transport.blocking_ask( model, call=complete )
    return lambda system, user: unfence( ask( system, user ) )


def unfence( text ):
    """
    Remove one surrounding code fence from a reply.

    Requires:
        - text is a string

    Ensures:
        - returns the text between a leading ``` line and a closing ```, stripped, when the whole reply is one fenced block
        - returns the reply stripped otherwise
    """
    found = FENCE.match( text.strip() )
    return ( found.group( 1 ) if found else text ).strip()


def script_shape( text ):
    """
    Return the shingle set of the first function in script source, or None.

    Requires:
        - text is a function, an arrow function in a const, or a class member, as the definitions of the client are

    Ensures:
        - returns dups.shingles_of of the node kinds of the first function-like definition, read by the TypeScript compiler
        - a source that does not parse alone is tried once inside a class body, so a bare method counts
        - returns None when neither reading holds a function
    """
    for wrapped in ( text, f"class Wrapper {{\n{text}\n}}\n" ):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path( tmp ) / "shape.ts"
            path.write_text( wrapped, encoding="utf-8" )
            found = js_index.extract_js_shapes( tmp, [ path ] )[ "defs" ]
        if found: return dups.shingles_of( found[ 0 ][ "kinds" ] )
    return None


def dart_shape( text, data_root, name ):
    """
    Return the shingle set of the first judged Dart definition in source, or None.

    Requires:
        - text is a definition's source; name is the original's dotted name, which says what it is parsed inside
        - data_root is the repo's data folder, where the analyzer's scratch project lives

    Ensures:
        - returns dups.shingles_of of the body kinds of the first definition with a body, parsed as plant.wrap_dart wraps it
        - returns None when the source does not parse or holds no definition with a body
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path( tmp ) / "shape.dart"
        path.write_text( plant.wrap_dart( text, name ), encoding="utf-8" )
        found = dart_extractor.extract_dart( tmp, [ path ], data_root, warnings=[], bodies=True )[ "defs" ]
    return dups.shingles_of( found[ 0 ][ "kinds" ] ) if found else None


def _need_for( rec, root ):
    """Return the stripped need input for a definition, by need_input or strip_names."""
    if rec[ "lang" ] == "py": return plant.python_need( rec, root )
    declared    = [ n for n in rec[ "declared" ] if len( n ) >= need_input.MIN_NAME_LEN and n not in need_input.KEEP_NAMES ]
    text, names = plant.strip_names( rec[ "text" ], declared, rec[ "name" ].split( "." )[ -1 ] )
    kind        = "method" if "." in rec[ "name" ] and "<locals>" not in rec[ "name" ] else "function"
    return need_input.NeedInput( member_id=rec[ "id" ], kind=kind, text=text, forbidden=names )


def write_sentence( need, lang, ask ):
    """
    Ask for the one-sentence need of a stripped definition until it passes the form check.

    Requires:
        - need is a NeedInput; lang is "py" or "ts"; ask takes ( system prompt, user prompt ) and returns the reply text

    Ensures:
        - returns ( sentence, tried ): the first sentence for which need_writer.check_form finds no failure, or None after need_writer.MAX_ATTEMPTS tries
        - tried lists the failure kinds of each rejected try; each retry names the last failure kinds, the own names the last sentence used and its length
    """
    failures, tried, own, words = None, [], None, None
    for _ in range( need_writer.MAX_ATTEMPTS ):
        sentence = need_writer.extract_sentence( ask( need_writer.system_prompt( lang ), need_writer.build_prompt( need, failures=failures, own_words=own, last_words=words, write_lang=lang ) ) )
        failures = need_writer.check_form( sentence, need )
        if not failures: return sentence, tried
        tried.append( failures )
        own, words = need_writer.own_words_found( sentence, need ), len( sentence.split() )
    return None, tried


def plant_one( rec, root, method, asks, shape_of ):
    """
    Plant one pair for an original, by a Fable rewrite or an Opus work-alike.

    Requires:
        - rec is a definition record; method is "fable-planted" or "opus-work-alike"
        - asks holds rewrite, sentence and alike, each an ask( system, user ); shape_of reads a source's shingles
        - for a Dart original shape_of also takes the keyword name, the original's dotted name

    Ensures:
        - returns { original, stratum, rewrite_text, ... } with status "planted", or status "failed" and the failure kinds when no rewrite passed
        - a definition need_input cannot resolve, and a rewrite that cannot be extracted as a definition, are failures naming the reason, so the next original is tried and the run goes on
        - a Fable rewrite is made by plant_rewrite with the banned words; an Opus work-alike is written from the need sentence alone, never seeing the original
        - a work-alike must parse and must not have the original's shape; it is not checked for banned words because it never saw them
    """
    lang  = rec[ "lang" ]
    base  = { "original": rec[ "id" ], "stratum": method }
    data  = sx_paths.data_dir( root ) if lang == "dart" else None
    if lang == "dart": shape_of = functools.partial( shape_of, name=rec[ "name" ] )
    try:
        need = _need_for( rec, root )
    except ValueError as e:
        return { **base, "status": "failed", "failures": [ { "need": str( e ) } ] }
    if method == STRATA[ 0 ]:
        banned = plant.banned_names( rec, need.forbidden if rec[ "lang" ] == "py" else [] )
        made   = plant.plant_rewrite( rec[ "text" ], banned, asks[ "rewrite" ], shape_of )
        if made[ "status" ] == "failed": return { **base, "status": "failed", "failures": made[ "failures" ] }
        return checked( rec, { **base, "status": "planted", "rewrite_text": made[ "rewrite" ], "tries": made[ "tries" ] }, data )
    sentence, tried = write_sentence( need, lang, asks[ "sentence" ] )
    if sentence is None: return { **base, "status": "failed", "failures": [ { "sentence": tried } ] }
    reply    = asks[ "alike" ]( ALIKE_SYSTEM, f"Language: {LANG_NAMES[ rec[ 'lang' ] ]}\nDescription: {sentence}" )
    failed   = plant.check_rewrite( rec[ "text" ], reply, [], shape_of )
    if failed: return { **base, "status": "failed", "failures": [ failed ] }
    return checked( rec, { **base, "status": "planted", "rewrite_text": reply, "tries": 1, "sentence": sentence }, data )


def plant_all( originals, root, asks, shape_of, count=PLANTED_COUNT, threads=THREADS, alike_every=ALIKE_EVERY ):
    """
    Plant pairs for originals in waves until count are planted or the originals run out.

    Requires:
        - originals are definition records in the order they are to be tried, script and Python in the shares wanted
        - asks, shape_of as plant_one takes them

    Ensures:
        - every ALIKE_EVERY-th original in the order is an Opus work-alike and the rest Fable rewrites
        - returns { planted, failed }: the planted results, at most count, in the order of originals, and the failed ones with their failure kinds
        - the next wave tries only as many originals as there are places still to fill
    """
    planted, failed, nxt = [], [], 0
    with concurrent.futures.ThreadPoolExecutor( max_workers=threads ) as pool:
        while len( planted ) < count and nxt < len( originals ):
            wave = originals[ nxt : nxt + ( count - len( planted ) ) ]
            jobs = [ pool.submit( plant_one, rec, root, STRATA[ 1 ] if ( nxt + i ) % alike_every == 0 else STRATA[ 0 ], asks, shape_of ) for i, rec in enumerate( wave ) ]
            nxt += len( wave )
            for job in jobs: ( planted if ( r := job.result() )[ "status" ] == "planted" else failed ).append( r )
    return { "planted": planted, "failed": failed }


def monolith_every_definition( root ):
    """
    Extract every definition of the monolith, of any size, from a copy of its pinned bytes.

    Requires:
        - root is the repository root holding MONOLITH_FILE

    Ensures:
        - raises unless the file is the pinned blob; copies it to a temporary tree at the same relative path, so ids equal those of an extraction from root
        - returns ( temporary tree path as TemporaryDirectory, all definitions, in extraction order )

    Raises:
        - ValueError if the file is not the pinned blob
    """
    source = pathlib.Path( root ) / MONOLITH_FILE
    monolith_pairs.check_pin( source, MONOLITH_BLOB )
    tmp    = tempfile.TemporaryDirectory()
    copy   = pathlib.Path( tmp.name ) / MONOLITH_FILE
    copy.parent.mkdir( parents=True )
    shutil.copyfile( source, copy )
    report = extract.extract_tree( tmp.name, [ copy ], "server" )
    extract.completeness( report )
    return tmp, report[ "definitions" ]


def monolith_definitions( root, min_nodes ):
    """
    Extract the monolith's definitions of min_nodes nodes or more from its pinned bytes.

    Requires:
        - root is the repository root holding MONOLITH_FILE

    Ensures:
        - returns ( temporary tree path as TemporaryDirectory, definitions of min_nodes nodes or more, in extraction order ), as monolith_every_definition reads them

    Raises:
        - ValueError if the file is not the pinned blob
    """
    tmp, every = monolith_every_definition( root )
    return tmp, [ d for d in every if d[ "nodes" ] >= min_nodes ]


def monolith_candidates( root, cfg, client, cache_dir, per_source=PER_SOURCE, nominated=(), total=MONOLITH_TOTAL ):
    """
    Build the tagged candidate pairs of the monolith from its two automatic sources.

    Requires:
        - cfg is the frozen configuration; client embeds bodies (body_vectors.ensure_vectors); nominated is empty unless a person named pairs; total is the size the list is to reach

    Ensures:
        - returns { defs, pairs, blob }: the monolith's definitions, the structural pairs (up to per_source), the neighbour pairs that bring the list to total, and the nominated ones, and the pinned blob sha
        - dups gets every definition, not only those of min_nodes nodes or more, because it numbers a repeated name ~2 before its own cut
        - the structural source is jscpd and dups.find_duplicates over a copy of the pinned file, merged by structural.clone_pairs; their sizes are on different scales, which only orders them
    """
    tmp, every = monolith_every_definition( root )
    defs       = [ d for d in every if d[ "nodes" ] >= cfg[ "min_nodes" ] ]
    with tmp:
        report = structural.run_jscpd( tmp.name, [ CLIENT_DIR ], cfg )
        found  = structural.script_clones( sp.spec_for( tmp.name ), [ pathlib.Path( tmp.name ) / MONOLITH_FILE ], every, cfg[ "min_nodes" ] )
    pairs   = structural.clone_pairs( structural.parse_jscpd( report, defs, cfg[ "clone_cover" ] ), found )
    vectors = body_vectors.ensure_vectors( defs, client, cache_dir, cfg[ "body_chars" ] )[ "vectors" ]
    tagged  = monolith_pairs.candidate_pairs( defs, pairs, vectors, [ list( n ) for n in nominated ], per_source, total )
    return { "defs": defs, "pairs": monolith_pairs.assemble_pairs( tagged ), "blob": MONOLITH_BLOB }


def unordered_key( a, b ):
    """Return the key of an unordered pair of definition ids, as proof_run.label_key writes it."""
    return "|".join( sorted( ( a, b ) ) )


def item_id( a, b ):
    """Return an opaque item id for a pair that carries no source, stratum or order."""
    return "pair-" + hashlib.sha256( unordered_key( a, b ).encode( "utf-8" ) ).hexdigest()[ :10 ]


def pair_item( first, second, seed ):
    """
    Build one blind item from two definition records.

    Requires:
        - first and second are definition records with id and text

    Ensures:
        - returns { item, row }: a semdup_pair item whose payload is the two sources, one as a and the other as b, in an order drawn by the seed and the pair key, and a key row naming which id is a
        - the item holds nothing but the two texts
    """
    mine    = sorted( [ first, second ], key=lambda d: d[ "id" ] )
    random.Random( f"{seed}|{unordered_key( first[ 'id' ], second[ 'id' ] )}" ).shuffle( mine )
    return { "item": lb_items.make_item( lb_items.DUPLICATE_PAIR, item_id( first[ "id" ], second[ "id" ] ), { "a": mine[ 0 ][ "text" ], "b": mine[ 1 ][ "text" ] } ),
             "row": { "a": mine[ 0 ][ "id" ], "b": mine[ 1 ][ "id" ] } }


def rewrite_record( result, original, folder, number, data_root=None ):
    """
    Make the definition record of a planted rewrite, new-origin, from its text.

    Requires:
        - result is a planted result of plant_one; original is its original's record; folder is a writable directory, absolute or relative; number makes the folder unique
        - data_root is the repo's data folder when the original is Dart

    Ensures:
        - returns the first definition extracted from the rewrite, written under folder/<number> at the original's own file path, so nothing in the record says it was planted
        - a script rewrite that does not parse alone is tried inside a class body, and the class name is taken off the definition's name
        - a Dart member is parsed inside a class named for its owner (plant.wrap_dart), so its name keeps the owner and the class is not part of it
        - the id is the one definition_id gives the new-origin record
        - raises when the extraction finds no definition

    Raises:
        - ValueError if no definition could be extracted from the rewrite
    """
    root = pathlib.Path( folder ).resolve() / f"{number:03d}"
    path = root / original[ "file" ]
    path.parent.mkdir( parents=True, exist_ok=True )
    if original[ "lang" ] == "dart":
        path.write_text( plant.wrap_dart( result[ "rewrite_text" ], original[ "name" ] ), encoding="utf-8" )
        found = extract.extract_tree( root, [ path ], "new", data_root )[ "definitions" ]
        if not found: raise ValueError( f"no definition could be extracted from the rewrite of {original[ 'id' ]}" )
        return found[ 0 ]
    for wrapped in ( False, True ):
        path.write_text( f"class {WRAPPER} {{\n{result[ 'rewrite_text' ]}\n}}\n" if wrapped else result[ "rewrite_text" ] + "\n", encoding="utf-8" )
        found = extract.extract_tree( root, [ path ], "new" )[ "definitions" ]
        if found or original[ "lang" ] == "py": break
    if not found: raise ValueError( f"no definition could be extracted from the rewrite of {original[ 'id' ]}" )
    made = found[ 0 ]
    if wrapped:
        made[ "name" ] = made[ "name" ].removeprefix( f"{WRAPPER}." )
        made[ "id" ]   = extract.definition_id( "new", made[ "file" ], made[ "name" ], made[ "text" ] )
    return made


def checked( original, planted, data_root=None ):
    """
    Turn a planted result into a failure when its rewrite cannot be made into a definition.

    Requires:
        - original is the definition record; planted is a planted result of plant_one; data_root is as rewrite_record takes it

    Ensures:
        - returns planted unchanged when rewrite_record can extract a definition from it
        - otherwise returns the same result with status "failed" and the reason, so the next original takes its place
    """
    with tempfile.TemporaryDirectory() as tmp:
        try:
            rewrite_record( planted, original, tmp, 0, data_root )
        except ValueError as e:
            return { "original": planted[ "original" ], "stratum": planted[ "stratum" ], "status": "failed", "failures": [ { "extract": str( e ) } ] }
    return planted


def prepare( planted, mono, reviewers, seed, out_dir, config_sha, provenance ):
    """
    Write the blind packets and, apart from them, the answer key.

    Requires:
        - planted is a list of { original, rewrite, stratum } with both sides definition records; mono is monolith_candidates' result
        - reviewers are two or more names for export_packets
        - provenance names the source_commit and index_generation the pairs were cut from

    Ensures:
        - the key records the source_commit and index_generation, and each packet carries them in a file beside it
        - writes <out_dir>/packets/packet-<reviewer>.jsonl with the same items in a different order each, and <out_dir>/key/answer-key.json once
        - a packet holds item ids and the two texts only; the key maps each item id to its ids, which side is a, its kind and its stratum or source
        - returns { packets, key, items }

    Raises:
        - FileExistsError if the key already exists, before anything is written
        - LabellingError PROVENANCE_MISSING for a provenance without a commit or an index generation, before anything is written
    """
    provenance = lb_packets.check_provenance( provenance )
    by_id, built = { d[ "id" ]: d for d in mono[ "defs" ] }, []
    rows  = {}
    for p in planted:
        made = pair_item( p[ "original" ], p[ "rewrite" ], seed )
        rows[ made[ "item" ][ "item_id" ] ] = { **made[ "row" ], "kind": "planted", "stratum": p[ "stratum" ] }
        built.append( made[ "item" ] )
    for p in mono[ "pairs" ]:
        made = pair_item( by_id[ p[ "ids" ][ 0 ] ], by_id[ p[ "ids" ][ 1 ] ], seed )
        rows[ made[ "item" ][ "item_id" ] ] = { **made[ "row" ], "kind": "monolith", "stratum": f"monolith:{p[ 'source' ]}" }
        built.append( made[ "item" ] )
    out   = pathlib.Path( out_dir )
    key   = out / "key" / KEY_FILE
    if key.exists(): raise FileExistsError( f"{key} already exists; packets are made once" )
    key.parent.mkdir( parents=True, exist_ok=True )
    paths = lb_packets.export_packets( built, reviewers, seed, out / "packets", provenance )
    record = { **provenance, "config_sha": config_sha, "seed": seed, "monolith_blob": mono[ "blob" ], "items": rows }
    with open( key, "x", encoding="utf-8" ) as f: json.dump( record, f, indent=2, sort_keys=True )
    return { "packets": { r: str( p ) for r, p in paths.items() }, "key": str( key ), "items": len( built ) }


def select_pools( server_defs, client_defs, cfg, seed, count=PLANTED_COUNT ):
    """
    Choose the originals to plant from, twice as many as needed.

    Requires:
        - server_defs and client_defs are server-origin definition records; the monolith is not among client_defs

    Ensures:
        - definitions that carry a scrub token (the tool tokens and frozen.ARM_LABELS, the list the frozen configuration scrubs), and nested ones (named <locals>, which need_input cannot address), are left out, and the rest are drawn by plant.select_originals with the frozen minimum
        - returns { script, python }: lists of originals in id order, each long enough to fill its share of count twice over
        - a pool that holds Dart also returns a dart list, and the shares are those plant.select_originals draws for such a pool
    """
    scrub  = blind.scrub_tokens( frozen.ARM_LABELS )
    pool   = [ *server_defs, *client_defs ]
    banned = set( blind.breaching_ids( pool, scrub ) )
    drawn  = plant.select_originals( [ d for d in pool if d[ "id" ] not in banned and "<locals>" not in d[ "name" ] ], count * 2, seed, cfg[ "min_nodes" ] )
    pools  = { "script": [ d for d in drawn if d[ "lang" ] not in ( "py", "dart" ) ], "python": [ d for d in drawn if d[ "lang" ] == "py" ] }
    dart   = [ d for d in drawn if d[ "lang" ] == "dart" ]
    return { **pools, "dart": dart } if dart else pools


def save_doc( path, doc ):
    """
    Write the planted document whole, replacing a previous version in one step.

    Requires:
        - doc is a JSON-serialisable dict; path's folder exists or can be made

    Ensures:
        - the file holds the new document or the old one, never half of either
    """
    path = pathlib.Path( path )
    path.parent.mkdir( parents=True, exist_ok=True )
    tmp  = path.with_name( path.name + ".tmp" )
    tmp.write_text( json.dumps( doc, indent=2, sort_keys=True ), encoding="utf-8" )
    tmp.replace( path )


def top_up_alikes( doc, pools, root, wiring, folder, count=PLANTED_COUNT, threads=THREADS, waves=TOP_UP_WAVES, save=None ):
    """
    Add Opus work-alikes until each language group holds its share.

    Requires:
        - doc is { planted, failed } as run saves it; pools are select_pools' lists; folder is the rewrites folder

    Ensures:
        - each group (script, Python, and Dart when pools holds it) is brought to its share of count divided by ALIKE_EVERY, from originals that failed as work-alikes once (retried once) first and then from originals not yet tried
        - at most waves rounds per group, each asking only for the places still open; a group that runs out of originals or waves stays short and the shortfall is in the result
        - the added pairs are appended to doc[ "planted" ], numbered on from the pairs already there, and every failed try is appended to doc[ "failed" ]
        - save, when given, is called with no argument after every wave, so a model error in a later wave loses nothing already planted
        - returns the number of pairs added
    """
    by_id, added = { d[ "id" ]: d for members_of in pools.values() for d in members_of }, 0
    if "dart" in pools: shares = quotas( count, { name: len( of ) / sum( map( len, pools.values() ) ) for name, of in pools.items() } )
    else: shares = { "script": round( count * plant.SCRIPT_SHARE ), "python": count - round( count * plant.SCRIPT_SHARE ) }
    members      = { "script": lambda lang: lang not in ( "py", "dart" ), "python": lambda lang: lang == "py", "dart": lambda lang: lang == "dart" }
    groups       = tuple( ( name, members[ name ], share // ALIKE_EVERY ) for name, share in shares.items() )
    with concurrent.futures.ThreadPoolExecutor( max_workers=threads ) as pool:
        for name, member, quota in groups:
            for _ in range( waves ):
                have = sum( 1 for p in doc[ "planted" ] if p[ "stratum" ] == STRATA[ 1 ] and member( p[ "original" ][ "lang" ] ) )
                used = { p[ "original" ][ "id" ] for p in doc[ "planted" ] }
                tries = collections.Counter( f[ "original" ] for f in doc[ "failed" ] if f[ "stratum" ] == STRATA[ 1 ] )
                again = [ i for i in tries if tries[ i ] == 1 and i in by_id and member( by_id[ i ][ "lang" ] ) and i not in used ]
                fresh = [ d[ "id" ] for d in pools[ name ] if d[ "id" ] not in used and d[ "id" ] not in { f[ "original" ] for f in doc[ "failed" ] } ]
                wave  = list( dict.fromkeys( again + fresh ) )[ : max( quota - have, 0 ) ]
                if not wave: break
                shape = wiring[ "shape_of" ][ SHAPE_KEYS[ name ] ]
                for r in [ job.result() for job in [ pool.submit( plant_one, by_id[ i ], root, STRATA[ 1 ], wiring[ "asks" ], shape ) for i in wave ] ]:
                    if r[ "status" ] == "failed":
                        doc[ "failed" ].append( r )
                        continue
                    first = by_id[ r[ "original" ] ]
                    data  = sx_paths.data_dir( root ) if first[ "lang" ] == "dart" else None
                    doc[ "planted" ].append( { "original": first, "rewrite": rewrite_record( r, first, folder, len( doc[ "planted" ] ), data ), "stratum": r[ "stratum" ] } )
                    added += 1
                if save is not None: save()
    return added


def source_provenance( root, spec_fn=None, fresh_fn=sx_build.is_fresh ):
    """
    Name the commit and the index generation a run over this tree is cut from.

    Requires:
        - root is a git work tree with a published index
        - spec_fn( root ) gives the index spec, None meaning the spec under the repo's `index *` keys
        - fresh_fn( spec, out_dir ) says whether the live index matches the tree

    Ensures:
        - returns { source_commit, index_generation }: the full id of HEAD and the name of the live generation folder
        - the tree is clean in its tracked files, a failed status read counting as not clean, and the live generation matches the tree now, so the commit is the one the index was built from

    Raises:
        - LabellingError PROVENANCE_MISSING when the tree has no commit, has uncommitted tracked changes, has no published index, or the index is stale
    """
    where = str( root )
    try:
        commit = _git( root, "rev-parse", "HEAD" )
        dirty  = _git( root, "status", "--porcelain", "--untracked-files=no" ) if commit else ""
    except OSError:
        commit, dirty = None, ""
    if dirty is None or dirty: raise lb_errors.LabellingError( lb_errors.PROVENANCE_MISSING, f"{where}: tracked files differ from HEAD or could not be read, so HEAD is not the commit the pairs are read from" )
    out = sx_paths.default_out_dir( root )
    gen = sx_build.current_generation( out )
    if commit and gen is not None and not fresh_fn( spec_fn( root ) if spec_fn else sp.spec_for( root, *sp.repo_keys( root ) ), out ):
        raise lb_errors.LabellingError( lb_errors.PROVENANCE_MISSING, f"{where}: the live index {gen.name} is stale against the tree, so it was not built from this commit" )
    return lb_packets.check_provenance( { "source_commit": commit, "index_generation": gen.name if gen is not None else None }, where )


def _git( root, *args ):
    """
    Run one git command in root.

    Ensures:
        - returns the stripped stdout, or None when git fails

    Raises:
        - OSError when root cannot be entered
    """
    done = subprocess.run( [ "git", *args ], cwd=root, capture_output=True, text=True )
    return done.stdout.strip() if done.returncode == 0 else None


def _dart_figures( wiring, doc, min_nodes ):
    """
    Break a run's Dart pool and planting results down by judged kind.

    Requires:
        - wiring holds server_defs and client_defs; doc is the planted document { planted, failed }

    Ensures:
        - returns { dart_kinds, dart_kinds_without_a_plant }
        - dart_kinds gives per kind: definitions in the pool, under_min_nodes, planted pairs and failed_tries
        - share_under_min_nodes is under_min_nodes over definitions, or None for a kind the pool does not hold
        - dart_kinds_without_a_plant names every kind with no planted pair, in DART_KINDS order
    """
    pool  = [ *wiring[ "server_defs" ], *wiring[ "client_defs" ] ]
    by_id = { d[ "id" ]: d for d in pool }
    table = plant.dart_kind_report( { "definitions": pool, "under_min_nodes": [ d for d in pool if d[ "nodes" ] < min_nodes ],
                                      "planted": [ p[ "original" ] for p in doc[ "planted" ] ], "failed_tries": [ by_id[ f[ "original" ] ] for f in doc[ "failed" ] ] } )
    for row in table.values(): row[ "share_under_min_nodes" ] = row[ "under_min_nodes" ] / row[ "definitions" ] if row[ "definitions" ] else None
    return { "dart_kinds": table, "dart_kinds_without_a_plant": [ kind for kind, row in table.items() if not row[ "planted" ] ] }


def run( root, out_dir, cfg, wiring, seed=SEED, count=PLANTED_COUNT, reviewers=REVIEWERS, provenance=None ):
    """
    Plant the pairs, collect Lupin's monolith pairs and write the packets and key.

    Requires:
        - cfg is the verified frozen configuration
        - wiring holds server_defs and client_defs (server-origin records, the monolith left out of client_defs), asks, shape_of ( a dict of readers keyed py, ts and dart ), client and cache_dir

    Ensures:
        - plants count pairs, 60% script and 40% Python unless the pool holds Dart, when each language gets the share select_pools drew, one third of each share as Opus work-alikes, each rewrite extracted to a new-origin record
        - a work-alike that fails is replaced by a Fable pair, and top_up_alikes then adds work-alikes until the third is reached, so the total can pass count
        - the planted pairs are written to <out>/key/planted.json before the monolith step, and a run that finds the file reads it instead of asking the models again, so a later failure costs no model call
        - the file also records the seed, count and config_sha it was made for; a run that finds a file made for other values, or for none, raises before any model call
        - the packets and key record the provenance given, or source_provenance( root ) when none is given; a tree that cannot name its commit and index generation is refused before any model call
        - returns prepare's result plus planted and failed counts by stratum, so a short count is visible
        - a pool that holds Dart also returns _dart_figures: the counts by judged kind and the kinds with no planted pair
        - only a Lupin checkout has monolith pairs; any other repo's samples all come from its own pool, and its key records no monolith blob

    Raises:
        - ValueError if <out>/key/planted.json was made for a different seed, count or config_sha, or records none
    """
    provenance = provenance if provenance is not None else source_provenance( root )
    out_dir = pathlib.Path( out_dir ).resolve()
    folder  = out_dir / "key"
    saved   = folder / PLANTED_FILE
    pools   = select_pools( wiring[ "server_defs" ], wiring[ "client_defs" ], cfg, seed, count )
    inputs  = { "seed": seed, "count": count, "config_sha": cfg[ "config_sha" ] }
    if saved.exists():
        doc = json.loads( saved.read_text( encoding="utf-8" ) )
        if doc.get( "inputs" ) != inputs: raise ValueError( f"{saved} was made for {doc.get( 'inputs' )}, not for {inputs}; use a new --out folder or remove the file to plant again" )
    else:
        if "dart" in pools: wants = quotas( count, { name: len( of ) / sum( map( len, pools.values() ) ) for name, of in pools.items() } )
        else: wants = { "script": round( count * plant.SCRIPT_SHARE ), "python": count - round( count * plant.SCRIPT_SHARE ) }
        made    = [ plant_all( pools[ name ], root, wiring[ "asks" ], wiring[ "shape_of" ][ SHAPE_KEYS[ name ] ], want ) for name, want in wants.items() ]
        by_id   = { d[ "id" ]: d for members in pools.values() for d in members }
        data    = sx_paths.data_dir( root ) if "dart" in pools else None
        doc     = { "planted": [ { "original": by_id[ r[ "original" ] ], "rewrite": rewrite_record( r, by_id[ r[ "original" ] ], folder / "rewrites", i, data ), "stratum": r[ "stratum" ] }
                                 for i, r in enumerate( r for m in made for r in m[ "planted" ] ) ],
                    "failed": [ r for m in made for r in m[ "failed" ] ], "inputs": inputs }
        save_doc( saved, doc )
    top_up_alikes( doc, pools, root, wiring, folder / "rewrites", count, save=lambda: save_doc( saved, doc ) )
    mono    = monolith_candidates( root, cfg, wiring[ "client" ], wiring[ "cache_dir" ] ) if sp.is_lupin_tree( root ) else { "defs": [], "pairs": [], "blob": None }
    out     = prepare( doc[ "planted" ], mono, reviewers, seed, out_dir, cfg[ "config_sha" ], provenance )
    return { **out, "planted": { s: sum( 1 for p in doc[ "planted" ] if p[ "stratum" ] == s ) for s in STRATA }, "failed": len( doc[ "failed" ] ),
             "monolith": { src: sum( 1 for p in mono[ "pairs" ] if p[ "source" ] == src ) for src in monolith_pairs.SOURCES },
             **( _dart_figures( wiring, doc, cfg[ "min_nodes" ] ) if "dart" in pools else {} ) }


def tree_definitions( root, config=None ):
    """
    Extract the server and client definitions of a tree.

    Requires:
        - root is a repository root or a worktree of one, with git
        - config has a ConfigurationManager `get` method, or is None to build the process's own

    Ensures:
        - only files of the repo's `duplicate check languages` are read, under its spec's source dirs and exclude
        - server_defs are those of the Python files of the spec
        - in a Lupin checkout client_defs are those of the tracked script files of CLIENT_DIR except the monolith
        - in any other tree client_defs are those of the spec's script and Dart files
        - returns { server_defs, client_defs }, each extract_tree's definitions with origin "server"

    Raises:
        - DuplicateCheckError EXTRACT_INCOMPLETE naming a Dart file that did not parse or whose account does not close
    """
    config, name = sp.repo_keys( root, config )
    judged       = chs.duplicate_check_languages( config, name )
    suffixes     = tuple( suffix for suffix, lang in sp.SUFFIX_LANG.items() if lang in judged )
    held         = [ f for f in sp.all_files( sp.spec_for( root, config, name ) ) if str( f ).endswith( suffixes ) ]
    py_files     = [ f for f in held if str( f ).endswith( ".py" ) ]
    if sp.is_lupin_tree( root ):
        tracked = subprocess.run( [ "git", "ls-files", "--", CLIENT_DIR ], cwd=root, capture_output=True, text=True, check=True ).stdout.split()
        clients = [ pathlib.Path( root ) / f for f in tracked if f.endswith( suffixes ) and f.endswith( extract.SCRIPT_SUFFIXES ) and not f.endswith( ( ".d.ts", ".min.js" ) ) and f != MONOLITH_FILE ]
    else:
        clients = [ f for f in held if not str( f ).endswith( ".py" ) ]
    server = extract.extract_tree( root, py_files, "server" )
    client = extract.extract_tree( root, clients, "server", sx_paths.data_dir( root ) )
    extract.completeness( { **client, "skipped_script": [], "script_accounts": [] } )          # Dart only: script keeps its lenient reading
    return { "server_defs": server[ "definitions" ], "client_defs": client[ "definitions" ] }


def live_wiring( root, cache_dir, complete=model_transport.complete, client=None ):
    """
    Build the wiring that talks to the real tree and the real models.

    Requires:
        - root is the repository root; cache_dir is the vectors folder; complete is the async model call; client embeds bodies, or None for the FastAPI endpoints

    Ensures:
        - returns the dict run takes: the server_defs and client_defs of tree_definitions( root ),
          three asks (the `duplicate check proof rewrite model` INI key for rewrites, read when called; the `symindex need writer model` key for sentences;
          the `duplicate check proof alike model` key for work-alikes, each read when called) and the shape readers
        - the dart reader works out the data folder of root only when it is called

    Raises:
        - CodeHealthSettingError when the rewrite, need-writer or alike model key is blank or absent
    """
    return { **tree_definitions( root ),
             "asks": { "rewrite": make_ask( complete, chs.model_id( chs.REWRITE_MODEL_KEY ) ), "sentence": make_ask( complete, chs.model_id( chs.NEED_WRITER_MODEL_KEY ) ), "alike": make_ask( complete, chs.model_id( chs.ALIKE_MODEL_KEY ) ) },
             "shape_of": { "py": plant.python_shape, "ts": script_shape, "dart": lambda text, name: dart_shape( text, sx_paths.data_dir( root ), name ) },
             "client": client if client is not None else vector_build.EndpointClient(), "cache_dir": cache_dir }


def main( argv=None, make_wiring=live_wiring ):
    """
    Prepare the proof labelling packets and print what was written.

    Requires:
        - argv holds --out, a folder that does not hold an answer key yet, and optionally --claude-cli-path, a binary new enough for the models
        - argv may hold --root, the checkout of the repo to prove, else the project root; make_wiring( root, cache_dir ) gives the wiring

    Ensures:
        - checks the frozen configuration against the live one first, then runs run() under that root and prints the result as JSON
        - returns 0

    Raises:
        - DuplicateCheckError CONFIG_DRIFT if the frozen file is not the live configuration
    """
    parser = argparse.ArgumentParser( description="Prepare the Phase 2 proof labelling packets." )
    parser.add_argument( "--out", required=True )
    parser.add_argument( "--claude-cli-path", default=None )
    parser.add_argument( "--root", default=None )
    args   = parser.parse_args( argv )
    model_transport.configure( args.claude_cli_path )
    root   = cu.get_project_root() if args.root is None else str( pathlib.Path( args.root ).resolve() )
    cfg    = cfg_mod.verify_frozen( frozen.frozen_path(), frozen.live_config() )
    result = run( root, args.out, cfg, make_wiring( root, pathlib.Path( args.out ) / "vectors" ) )
    print( json.dumps( result, indent=2, sort_keys=True ) )
    return 0


if __name__ == "__main__": raise SystemExit( main() )  # pragma: no cover - command-line entry point
