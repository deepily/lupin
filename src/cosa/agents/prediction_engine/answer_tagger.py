"""
The split answer judge: a model tags a bare yes, and code decides whether it is a miss.

Rick's ruling of 2 Dec 2026, "Split the job". For a
bare yes, which is stance yes with no answer text, the model reports two tags. The first is what the
forecast adds: none, a condition, or something other. The second, for a condition only, is whether
it changes the work. Code then applies Rick's rule of 1 Dec: a condition is a miss only if it
changes the work. Every other pair, and a bare yes tagged other, goes to answer_judge unchanged.

Rick chose the hybrid on 2 Dec 2026, and it is the default mode. There a bare yes tagged none passes
and every other pair goes to answer_judge, conditions included. The full split stays selectable as
mode split, so it can be run again.

The design is io/judge-split-bcaf9569/design.md in the seat tree that wrote it.
"""

import hashlib
import inspect
import json

from claude_agent_sdk import query as sdk_query

import cosa.utils.util as cu
from cosa.agents.prediction_engine import answer_judge
from cosa.repo.doc_lint import model_transport
from cosa.utils.file_hash import file_sha256

RUBRIC_PATH     = "/src/conf/prompts/answer-tagger-rubric.txt"
ADDS            = ( "none", "condition", "other" )
CHANGES_WORK    = ( "yes", "no" )
TAGGER_FIELDS   = ( "tagger_rubric_sha256", "tagger_prompt_sha256", "split_mode" )
MODES           = ( "hybrid", "split" )
DEFAULT_MODE    = "hybrid"
ROUTE_TAGGER    = "tagger"
ROUTE_JUDGE     = "judge"


def build_user_prompt( predicted_text, asked, suffix ):
    """
    Put the question and the forecast inside tags that no text can close.

    Requires:
        - predicted_text and asked are strings or None; suffix occurs in neither

    Ensures:
        - a None or blank text is shown as answer_judge.NO_TEXT
        - returns the asked block, then the predicted block; there is no actual block, because a bare yes has no text
    """
    blocks = ( ( "asked", asked ), ( "predicted", predicted_text ) )
    return "\n".join( model_transport.wrap( label, suffix, text if ( text or "" ).strip() else answer_judge.NO_TEXT ) for label, text in blocks )


def parse_tags( reply, predicted_text ):
    """
    Read the two tags from a tagger reply.

    Requires:
        - reply is the model's text; predicted_text is the forecast it was shown

    Ensures:
        - returns { adds, condition, changes_work }
        - adds is none, condition or other; changes_work is yes or no when adds is condition, else None
        - condition is the quoted words when adds is condition, else None; the words occur in predicted_text,
          ignoring case and spacing
        - a code fence or words around the one JSON object are ignored

    Raises:
        - answer_judge.JudgeReplyError when the reply holds no readable object, a value is outside its set, or a
          field is filled or empty against the value of adds
    """
    try:
        data = json.loads( reply[ reply.find( "{" ) : reply.rfind( "}" ) + 1 ] )
    except json.JSONDecodeError as error:
        raise answer_judge.JudgeReplyError( f"the reply holds no JSON object: {error}", reply ) from error
    adds, condition, changes = data.get( "adds" ), data.get( "condition" ), data.get( "changes_work" )
    if adds not in ADDS: raise answer_judge.JudgeReplyError( f"unknown adds {adds!r}", reply )
    if adds != "condition":
        if condition is not None or changes is not None: raise answer_judge.JudgeReplyError( f"adds {adds!r} takes no condition and no changes_work", reply )
        return { "adds": adds, "condition": None, "changes_work": None }
    if changes not in CHANGES_WORK: raise answer_judge.JudgeReplyError( f"a condition needs changes_work yes or no, not {changes!r}", reply )
    plain = answer_judge._plain
    if not isinstance( condition, str ) or not plain( condition ) or plain( condition ) not in plain( predicted_text or "" ):
        raise answer_judge.JudgeReplyError( "the condition does not quote the forecast", reply )
    return { "adds": adds, "condition": condition, "changes_work": changes }


def is_bare_yes( actual_text, stance ):
    """
    Say whether a pair takes the tagger: a yes with no answer text.

    Requires:
        - actual_text is a string or None; stance is "yes", "no", "neither" or None

    Ensures:
        - returns True only when stance is "yes" and actual_text is empty or blank
    """
    return stance == "yes" and not ( actual_text or "" ).strip()


def material_of( tags ):
    """
    Apply Rick's rule of 1 Dec 2026 to the two tags.

    Requires:
        - tags is parse_tags' dict

    Ensures:
        - returns False for adds none, and for a condition that does not change the work
        - returns True for a condition that changes the work
        - returns None for adds other: the tags do not decide it, so answer_judge must
    """
    if tags[ "adds" ] == "none": return False
    if tags[ "adds" ] == "condition": return tags[ "changes_work" ] == "yes"
    return None


def hybrid_material_of( tags ):
    """
    Apply Rick's hybrid of 2 Dec 2026 to the tags: only adds none is decided here.

    Requires:
        - tags is parse_tags' dict

    Ensures:
        - returns False for adds none
        - returns None for a condition or other, so answer_judge decides
    """
    return False if tags[ "adds" ] == "none" else None


def split_identity( model=None, rubric_path=None, judge_rubric_path=None, mode=DEFAULT_MODE ):
    """
    Name the split judge by everything that shapes its verdict.

    Requires:
        - model is a model id, or None for answer_judge.judge_model(); each path is None for the committed file
        - mode is "hybrid" or "split"

    Ensures:
        - returns answer_judge.judge_identity's three fields plus TAGGER_FIELDS; split_mode is mode
        - tagger_rubric_sha256 is the sha256 of the tagger rubric file's bytes
        - tagger_prompt_sha256 changes when the tagger rubric, its prompt builder, its reader, the route, the
          rules or a tag list changes

    Raises:
        - ValueError for any other mode
    """
    if mode not in MODES: raise ValueError( f"unknown split mode {mode!r}; one of {MODES}" )
    model  = model or answer_judge.judge_model()
    path   = rubric_path or cu.get_project_root() + RUBRIC_PATH
    shaped = ( build_user_prompt, parse_tags, is_bare_yes, material_of, hybrid_material_of, model_transport.wrap, answer_judge._plain )
    words  = repr( ( answer_judge.NO_TEXT, ADDS, CHANGES_WORK ) )
    parts  = [ model_transport.CALL_PROFILE, cu.get_file_as_string( path ), words ] + [ inspect.getsource( f ) for f in shaped ]
    return dict( answer_judge.judge_identity( model, judge_rubric_path ),
                 tagger_rubric_sha256 = file_sha256( path ),
                 tagger_prompt_sha256 = hashlib.sha256( "\0".join( parts ).encode( "utf-8" ) ).hexdigest(),
                 split_mode           = mode )


def make_split_judge( model=None, complete=model_transport.complete_sync, query_fn=None, rubric_path=None, judge_rubric_path=None, expected_identity=None,
                      mode=DEFAULT_MODE ):
    """
    Build the split judge( predicted_text, actual_text, asked, stance=None ).

    Requires:
        - the arguments are as answer_judge.make_judge takes them; rubric_path names the tagger rubric and
          judge_rubric_path the judge's, each None for the committed file
        - mode is "hybrid" or "split": hybrid decides with hybrid_material_of, split with material_of

    Ensures:
        - a pair that is not a bare yes is judged by answer_judge alone: its verdict plus route judge and the
          three tags None
        - a bare yes is tagged first. When the mode's rule decides it, the verdict has no actual atoms,
          keeps_every_restriction True, invents_nothing the negation of material, and route tagger
        - a bare yes the rule leaves undecided goes on to answer_judge, and its verdict carries the tags with route judge
        - every verdict carries this split identity, and tagger_reply (None when the tagger was not asked)

    Raises:
        - ValueError for any other mode
        - answer_judge.JudgeHashMismatch when expected_identity differs from this judge's identity
        - the judge raises answer_judge.JudgeReplyError for an unreadable reply, and whatever complete raises
    """
    model    = model or answer_judge.judge_model()
    path     = rubric_path or cu.get_project_root() + RUBRIC_PATH
    rubric   = cu.get_file_as_string( path )
    identity = split_identity( model, path, judge_rubric_path, mode )
    rule     = material_of if mode == "split" else hybrid_material_of
    if expected_identity is not None: answer_judge.check_identity( expected_identity, identity )
    judge    = answer_judge.make_judge( model, complete=complete, query_fn=query_fn, rubric_path=judge_rubric_path )
    send     = sdk_query if query_fn is None else query_fn

    def ask_judge( predicted_text, actual_text, asked, tags, tagger_reply ):
        """Ask answer_judge and stamp its verdict with the split identity and the tags."""
        verdict = judge( predicted_text, actual_text, asked )
        verdict.update( identity=identity, route=ROUTE_JUDGE, tagger_reply=tagger_reply, **tags )
        return verdict

    def split_judge( predicted_text, actual_text, asked, stance=None ):
        """Tag a bare yes and decide it by the rule, or hand the pair to answer_judge."""
        untagged = { "adds": None, "condition": None, "changes_work": None }
        if not is_bare_yes( actual_text, stance ): return ask_judge( predicted_text, actual_text, asked, untagged, None )
        predicted = predicted_text or ""
        question  = asked or ""
        suffix    = model_transport.new_suffix( predicted, question )
        reply     = complete( model, rubric, build_user_prompt( predicted, question, suffix ), query_fn=send )
        tags      = parse_tags( reply, predicted )
        material  = rule( tags )
        if material is None: return ask_judge( predicted_text, actual_text, asked, tags, reply )
        return dict( tags, keeps_every_restriction=True, invents_nothing=not material, actual_atoms=[], predicted_atoms=[],
                     raw_reply=None, request_settings=None, identity=identity, route=ROUTE_TAGGER, tagger_reply=reply )

    return split_judge


def quick_smoke_test():
    """Read two hand-written tagger replies and apply the rule, with no model call."""
    cu.print_banner( "Answer Tagger Smoke Test", prepend_nl=True )
    hedge = parse_tags( '{"adds": "condition", "condition": "once the memento is on disk", "changes_work": "no"}', "Yes, once the memento is on disk" )
    wait  = parse_tags( '{"adds": "condition", "condition": "after the review", "changes_work": "yes"}', "Only after the review" )
    print( f"✓ hedge about what happens anyway: material={material_of( hedge )}" )
    print( f"✓ wait the seat would not otherwise do: material={material_of( wait )}" )
    print( f"✓ bare yes routes to the tagger: {is_bare_yes( '', 'yes' )}; answer text does not: {is_bare_yes( 'weekdays only', 'yes' )}" )


if __name__ == "__main__":
    quick_smoke_test()
