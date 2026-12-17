"""Reading a brief: what the model is asked, and what is kept from its answer."""

from dataclasses import dataclass, field

from cosa.agents.demo_builder.config import MAX_OPTIONS

# One option of each tick-any question is "None of these".
MAX_OFFERED = MAX_OPTIONS - 1

SYSTEM_PROMPT = """You prepare a short narrated demo video of one feature of the Lupin application.
Read the code, the wiki page and the tests of the feature the brief names, using your read-only tools.
Then list the facets of the feature a demo could show, and up to {max_extras} extras worth adding that the brief did not ask for.
Each facet and extra has a short name and one plain sentence saying what the video would show.
List at most {max_facets} facets, most important first.
Reply with one JSON object and nothing else:
{{"summary": "<one sentence on what you understood>",
  "facets": [{{"name": "<short name>", "shows": "<what the video would show>"}}],
  "extras": [{{"name": "<short name>", "shows": "<what the video would show>"}}]}}"""


@dataclass
class Item:
    """One facet or extra: a short name and a line saying what the video would show."""

    name  : str
    shows : str


@dataclass
class Understanding:
    """What the model made of a brief."""

    summary : str
    facets  : list = field( default_factory=list )
    extras  : list = field( default_factory=list )


def build_system_prompt( config ):
    """
    The system prompt for one understanding call.

    Ensures:
        - returns SYSTEM_PROMPT with the config's facet and extra caps filled in
    """
    return SYSTEM_PROMPT.format( max_facets=config.max_facets, max_extras=config.max_extras )


def build_user_message( brief, previous=None, kept=None, added=None ):
    """
    The user message for one understanding call.

    Requires:
        - brief is the text Rick gave
        - previous is the Understanding of the last round, kept the names he kept and added what he wrote in, for a later round; all three None for the first

    Ensures:
        - returns the brief; for a later round it also lists the earlier facets, which he kept, and what he added
    """
    lines = [ f"Brief: {brief}" ]
    if previous is not None:
        lines.append( "Facets offered last time: " + "; ".join( item.name for item in previous.facets ) )
        lines.append( "Extras offered last time: " + ( "; ".join( item.name for item in previous.extras ) or "none" ) )
        lines.append( "Kept: " + ( "; ".join( kept ) or "nothing" ) )
        lines.append( f"He added: {added}" )
        lines.append( "Revise the facets and extras to take what he added into account. Repeat what he kept, with the name unchanged." )
    return "\n".join( lines )


def _items( raw, limit, label, taken=() ):
    """
    Keep the usable entries of one list from the model's reply.

    Requires:
        - raw is whatever the reply held under the list's key
        - taken is the lowercase names already used by another list

    Ensures:
        - returns at most limit Items, and never more than a card question can offer, in order, each with a non-blank name and its own line of what it shows
        - drops an entry that is not an object, has a blank name, or repeats an earlier or taken name (ignoring case), before the limit counts

    Raises:
        - ValueError when raw is present but is not a list
    """
    if raw is None: return [ ]
    if not isinstance( raw, list ): raise ValueError( f"the reply's {label} is not a list" )
    items, seen = [ ], set( taken )
    for entry in raw:
        if not isinstance( entry, dict ): continue
        name = str( entry.get( "name" ) or "" ).strip()
        if not name or name.lower() in seen: continue
        seen.add( name.lower() )
        items.append( Item( name=name, shows=str( entry.get( "shows" ) or "" ).strip() ) )
    return items[ :min( limit, MAX_OFFERED ) ]


def read_understanding( reply, config ):
    """
    Turn the model's JSON reply into an Understanding.

    Requires:
        - reply is the object the client recovered

    Ensures:
        - returns an Understanding with at least one facet, within the config's caps
        - an extra that repeats a facet's name is dropped before the extras cap counts

    Raises:
        - ValueError when the reply is not an object, or holds no usable facet
    """
    if not isinstance( reply, dict ): raise ValueError( "the reply is not a JSON object" )
    facets = _items( reply.get( "facets" ), config.max_facets, "facets" )
    if not facets: raise ValueError( "the reply names no facet to demo" )
    extras = _items( reply.get( "extras" ), config.max_extras, "extras", { item.name.lower() for item in facets } )
    return Understanding( summary=str( reply.get( "summary" ) or "" ).strip(), facets=facets, extras=extras )


def carry_kept( understanding, previous, kept ):
    """
    Put back what he kept last round and the new reply left out.

    Requires:
        - understanding is this round's, previous is the last round's, and kept holds names from previous

    Ensures:
        - returns an Understanding whose facets and extras start with the kept ones the new reply does not name, ignoring case
        - each list stays within what a card question can offer; a new item is dropped before one that was put back
    """
    named = { item.name.lower() for item in understanding.facets + understanding.extras }
    def lost( items ): return [ item for item in items if item.name in kept and item.name.lower() not in named ]
    return Understanding(
        summary = understanding.summary,
        facets  = ( lost( previous.facets ) + understanding.facets )[ :MAX_OFFERED ],
        extras  = ( lost( previous.extras ) + understanding.extras )[ :MAX_OFFERED ],
    )


async def understand( client, brief, config, previous=None, kept=None, added=None ):
    """
    Ask the model what the brief means, once.

    Requires:
        - client has an async call_with_json_output( system_prompt, user_message )

    Ensures:
        - returns the Understanding read_understanding makes of the reply

    Raises:
        - ValueError as read_understanding does
    """
    reply = await client.call_with_json_output( build_system_prompt( config ), build_user_message( brief, previous, kept, added ) )
    return read_understanding( reply, config )
