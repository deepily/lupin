r"""
Rick's offline page for the forecast-pair truth labels of the judge validation.

Section A, which the page calls part 1, is a seeded blind share of the pairs. It shows the
question, Rick's answer and the forecast. It shows no reader's label. Section B, part 2, holds
every pair on which the two readers differ about material_error, with both readers' labels.
A pair in both sections shows its reader labels only after it has been labelled in section A.
Once they have been shown, the section A answer is locked. Each item asks for one choice. The
page needs no network.

Three options narrow a page. The stance option keeps only the yes/no pairs answered that way.
The kept-draw option carries over the blind ids of an earlier receipt. The draw-from option
limits the new draw to the pairs of one file.

Its inputs are the two files draw.py writes for the readers and each reader's labels file. Run:

    python -m cosa.research.judge_validation.pair_page --answers reader-answers.jsonl \\
        --forecasts reader-forecasts.jsonl --labels one=labels.jsonl --labels two=labels.jsonl \\
        --seed <seed> --out pair-labels.html
"""
import argparse
import hashlib
import html
import json
import pathlib
import re
import sys

from cosa.repo.labelling import adjudicate as adj
from cosa.repo.labelling import confirm as cf
from cosa.repo.labelling import errors as er
from cosa.repo.labelling import rick_page as rp
from cosa.utils import jsonl_file
from cosa.utils.file_hash import file_sha256
from cosa.utils.notification_utils import extract_qualifier_comment

TEMPLATE_RELATIVE = "/src/cosa/research/judge_validation/pair-page-template.html"
SECTION_BLIND     = "A"
SECTION_DISPUTES  = "B"
SHARE             = 0.2
CHOICES           = ( "yes", "no", "cant_tell" )
NO_CONDITION      = "no condition added"
READER_FIELDS     = ( "material_error", "kind", "atom", "note" )
WHOLE_CARD        = "The whole card: judge every field together, and the card's conditions once. Do not charge a field with another field's content."
SAME_CHOICE       = "Both sides chose the same listed option, or both typed their own. Judge what differs in the two texts."


def read_pairs( answers_path, forecasts_path ):
    """
    Join each forecast to the card and answer it is about.

    Requires:
        - answers_path has one JSON line per pair: pair_id, response_type, message, abstract, options, answer
        - forecasts_path has one JSON line per pair: pair_id, field_key, predicted_text
        - answers_path rows also hold actual_text, what the answer says on the point the forecast is about

    Ensures:
        - returns { pair_id: row } where a row holds both files' fields
        - no other field of either file is carried, so an arm or a model cannot reach the page

    Raises:
        - LabellingError BAD_ITEM for no pairs, a pair id repeated in either file, or a pair that only one of the files holds
        - OSError, ValueError or KeyError for a file that cannot be read as stated
    """
    held = []
    for path in ( answers_path, forecasts_path ):
        rows  = jsonl_file.read_jsonl( path )
        by_id = { row[ "pair_id" ]: row for row in rows }
        if len( by_id ) != len( rows ): raise er.LabellingError( er.BAD_ITEM, f"{path}: a pair id appears twice" )
        held.append( by_id )
    cards, forecasts = held
    if not forecasts: raise er.LabellingError( er.BAD_ITEM, "the forecasts file holds no pairs" )
    odd = sorted( set( cards ) ^ set( forecasts ) )
    if odd: raise er.LabellingError( er.BAD_ITEM, f"pairs held by only one file: {len( odd )}, for example {odd[ :3 ]}" )
    return { pair_id: { "pair_id": pair_id, "field_key": row[ "field_key" ], "predicted_text": row[ "predicted_text" ],
                        **{ key: cards[ pair_id ][ key ] for key in ( "response_type", "message", "abstract", "options", "answer", "actual_text" ) } }
             for pair_id, row in forecasts.items() }


def read_reader( path, pair_ids ):
    """
    Read one reader's labels and check there is one for every pair and no other.

    Requires:
        - path has one JSON line per pair: pair_id, material_error, kind, atom, note

    Ensures:
        - returns { pair_id: { material_error, kind, atom, note } }

    Raises:
        - LabellingError BAD_LABEL for a repeated, missing or unknown pair id, or a material_error that is not true or false
    """
    labels = {}
    for row in jsonl_file.read_jsonl( path ):
        pair_id = row[ "pair_id" ]
        if pair_id in labels: raise er.LabellingError( er.BAD_LABEL, f"{path}: pair {pair_id} is labelled twice" )
        if not isinstance( row[ "material_error" ], bool ): raise er.LabellingError( er.BAD_LABEL, f"{path}: pair {pair_id}: material_error is not true or false" )
        labels[ pair_id ] = { key: row[ key ] for key in READER_FIELDS }
    odd = sorted( set( labels ) ^ set( pair_ids ) )
    if odd: raise er.LabellingError( er.BAD_LABEL, f"{path}: labels and pairs differ on {len( odd )} ids, for example {odd[ :3 ]}" )
    return labels


def draw_blind( pair_ids, seed, share=SHARE ):
    """
    Draw section A, the share Rick labels without seeing any label.

    Requires:
        - pair_ids are distinct strings; seed is non-empty text; share is above 0 and below 1

    Ensures:
        - returns { seed, share, population, ids, ids_sha256 }, the ids drawn by confirm.blind_sample_ids and sorted
        - the same ids and seed give the same draw whatever their order
    """
    ids = cf.blind_sample_ids( list( pair_ids ), seed, share )
    return { "seed": seed, "share": share, "population": len( pair_ids ), "ids": ids, "ids_sha256": rp.ids_sha256( ids ) }


def disputed_ids( first, second ):
    """
    Name the pairs on which the two readers differ about material_error.

    Requires:
        - first and second are read_reader results over the same pairs

    Ensures:
        - returns the pair ids, sorted; a difference in kind, atom or note alone is not a dispute
    """
    as_choices = lambda labels: [ { "item_id": i, "choice": str( row[ "material_error" ] ), "symbols": [] } for i, row in labels.items() ]
    return adj.disputes( as_choices( first ), as_choices( second ) )


def options_text( options ):
    """
    Write a card's stored options as the lines the page shows.

    Requires:
        - options is None, or a stored schema { "questions": [ { header, question, options: [ { label, description } ] } ] }

    Ensures:
        - returns "" for None
        - returns each question as "header: question", or the header alone when no question text is stored
        - each of its options follows as "- label: description"
        - any other shape is returned as indented JSON, so nothing on the card is hidden
    """
    if options is None: return ""
    try:
        lines = []
        for question in options[ "questions" ]:
            asked = question.get( "question" )
            lines.append( question[ "header" ] + ( f": {asked}" if asked else "" ) )
            for option in question.get( "options" ) or []:
                detail = option.get( "description" )
                lines.append( f"- {option[ 'label' ]}" + ( f": {detail}" if detail else "" ) )
        return "\n".join( lines )
    except ( KeyError, TypeError, AttributeError ):
        return json.dumps( options, indent=1, ensure_ascii=False )


def answer_text( answer ):
    """
    Write the stored answer as the lines the page shows.

    Requires:
        - answer is a string or None; a multiple-choice or batch answer is JSON text { "answers": { header: value } }

    Ensures:
        - returns "header: value" lines for such JSON, a list value joined by commas
        - returns any other string unchanged, and "" for None
    """
    if answer is None: return ""
    try:
        picked = json.loads( answer )[ "answers" ].items()
    except ( ValueError, KeyError, TypeError, AttributeError ):
        return answer
    return "\n".join( f"{header}: {', '.join( map( str, value ) ) if isinstance( value, list ) else value}" for header, value in picked )


def inline_html( text ):
    """
    Write one line of Markdown as HTML.

    Requires:
        - text is a string

    Ensures:
        - every character of the text is escaped before any tag is added
        - `code` becomes a code element, whose words are not read as Markdown; **bold** becomes strong and ~~struck~~ del
        - a link shows its words alone, so the page names no outside address
    """
    parts = re.split( r"`([^`]+)`", html.escape( text, quote=False ) )
    for i in range( 0, len( parts ), 2 ):
        parts[ i ] = re.sub( r"\[([^\]]+)\]\([^)\s]*\)", r"\1", parts[ i ] )
        parts[ i ] = re.sub( r"\*\*(.+?)\*\*", r"<strong>\1</strong>", parts[ i ] )
        parts[ i ] = re.sub( r"~~(.+?)~~", r"<del>\1</del>", parts[ i ] )
    return "".join( f"<code>{part}</code>" if i % 2 else part for i, part in enumerate( parts ) )


def table_html( rows ):
    """
    Write the pipe lines of a Markdown table as HTML.

    Requires:
        - rows is a non-empty list of lines, each starting with a pipe

    Ensures:
        - a second row of dashes makes the first row the header and is not shown
        - every other row is shown, cell by cell, through inline_html
    """
    cells  = [ [ cell.strip() for cell in re.split( r"(?<!\\)\|", row.strip().strip( "|" ) ) ] for row in rows ]
    headed = len( cells ) > 1 and all( re.fullmatch( r":?-+:?", cell ) for cell in cells[ 1 ] )
    out    = []
    for n, row in enumerate( cells ):
        if headed and n == 1: continue
        tag = "th" if headed and n == 0 else "td"
        out.append( "<tr>" + "".join( f"<{tag}>{inline_html( cell.replace( chr( 92 ) + '|', '|' ) )}</{tag}>" for cell in row ) + "</tr>" )
    return '<div class="table"><table>' + "".join( out ) + "</table></div>"


def markdown_html( text ):
    """
    Write the Markdown a card is written in as safe HTML.

    Requires:
        - text is a string or None

    Ensures:
        - headings, bullet and numbered lines, tables, fenced blocks and paragraphs become elements; each line of a paragraph keeps its break
        - any other construct shows as its own text, so nothing on the card is hidden
        - an unclosed fence runs to the end of the text
        - returns "" for None or blank text
    """
    out, para, items, rows, fence = [], [], [], [], None
    def flush():
        """Close the open paragraph, list or table."""
        if para: out.append( "<p>" + "<br>".join( para ) + "</p>" )
        if items: out.append( "<ul>" + "".join( f"<li>{item}</li>" for item in items ) + "</ul>" )
        if rows: out.append( table_html( rows ) )
        para.clear()
        items.clear()
        rows.clear()
    for line in ( text or "" ).split( "\n" ):
        if fence is not None:
            if line.strip().startswith( "```" ):
                out.append( "<pre>" + html.escape( "\n".join( fence ), quote=False ) + "</pre>" )
                fence = None
            else: fence.append( line )
            continue
        heading = re.match( r"\s*#{1,6}\s+(.*)", line )
        bullet  = re.match( r"\s*(?:[-*+]|\d+[.)])\s+(.*)", line )
        if line.strip().startswith( "|" ):
            if para or items: flush()
            rows.append( line )
            continue
        if rows: flush()
        if line.strip().startswith( "```" ):
            flush()
            fence = []
        elif heading:
            flush()
            out.append( f"<h4>{inline_html( heading.group( 1 ) )}</h4>" )
        elif bullet:
            if para: flush()
            items.append( inline_html( bullet.group( 1 ) ) )
        elif line.strip():
            if items: flush()
            para.append( inline_html( line.strip() ) )
        else: flush()
    flush()
    if fence is not None: out.append( "<pre>" + html.escape( "\n".join( fence ), quote=False ) + "</pre>" )
    return "".join( out )


def stance_of( pair ):
    """
    Name the stance a yes/no pair's answer took.

    Requires:
        - pair holds response_type and answer

    Ensures:
        - returns "yes", "no" or "neither" for a yes/no pair whose answer is recognised, else ""
    """
    if pair[ "response_type" ] != "yes_no": return ""
    return extract_qualifier_comment( pair[ "answer" ] or "" )[ 0 ] or ""


def said_and_comment( pair ):
    """
    Split an answer into the stance Rick picked and the words he added.

    Requires:
        - pair holds response_type and answer

    Ensures:
        - returns ( "Yes", comment or "" ) for a yes/no answer with a recognised stance
        - returns ( "", answer_text of the answer ) for any other pair
    """
    stance = stance_of( pair )
    if not stance: return "", answer_text( pair[ "answer" ] )
    return stance.capitalize(), extract_qualifier_comment( pair[ "answer" ] )[ 1 ] or ""


def page_items( pairs, blind_ids, dispute_ids, readers, ruling="" ):
    """
    Build what the page embeds, section A first.

    Requires:
        - pairs is read_pairs' result; blind_ids and dispute_ids are ids of it
        - readers maps each reader's name to its read_reader result; ruling is text the manager has ruled for the disputes, or ""

    Ensures:
        - returns one dict per section entry, in id order within a section: key, pair_id, section, card_type, card_html, abstract_html, options, question, answer, said, comment, shared, actual, forecast, readers, ruling
        - card_html and abstract_html are markdown_html of the card's message and abstract
        - said and comment are said_and_comment's; actual is "" when it only repeats the comment or says no condition was added
        - ruling is on section B entries alone, so a blind entry never carries it
        - shared says what the two sides already agree on, which draw.py guarantees for the pairs it draws: "Both answered <stance>." for yes/no, SAME_CHOICE for multiple choice, "" otherwise
        - question is the pair's field_key, or WHOLE_CARD for a batch pair that has none, in both sections
        - key is "<section>:<pair_id>", unique even for a pair that is in both sections
        - a section A entry has an empty readers list, whatever the readers said
        - a section B entry lists each reader's name, material_error, kind, atom and note
    """
    out = []
    for section, ids in ( ( SECTION_BLIND, blind_ids ), ( SECTION_DISPUTES, dispute_ids ) ):
        for pair_id in sorted( ids ):
            pair  = pairs[ pair_id ]
            shown = [] if section == SECTION_BLIND else [ dict( labels[ pair_id ], name=name ) for name, labels in readers.items() ]
            same  = SAME_CHOICE if pair[ "response_type" ] == "multiple_choice" else ""
            if stance_of( pair ): same = f"Both answered {stance_of( pair )}."
            said, comment = said_and_comment( pair )
            actual = pair[ "actual_text" ] or ""
            if actual in ( NO_CONDITION, comment ): actual = ""
            asked = pair[ "field_key" ]
            if pair[ "response_type" ] == "open_ended_batch" and not asked: asked = WHOLE_CARD
            out.append( { "key": f"{section}:{pair_id}", "pair_id": pair_id, "section": section, "card_type": pair[ "response_type" ],
                          "card_html": markdown_html( pair[ "message" ] ), "abstract_html": markdown_html( pair[ "abstract" ] ),
                          "options": options_text( pair[ "options" ] ), "question": asked, "answer": answer_text( pair[ "answer" ] ),
                          "said": said, "comment": comment, "shared": same, "actual": actual, "forecast": pair[ "predicted_text" ] or "",
                          "readers": shown, "ruling": "" if section == SECTION_BLIND else ruling } )
    return out


def render_page( items, title ):
    """
    Build the one-file page.

    Requires:
        - items is page_items' result; title is non-empty text

    Ensures:
        - returns the HTML with the items embedded and no reference to any outside script, style, font or address
        - the page id is rick_page.page_id of the item keys

    Raises:
        - LabellingError BAD_ITEM for no items or a blank title
    """
    return rp.fill_page( TEMPLATE_RELATIVE, items, title, [ item[ "key" ] for item in items ],
                         { "__CHOICES_JSON__": rp.embed_json( list( CHOICES ) ) } )


def blind_share( pair_ids, seed, share=SHARE, kept=(), population=None ):
    """
    Put an earlier page's blind ids together with a new draw.

    Requires:
        - pair_ids are the pairs this page may show; kept are the blind ids of an earlier draw
        - population is None, or the ids the new draw is made from

    Ensures:
        - returns ( draw, blind_ids ): draw is draw_blind over the pair ids of the population, all pair ids when it is None
        - blind_ids are the drawn ids and the kept ids that are among pair_ids, sorted, with no id twice
    """
    among = list( pair_ids ) if population is None else [ i for i in pair_ids if i in set( population ) ]
    draw  = draw_blind( among, seed, share )
    return draw, sorted( set( draw[ "ids" ] ) | ( set( kept ) & set( pair_ids ) ) )


def main( argv=None ):
    """
    Build Rick's page from the reader files.

    Requires:
        - argv holds --answers, --forecasts, --labels name=file twice, --seed and --out, with optional --title, --share and --ruling (text shown beside every dispute)
        - optional --stance keeps only the yes/no pairs answered with it, for both sections
        - optional --kept-draw is an earlier page's receipt, whose draw.ids stay blind; --draw-from is a JSON Lines file whose pair ids the new draw is made from

    Ensures:
        - writes the page to --out and its receipt to <out>.receipt.json: the draw, the blind and disputed ids, the stance, the page id and the sha256 of every input and of the page
        - prints the receipt and returns 0
        - returns 2, writing nothing, for a file that cannot be read, labels that do not fit the pairs, other than two readers, or an output that exists
    """
    ap = argparse.ArgumentParser( description="Build Rick's page for the forecast-pair truth labels." )
    ap.add_argument( "--answers", required=True )
    ap.add_argument( "--forecasts", required=True )
    ap.add_argument( "--labels", action="append", required=True, metavar="NAME=FILE" )
    ap.add_argument( "--seed", required=True )
    ap.add_argument( "--share", type=float, default=SHARE )
    ap.add_argument( "--out", required=True )
    ap.add_argument( "--ruling", default="" )
    ap.add_argument( "--stance", choices=( "yes", "no", "neither" ) )
    ap.add_argument( "--kept-draw" )
    ap.add_argument( "--draw-from" )
    ap.add_argument( "--title", default="Did the prediction get your answer right?" )
    args = ap.parse_args( argv )
    out, receipt_path = pathlib.Path( args.out ), pathlib.Path( args.out + ".receipt.json" )
    try:
        files = dict( spec.split( "=", 1 ) for spec in args.labels )
        if len( files ) != 2 or len( args.labels ) != 2: raise er.LabellingError( er.BAD_ITEM, "--labels names two different readers" )
        pairs   = read_pairs( args.answers, args.forecasts )
        readers = { name: read_reader( path, pairs ) for name, path in files.items() }
        shown   = [ i for i, pair in pairs.items() if args.stance is None or stance_of( pair ) == args.stance ]
        kept    = json.loads( pathlib.Path( args.kept_draw ).read_text( encoding="utf-8" ) )[ "draw" ][ "ids" ] if args.kept_draw else []
        among   = [ row[ "pair_id" ] for row in jsonl_file.read_jsonl( args.draw_from ) ] if args.draw_from else None
        draw, blind = blind_share( shown, args.seed, args.share, kept, among )
        differ  = [ i for i in disputed_ids( *readers.values() ) if i in set( shown ) ]
        items   = page_items( pairs, blind, differ, readers, args.ruling )
        html    = render_page( items, args.title )
        inputs  = { name: file_sha256( path )
                    for name, path in [ ( "answers", args.answers ), ( "forecasts", args.forecasts ), *files.items(),
                                        ( "kept_draw", args.kept_draw ), ( "draw_from", args.draw_from ) ] if path }
    except ( OSError, ValueError, KeyError, TypeError, er.LabellingError ) as error:
        return er.fail( f"cannot build the page: {error!r}", 2 )
    if out.exists() or receipt_path.exists(): return er.fail( f"refused: {out} or its receipt exists, and a page is never overwritten", 2 )
    receipt = { "draw": draw, "blind_ids": blind, "stance": args.stance, "disputed_ids": differ, "ruling": args.ruling, "items": len( items ), "page_id": rp.page_id( [ item[ "key" ] for item in items ] ),
                "inputs_sha256": inputs, "page_sha256": hashlib.sha256( html.encode( "utf-8" ) ).hexdigest() }
    out.write_text( html, encoding="utf-8" )
    receipt_path.write_text( json.dumps( receipt, indent=1, sort_keys=True ) + "\n", encoding="utf-8" )
    print( json.dumps( receipt, indent=1, sort_keys=True ) )
    return 0


if __name__ == "__main__":
    sys.exit( main() )
