"""
The answer sheet's command line: review, add entries, freeze and qualify.

The module is run as cosa.agents.answer_sheet with one of seven commands. Each takes --folder.

    review   [--run ID]
    add      --entry entry.json
    cut      --model ID
    validate --model ID --cases cases.jsonl

    validate-guard --model ID --cases cases.jsonl

    outcome  --run ID --outcome TEXT
    boundary --note TEXT --commit SHA

An entry file holds the arguments of sheet.new_entry. Its verdict_ref names where Rick gave
the verdict, so nothing reaches the sheet without one.
"""

import argparse
import datetime
import json
import sys

from cosa.agents.answer_sheet.boundary import write_boundary
from cosa.agents.answer_sheet.freeze import cut
from cosa.agents.answer_sheet.judge import judge_identity
from cosa.agents.answer_sheet.qualify import validate, validate_guard
from cosa.agents.answer_sheet.register import load_register, record_boundary, record_outcome
from cosa.agents.answer_sheet.sheet import append_entry, new_entry
from cosa.utils.jsonl_file import read_jsonl


def _parser():
    """Return the parser for the seven commands."""
    parser   = argparse.ArgumentParser( prog="python -m cosa.agents.answer_sheet" )
    commands = parser.add_subparsers( dest="command", required=True )
    options  = { "review": ( "--run", ), "add": ( "--entry", ), "cut": ( "--model", ), "validate": ( "--model", "--cases" ),
                 "validate-guard": ( "--model", "--cases" ),
                 "outcome": ( "--run", "--outcome" ), "boundary": ( "--note", "--commit" ) }
    for name, flags in options.items():
        command = commands.add_parser( name )
        command.add_argument( "--folder", required=True )
        for flag in flags: command.add_argument( flag, required=name != "review" )
    return parser


REVIEW_SECTIONS = ( ( "no_default",     "Flagged: the seat was told to take the most conservative option" ),
                    ( "recommendation", "Recommendation taken" ),
                    ( "refused",        "Refused: push, delete or spend" ),
                    ( "rick",           "Sent to you as a card" ),
                    ( "sheet",          "Answered from the sheet" ) )


def review_text( rows ):
    """
    Return the morning review: every question a run asked, the flagged ones first.

    Requires:
        - rows are register rows

    Ensures:
        - each question shows its title, options with descriptions, abstract and the reply given
    """
    asks  = [ row for row in rows if row[ "type" ] == "ask" ]
    lines = [ f"{len( asks )} questions. Approve each reply, or add the answer you want with the add command." ]
    for source, heading in REVIEW_SECTIONS:
        group = [ row for row in asks if row[ "by" ] == source ]
        if not group: continue
        lines += [ "", f"## {heading} ({len( group )})" ]
        for row in group:
            lines.append( "" )
            lines.append( f"{row[ 'ask_id' ]}  run {row[ 'run_id' ]}  entries {', '.join( row[ 'entry_ids' ] ) or 'none'}  {row[ 'reason' ]}" )
            ask = row[ "ask" ]
            if ask is not None:
                if ask[ "title" ]: lines.append( f"  {ask[ 'title' ]}" )
                for question in ask[ "questions" ]:
                    lines.append( f"  Q: {question[ 'question' ]}" )
                    for option in question[ "options" ]:
                        lines.append( f"     - {option[ 'label' ]}" + ( f": {option[ 'description' ]}" if option[ "description" ] else "" ) )
                if ask[ "abstract" ]: lines.append( f"     {ask[ 'abstract' ]}" )
            lines.append( f"  A: {json.dumps( row[ 'answer' ], ensure_ascii=False )}" )
    return "\n".join( lines )


def main( argv=None ):
    """
    Run one command and print what it did.

    Ensures:
        - returns 0 on success
        - returns 1 when a rule of the package refuses the command, printing why
    """
    args = _parser().parse_args( argv )
    now  = datetime.datetime.now().astimezone().isoformat()
    try:
        if args.command == "review":
            print( review_text( load_register( args.folder, args.run ) ) )
        elif args.command == "add":
            with open( args.entry, encoding="utf-8" ) as handle: fields = json.load( handle )
            stored = append_entry( args.folder, new_entry( **fields ), now )
            write_boundary( args.folder )
            print( f"added {stored[ 'entry_id' ]}" )
        elif args.command == "cut":
            record = cut( args.folder, judge_identity( args.model ), now )
            write_boundary( args.folder )
            print( f"cut {record[ 'name' ]} {record[ 'hash' ]}" )
        elif args.command == "validate":
            record = validate( args.folder, read_jsonl( args.cases ), args.model, now )
            print( json.dumps( record, indent=2 ) )
        elif args.command == "validate-guard":
            record = validate_guard( args.folder, read_jsonl( args.cases ), args.model, now )
            print( json.dumps( record, indent=2 ) )
        elif args.command == "outcome":
            record_outcome( args.folder, args.run, args.outcome, now )
            print( "recorded" )
        else:
            record_boundary( args.folder, args.note, args.commit, now )
            print( "recorded" )
    except ( ValueError, TypeError, OSError ) as e:
        print( f"refused: {e}", file=sys.stderr )
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover  # process entry; main() is tested directly
    sys.exit( main() )
