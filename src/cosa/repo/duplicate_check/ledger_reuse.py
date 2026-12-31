"""
Reuse a saved judge ruling that another model, or an older shortlist, already gave.

A ruling is looked up by the definition, the prompt and the slot. The model that gave it does not matter.
"""
from cosa.repo.doc_lint import harness_runner
from cosa.repo.duplicate_check import extract

OLD_AT   = 1
NEW_AT   = 2
PROMPT   = 3
MODEL_AT = 4
SLOT_AT  = 5


def saved_rulings( entries, stage ):
    """
    Index the readable rulings of a ledger by the definition they ruled on.

    Requires:
        - entries is a ledger's { key: value } map; stage is the stage name the judge keys with

    Ensures:
        - returns { ( new hash, prompt version, slot ): [ ( old hash, model id, value ) ] } for each ledger key of this stage whose value holds rulings
        - a key of another stage, and a value that is unreadable, are left out
        - the list of a definition runs in key order, so a lookup gives the same answer on every run
    """
    index = {}
    for key in sorted( entries ):
        parts = key.split( "|" )
        if parts[ 0 ] != stage or "rulings" not in entries[ key ]: continue
        index.setdefault( ( parts[ NEW_AT ], parts[ PROMPT ], parts[ SLOT_AT ] ), [] ).append( ( parts[ OLD_AT ], parts[ MODEL_AT ], entries[ key ] ) )
    return index


def content_hash( name, text ):
    """
    Hash a definition's name and text, the two fields a moved file keeps.

    Requires:
        - name and text are strings

    Ensures:
        - the path and the origin are not inputs, so a definition keeps the answer when its file moves
    """
    return harness_runner.text_hash( name + "\0" + text )


def placed( rulings, records ):
    """
    Find the definition of this run that each saved ruling names.

    Requires:
        - rulings are saved rulings; records are the full candidate records of the run

    Ensures:
        - returns a list as long as rulings: the ruling with "candidate" set to the run's id, or None where no record is the one it names
        - a candidate is found by id with the origin ignored, so a ruling saved by a daily run is found by a baseline
        - a ruling that holds "content_hash" is also found under a moved file, by that hash, among the records no other ruling took by id
        - failing that, a ruling that holds "text_hash" takes a record with the same text under another name, so two identical methods of two classes can share one saved ruling
    """
    ids = {}
    for c in records:
        for origin in extract.ORIGINS: ids.setdefault( extract.definition_id( origin, c[ "file" ], c[ "name" ], c[ "text" ] ), c[ "id" ] )
        ids[ c[ "id" ] ] = c[ "id" ]
    taken = { ids[ r[ "candidate" ] ] for r in rulings if r[ "candidate" ] in ids }
    found = [ ids.get( r[ "candidate" ] ) for r in rulings ]
    for field, hash_of in ( ( "content_hash", lambda c: content_hash( c[ "name" ], c[ "text" ] ) ), ( "text_hash", lambda c: harness_runner.text_hash( c[ "text" ] ) ) ):
        for i, r in enumerate( rulings ):
            if found[ i ] is None: found[ i ] = next( ( c[ "id" ] for c in records if c[ "id" ] not in taken and hash_of( c ) == r.get( field ) ), None )
            if found[ i ] is not None: taken.add( found[ i ] )
    return [ None if i is None else { **r, "candidate": i } for r, i in zip( rulings, found ) ]


def lookup( saved, stage, pair, prompt_version, slot, records ):
    """
    Find a ruling for a definition among the saved ones of any model.

    Requires:
        - saved is saved_rulings' answer; pair is the judge's { old, new } of the definition against its candidates
        - records are the full candidate records of the definition, in fused order

    Ensures:
        - returns None, or a ledger value of rulings, each ruling carrying "model", the id of the model that gave it, so no ruling reads as another judge's
        - when a saved ruling has the same candidates' text, that ruling is returned whole, with the model of its entry
        - otherwise, when each candidate has one saved verdict under the definition's hash, a ruling is built from them: the first saved entry that names the candidate gives the reason and the model
        - a candidate saved with two different verdicts counts as not saved, and so does a definition with no candidates, so a call is made for it
        - a candidate is matched as placed matches it
        - never makes a model call and never writes
    """
    key    = harness_runner.ledger_key( stage, pair, prompt_version, "", slot ).split( "|" )
    found  = saved.get( ( key[ NEW_AT ], prompt_version, str( slot ) ), [] )
    whole  = [ e for e in found if e[ 0 ] == key[ OLD_AT ] ]
    if whole: return { "rulings": [ { **r, "model": whole[ 0 ][ 1 ] } for r in whole[ 0 ][ 2 ][ "rulings" ] ] }
    if not records: return None
    given  = {}
    for _, model, value in found:
        for r in placed( value[ "rulings" ], records ):
            if r is not None: given.setdefault( r[ "candidate" ], [] ).append( ( r[ "verdict" ], r[ "reason" ], model ) )
    if any( c[ "id" ] not in given or len( { g[ 0 ] for g in given[ c[ "id" ] ] } ) != 1 for c in records ): return None
    return { "rulings": [ { "candidate": c[ "id" ], "verdict": given[ c[ "id" ] ][ 0 ][ 0 ], "reason": given[ c[ "id" ] ][ 0 ][ 1 ], "model": given[ c[ "id" ] ][ 0 ][ 2 ] } for c in records ] }
