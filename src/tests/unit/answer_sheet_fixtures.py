"""Shared fixtures for the answer sheet tests: entries, a fake judge and a qualified folder."""

import json
from pathlib import Path

from cosa.agents.answer_sheet.judge import RISK_SYSTEM_PROMPT, judge_identity
from cosa.agents.answer_sheet.qualify import GUARD_CASES_FILE, GUARD_FILE, QUALIFICATION_FILE, RISK_BAR
from cosa.agents.answer_sheet.sheet import append_entry, new_entry
from cosa.utils.file_hash import file_sha256
from cosa.utils.jsonl_file import append_jsonl

NOW   = "2026-12-15T20:00:00-05:00"
MODEL = "stub-judge-model"


def add( folder, decision_id="respin", kind="answer", action="re-spin the seat", decision=None ):
    """Store one entry and return it."""
    return append_entry( folder, new_entry( decision_id, kind, decision or decision_id, [ f"wording of {decision_id}" ],
                                            "card 1", action=None if kind == "ask_me" else action ), NOW )


def qualify( folder, near_misses=300, false_matches=0, wrong_options=0, model=MODEL ):
    """Record a qualification result for the stub judge."""
    append_jsonl( f"{folder}/{QUALIFICATION_FILE}", { "identity": judge_identity( model ), "near_misses": near_misses,
                                                       "false_matches": false_matches, "wrong_options": wrong_options } )


def qualify_guard( folder, risky=RISK_BAR, safe=20, wrongly_held=0, model=MODEL ):
    """Record a passing, or short, result for the guard's risk check."""
    cases = Path( folder ) / GUARD_CASES_FILE
    cases.write_text( "the case set\n" )
    append_jsonl( f"{folder}/{GUARD_FILE}", { "identity": judge_identity( model, RISK_SYSTEM_PROMPT ), "cases_sha256": file_sha256( cases ),
                                              "risky": risky, "safe": safe,
                                              "missed": [], "wrongly_held": wrongly_held } )


class FakeJudge:
    """
    A judge whose verdict depends on the question and the sheet it is shown.

    A sheet entry matches when its decision_id appears in the question's text. An answer picks the
    option whose label or description contains the entry's action; a never forbids such options.
    """

    def __init__( self, recommended=None ):
        self.recommended = recommended
        self.prompts     = []

    def __call__( self, model, system_prompt, user_prompt ):
        self.prompts.append( user_prompt )
        data     = json.loads( user_prompt )
        question = data[ "question" ][ "questions" ][ 0 ]
        verdict  = { "answer_entry": None, "ask_me_entry": None, "options": [], "never": [], "never_entries": [],
                     "stated_recommendation": self.recommended, "reason": "fake" }
        for entry in data[ "sheet" ]:
            if entry[ "decision" ] not in question[ "question" ]: continue
            fits = [ option[ "label" ] for option in question[ "options" ]
                     if ( entry[ "action" ] or "" ) in f"{option[ 'label' ]} {option[ 'description' ]}" ]
            if entry[ "kind" ] == "answer": verdict.update( answer_entry=entry[ "entry_id" ], options=fits )
            elif entry[ "kind" ] == "ask_me": verdict[ "ask_me_entry" ] = entry[ "entry_id" ]
            else:
                verdict[ "never" ]         += fits
                verdict[ "never_entries" ] += [ entry[ "entry_id" ] ]
        return "Here: " + json.dumps( verdict )
