"""
The answer sheet's command line: review, add entries, freeze and qualify.

The module is run as cosa.agents.answer_sheet with one of six commands. Each takes --folder.

    review   [--run ID]
    add      --entry entry.json
    cut      --model ID
    validate --model ID --cases cases.jsonl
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
from cosa.agents.answer_sheet.qualify import validate
from cosa.agents.answer_sheet.register import load_register, record_boundary, record_outcome
from cosa.agents.answer_sheet.sheet import append_entry, new_entry
from cosa.utils.jsonl_file import read_jsonl


def _parser():
    """Return the parser for the six commands."""
    parser   = argparse.ArgumentParser( prog="python -m cosa.agents.answer_sheet" )
    commands = parser.add_subparsers( dest="command", required=True )
    options  = { "review": ( "--run", ), "add": ( "--entry", ), "cut": ( "--model", ), "validate": ( "--model", "--cases" ),
                 "outcome": ( "--run", "--outcome" ), "boundary": ( "--note", "--commit" ) }
    for name, flags in options.items():
        command = commands.add_parser( name )
        command.add_argument( "--folder", required=True )
        for flag in flags: command.add_argument( flag, required=name != "review" )
    return parser


def review_text( rows ):
    """
    Return the morning review: each question answered without Rick, and a count of the rest.

    Requires:
        - rows are register rows
    """
    asks  = [ row for row in rows if row[ "type" ] == "ask" ]
    auto  = [ row for row in asks if row[ "by" ] != "rick" ]
    lines = [ f"{len( asks )} questions: {len( auto )} answered without Rick, {len( asks ) - len( auto )} sent to him." ]
    for row in auto:
        lines.append( "" )
        lines.append( f"{row[ 'ask_id' ]}  run {row[ 'run_id' ]}  by {row[ 'by' ]}  entries {', '.join( row[ 'entry_ids' ] ) or 'none'}" )
        for question in row[ "ask" ][ "questions" ]:
            lines.append( f"  Q: {question[ 'question' ]}" )
            if question[ "options" ]: lines.append( f"     options: {' | '.join( option[ 'label' ] for option in question[ 'options' ] )}" )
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
