"""
Test Suite background job for queue-based execution.

Runs integration and/or E2E test suites as scheduled AgenticJobs within
the CJ Flow queue system. Delegates to existing shell scripts via
subprocess.Popen for cancellation support.

Example:
    job = TestSuiteJob(
        test_types = [ "integration", "e2e" ],
        user_id    = "user123",
        user_email = "user@example.com",
        session_id = "wise-penguin",
        dry_run    = True
    )
    result = job.do_all()  # Runs test suites and returns summary
"""

import asyncio
import json
import os
import queue
import re
import subprocess
import threading
import time
import traceback as tb_mod
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Optional, List, Dict
from zoneinfo import ZoneInfo

from cosa.rest import suite_run_token
from cosa.agents.agentic_job_base import AgenticJobBase
from cosa.agents.test_suite import demo_recording
from cosa.rest.job_state import JobState
from cosa.rest.pytest_args_policy import validate_pytest_args, validate_timeout_against_suite_budget
import cosa.utils.util as cu
from cosa.utils.process_group import stop_process_group
from cosa.utils.container_env import running_in_container
from cosa.utils.edt_timestamp import format_outreach_ts


# Valid suite types and their script paths (relative to project root)
SUITE_SCRIPTS = {
    "unit"         : "src/tests/run-unit-tests.sh",
    "typescript"   : "src/tests/run-typescript-tests.sh",   # TS suite under c8 at an enforced 100% threshold (row 36e479ed)
    "smoke"        : "src/tests/run-smoke-tests.sh",
    "docker_smoke" : "src/tests/run-docker-smoke-gate.sh",   # the three docker smoke files on the host; a skip is a failure. Host only, like unit.
    "smoke_direct" : "src/tests/run-smoke-direct.sh",
    "pytest_direct": "src/tests/run-pytest-direct.sh",    # Arbitrary pytest file (doc 16 follow-up)
    "websocket"    : "src/scripts/run-websocket-smoke-tests.sh",
    "integration"  : "src/tests/run-integration-tests.sh",
    "e2e"          : "src/scripts/run-e2e-ui-tests.sh",
    "e2e_a"        : "src/scripts/run-e2e-ui-tests-half-a.sh",   # half A of e2e (row 2818dad7); the files are in src/tests/e2e_ui/partition/half-a.txt
    "e2e_b"        : "src/scripts/run-e2e-ui-tests-half-b.sh",   # half B of e2e (row 2818dad7); the files are in src/tests/e2e_ui/partition/half-b.txt
    "all"          : "src/tests/run-all-tests.sh",
    "presentation"   : "src/tests/run-presentation-regression.sh",
    "cosa"           : "src/tests/run-cosa-tests.sh",   # in-tree CoSA test tree (row c9d3ddcb); joined the merge pyramid 2026-08-13 (row d83d025b)
    "typecheck"      : "src/tests/run-typecheck-gate.sh", # the three tsc projects as a BLOCKING merge gate (row 7bc67019, Rick 2026-09-09 02:35 UTC: "Yes, blocking gate", answered on a direct ask, default_used: false). Runs FIRST in ALL_SUITE_COMPONENTS: it is ~3s of static analysis (MEASURED 3.00s wall, 2026-09-09), so a type-red branch fails in seconds instead of after the ~25min TypeScript tier.
    "stylelint"      : "src/tests/run-stylelint-gate.sh", # every git-tracked .css file as a BLOCKING merge gate (row d3d4a18c, Rick's ruling 2026-09-18 21:06). Runs SECOND, right after typecheck: MEASURED 1.5s wall for 32 files (2026-09-18), static like typecheck, so a style-red branch also fails in seconds. Its summary counts FILES, not tests.
    "doclint"        : "src/tests/run-doclint-gate.sh", # every swept-scope Python file's docstrings as a blocking merge gate (row 2c48c717, Rick's ruling). Runs third, after the two other static gates: measured 4.6s wall for 862 files. Its second step is the metrics dashboard check. Its summary counts the swept files plus one for that check, and its "Errors:" line counts findings plus the lines that check printed.
    "reuse"          : "src/tests/run-reuse-gate.sh",   # the outcome lines a branch adds, judged against the call log, as a blocking merge gate (Plan 3 step C3, ruling 12). Runs fourth, after the three other static gates, and makes no model call. Its summary counts checks: one for the scan, one per outcome line, one per new definition in a symbol index diff. With `reuse review gating` false it reports and passes.
    "coverage"       : "src/tests/run-coverage-gate.sh", # the Python coverage gate (row e2099400, 2026-08-29). Until it existed, pyproject's fail_under was invoked by NOTHING — no addopts, no runner, no injection here — so the 100% mandate had teeth on the TypeScript side only. Runs AFTER unit+cosa have appended to one data file; pass --run-tiers to make it run them itself.
                                                        # 🔴 EXIT-CODE CONTRACT, documented at this call site rather than only where it is
                                                        # raised (row 73ebccb1, Mr. Radio's ruling 2026-09-05): a code is a contract, a
                                                        # message drifts. This job stores `exit_code` verbatim and interprets none of it,
                                                        # so whatever reads the record needs the meanings:
                                                        #   0 measured · 1 floor/frame BREACH · 2 INCONCLUSIVE (a tier did not run — no
                                                        #   number is owed) · 3 no interpreter · 4 REFUSED, the tree MOVED mid-run ·
                                                        #   6 refused/contended.
                                                        # Only 1 means coverage is too low. 2/3/4/6 all mean "no trustworthy number was
                                                        # produced", which is a different response from "write more tests".
    "v2_eval"        : "src/tests/run-v2-eval.sh",     # CJ Flow v2 paired eval (row 7e2125a7 D6). NOT in ALL_SUITE_COMPONENTS — ~105 min on the metered LLM path; see the runner's header
}

# Test types that accept a file path as the first positional pytest arg
# (the shell script delegates to "$@" rather than running a fixed suite).
# Frontend mirrors this in notifications.js FILE_DRIVEN_TEST_TYPES.
FILE_DRIVEN_TEST_TYPES = frozenset( { "smoke_direct", "pytest_direct" } )

# Suites whose runner is pytest (or pytest-compatible) and therefore accepts
# --junit-xml. The websocket suite's backing script is a custom async
# orchestrator (smoke_test_runner.py), NOT pytest, and will error at arg-parse
# if --junit-xml is appended — so we must skip the injection for it. Other
# non-pytest suites can be added here as the project grows.
SUITES_SUPPORTING_JUNIT_XML = frozenset( {
    "unit", "smoke", "smoke_direct", "pytest_direct",
    "integration", "e2e", "e2e_a", "e2e_b", "all", "cosa",
} )
# NOTE (row e2099400): "coverage" is deliberately NOT here. run-coverage-gate.sh is a
# report-and-check wrapper, not a pytest run — an injected --junit-xml would reach
# `coverage report` as an unknown option. It prints no counts either, so _run_suite
# counts it from the gate's exit code.
# NOTE (row 7e2125a7 D6): "v2_eval" is deliberately NOT here either. run-v2-eval.sh
# wraps a plain python script, not pytest — an injected --junit-xml would reach
# v2_eval.py's argparse as an unknown flag and kill the run at second one. It reports
# through _parse_non_pytest_stdout, the same treatment as websocket and presentation.
# NOTE (bug 89bfcc8f): "presentation" is deliberately NOT here. Its backing
# script (run-presentation-regression.sh) is a MULTI-TIER orchestrator, not a
# single pytest run — it ignores an injected --junit-xml, so the file is never
# produced and _parse_junit_xml raised FileNotFoundError, mis-reporting a run as
# 0/0/0/0. Presentation is parsed from its stdout tier summary instead (see
# _parse_non_pytest_stdout), the same treatment as the websocket runner.

# Per-suite max execution timeout (seconds). Process is killed if exceeded.
# Values based on observed worst-case runtimes + 2x buffer. Tunable.
SUITE_TIMEOUTS_SECONDS = {
    "typescript"   : 1500,   # 25 min. ⚠️ CORRECTED 2026-08-24: this used to read "8m19s ... WITHOUT c8;
                             # c8 adds overhead, so ~2.5x margin over the uninstrumented run". That run WAS under
                             # c8 — run-typescript-tests.sh reports its coverage percentages, which only a c8
                             # run produces. The two files described the same 07-21 run in contradictory terms and
                             # the margin arithmetic here rested on the wrong half.
                             # MEASURED 2026-08-24 (row 92e94cb7): c8 costs ~60% wall clock — 117 files ran 18s
                             # bare vs 29s under c8. The budget still holds comfortably, but note WHY it is not
                             # 29s for the suite: ONE file, audio_transport.test.ts, PASSES in 452s and owns
                             # essentially the entire wall clock. Fix that file and this budget could drop by an
                             # order of magnitude. Provenance: the typescript-suite-memory-measured doc, removed by 8420e8b0a; recover it from 8420e8b0a^
    "unit"         : 1800,   # 30 min. ⚠️ RAISED 300 -> 1800 on 2026-08-29 (row e2099400). The 300s figure was set on 2026-06-12 against a ~6,745-test suite; the suite is 19,128 tests now and MEASURED 800.55s UNINSTRUMENTED on this box — i.e. the tier had been exceeding its own timeout by 2.67x with nothing to do with coverage. Under --cov it measured 936.17s (+18.6%). 1800 is ~1.9x over the instrumented figure. This was found while wiring the coverage gate, not by the gate: a suite killed at 300s reports a truncated run, and the budget had gone stale silently as the suite grew.
    "typecheck"    : 300,    #  5 min. MEASURED 3.00s wall for all three projects (2026-09-09, row 7bc67019) — a 100x margin, and deliberately not the 600s default: a static gate that has run for five minutes has hung, not slowed down, and the budget is the only thing that says so.
    "stylelint"    : 300,    #  5 min. MEASURED 1.5s wall for 32 files (2026-09-18, row d3d4a18c) — the typecheck gate's reasoning: a static gate that has run for five minutes has hung, and the budget is the only thing that says so.
    "docker_smoke" : 600,    # 10 min. The three files took about 90s together on a loaded host (28.4s rollback, 59.3s grants); a step that runs for ten minutes has hung.
    "doclint"      : 300,    #  5 min. Measured 4.6s wall for 862 files (row 2c48c717). The typecheck gate's reasoning applies: a static gate that has run for five minutes has hung.
    "reuse"        : 300,    #  5 min. A static gate over the lines one branch adds and a call log read; it takes seconds, and a run of five minutes has hung (Plan 3 step C3).
    "coverage"     : 2400,   # 40 min. As a pyramid STEP it is a report + a frame check, ~1 min; the budget covers the standalone --run-tiers form, which re-runs unit (936s) + cosa (301s) itself.
    "smoke"        : 3600,   # 60 min (bumped from 1800s on 2026-04-21: observed 2456s on ts-f55d172d — 160 tests + container_preflight adds overhead; ~1.46x margin over observed)
    "smoke_direct" : 1200,   # 20 min (longest: Phase D live ~10 min)
    "pytest_direct": 1200,   # 20 min (arbitrary pytest file — match smoke_direct budget)
    "websocket"    : 300,    #  5 min (~50 tests, server + WS)
    "integration"  : 30000,  # TEMP 2026-08-17 (row d8d019f6): 2000→30000 (~8.3h) for the full n=60 v2 paired CLOSING run — measured n=60 ≈ 4.8h (v1 ~6.7s/push + v2 ~22s/call), margin for the poweroff window. REVERT to 2000 at close. Prior: 33 min (bumped from 1200s on 2026-04-21: observed 1392s SWE-team dry-run — ~1.44x margin)
    "e2e"          : 5000,   # 83 min. RAISED 3000 -> 5000 on 2026-09-11 (row 1657a852). The 3000s figure was set
                             # 2026-06-12 against ~593 tests; the suite is 862 now and MEASURED 3038.1s — i.e. it had
                             # ALREADY outgrown its own budget, which is what killed ts-385c9862 at ~87% on 09-10.
                             # Measured as two halves through /api/v2/submit (ts-6979205f 1549.0s / 446 tests,
                             # ts-0dee4535 1491.1s / 416 tests) minus ONE copy of the ~2.0s per-run overhead, since
                             # each half pays it once (job wall clock minus JUnit testsuite@time, n=16, range 1.1-2.7s).
                             # 5000 is not a chosen multiplier. test_test_suite_runner_nits.py requires >= 1.4x
                             # observed, and the margin must hold for the WHOLE window, not only on the day it is set —
                             # a budget sized to exactly 1.4x today is under 1.4x tomorrow, and nobody looks again for
                             # ~91 days. Projected runtime at the 2026-12-10 re-measure is 3038.1 + 485 = 3523.2s, so
                             # the budget is 1.4 x 3523.2 = 4932.5s, rounded to 5000.
                             # ⚠️ 4500 (1.481x today) was the first proposal and it is NOT enough: it tolerates only
                             # 176.2s of growth before the margin drops under 1.4x, which is 33 days of a 90-day window,
                             # and by 12-10 it would be at 1.277x. 5000 is 1.646x today and 1.419x at 12-10.
                             # ⚠️ NOTHING IN THE TREE WOULD HAVE CAUGHT THAT. _OBSERVED_RUNTIMES_SECONDS is a static
                             # constant, so `budget >= 1.4 x observed` stays true all window however much the suite
                             # grows; the guard can only be tripped by lowering the budget or re-measuring observed.
                             # The margin decay is real and the guard is blind to it — which is the whole reason the
                             # re-measure date below is a commitment and not a note.
                             # Of the 3038.1s, 119.6s is five locator-timeout reds — the ONLY red class that costs real
                             # time (visual-snapshot reds run 4.4s, plain assertions 1.9s, i.e. about what a PASSING
                             # test costs). A timeout red costs THE WAIT THE TEST ITSELF CONFIGURED plus ~3.7s, not one
                             # flat price, so the five do not multiply out: 34.8 + 34.2 + 34.1 (three at Playwright's
                             # 30000ms default) + 9.5 (a 5000ms wait) + 7.0 (a 2000ms wait) = 119.6s. Corpus by
                             # configured wait: 30000ms n=87 median 33.7s · 15000ms n=2 · 5000ms n=5 · 2000ms n=1.
                             # Budget arithmetic below uses 33.7s, the 30000ms class, since that is what a NEW timeout
                             # red costs unless its author sets a shorter wait. Two such reds went GREEN on 09-11 when
                             # the overlay z-index fix (41b98de1) landed, worth ~68s.
                             # Headroom covers growth to a 2026-12-10 re-measure at 5.39 s/day — least squares over ten
                             # August full runs, NOT an endpoint slope. ⚠️ That rate is a defensible slope, not a claim
                             # the growth is linear: the same ten runs put 08-22 at 2311.2s BELOW 08-15's 2343.1s with
                             # fewer tests, so week-to-week noise is ~40s and any two-run slope can say almost anything.
                             # 90 days is not a round number either — it is the observed cadence: this budget and the
                             # guard's observed figure were both last set 2026-06-12, exactly 91 days before this run.
                             # SINCE 2026-09-14 (row 2818dad7) "e2e" is no longer a merge-pyramid component: the
                             # gate runs "e2e_a" + "e2e_b" below. This budget covers a deliberate whole-suite run.
    "e2e_a"        : 3300,   # 55 min, up from 2500 (Maya, approved by Mr. Radio, 11 November). The login-wait fix
                             # makes every fixture login wait out the 1000 ms redirect in login.html's success handler.
                             # Counted with pytest --setup-plan: half A has 436 fixture logins (371 logged_in_page + 65
                             # admin_page), half B 378 (352 + 26). Projected 2395 + 436 = 2831 s (A) and 2395 + 378 =
                             # 2773 s (B), at most 1.0 s per login, not timed on the VM. ts-7b0d15e8 was killed at 2500 s
                             # with 87% done. Half A (row 2818dad7): the halves were balanced on per-file JUnit time from the
    "e2e_b"        : 3300,   # 55 min, raised with half A (see above). Half B.  The 12 September full run: 1492.9s / 1492.5s of testcase time, before per-run
                             # overhead. Until each half is measured on :8000, observed uses the slower half of the
                             # 09-11 hand split (ts-6979205f, 1549.0s). 2500 is 1.61x that today. Scaling the 12-10
                             # projection above (3523.2s) by half gives 1761.6s, and 1.4x of that is 2466.2s,
                             # rounded up to 2500. The re-measure date above covers these figures too.
    "all"          : 3600,   # 60 min (sequential pyramid, ~25-35 min observed)
    "presentation"   : 1800,   # 30 min (render-only + Sonnet; +Opus/R2P with flags)
    "cosa"           : 900,    # 15 min (~8,800 tests; both-roots hand run was ~11 min for 21,721 on 2026-08-06 — ~1.5x margin)
    "v2_eval"        : 9000,   # 150 min. MEASURED from io/v2-flow/eval-2026-08-21-11-37-48: cold ~93 min + warm ~11 min = ~105 min serial,
                               # and that warm figure is the INLINE one — under `v2 executor = queued` with terminal waits the warm pass gets LONGER,
                               # not shorter, because it waits for work the inline run did synchronously. ~1.4x margin over the measured inline total,
                               # deliberately generous on that account. Provenance: src/rnd/v0.2.0/2026.08.26-v2-warm-replay-relabels-the-route.md §7.4
}
SUITE_TIMEOUT_DEFAULT_SECONDS = 600  # 10 min fallback for unknown types

# How long the poll loop may wait on stdout before re-checking its own timeout
# and cancellation flags (bug 8b93bcf5 defect 2). This is the UPPER BOUND on how
# late a kill can be, and it replaces an unbounded one: the loop used to block in
# readline() for as long as the child stayed quiet, which on the 2026-07-26 smoke
# tier was ~9 minutes past a 3600s budget. Half a second is far below any budget
# here and costs nothing — the wait is idle, not a spin.
STDOUT_POLL_INTERVAL_SECONDS = 0.5

# Upper bound on draining already-queued stdout after a kill. Bounded on purpose:
# the drain used to be process.stdout.read(), which blocks until every descriptor
# holding the pipe's write end closes — including a grandchild the kill never
# reached. Measured: a suite whose script ran `sleep 30` returned 30.0s after a
# 1s budget. The kill was punctual; the return was not.
STDOUT_DRAIN_BUDGET_SECONDS = 5.0

# When the caller asks for "all", expand into these component suites and run
# each as its own entry in self.suite_results. This preserves partial results
# when one suite times out or crashes (pre-fix behavior was a single
# monolithic "all" subprocess whose timeout vaporized every other suite's output).
# Order matches src/tests/run-all-tests.sh's sequential pyramid.
# "typescript" joined the pyramid 2026-07-21 (row 36e479ed) once Rick ratified
# the denominator exclusions on gate 07a5460d. Before that the TS suite was
# reachable by NOTHING — no runner, no test-type, no hook, no CI — so the
# 100%-lines/branches/functions TypeScript mandate in CLAUDE.md was enforced
# only by a human remembering to type a command. The exclusions (boot.ts /
# types.ts / index.ts, each with a dated reason) live in
# src/tests/run-typescript-tests.sh; that file is where the denominator is
# defined and audited, not here.
# "cosa" joined the pyramid 2026-08-13 (row d83d025b) once its 4 stale-twin reds
# were fixed. Before that the whole src/cosa/tests/** tree (~8,800 tests) had a
# runner (row c9d3ddcb) but no gate RAN it — a green merge did not exercise it,
# so its rot emitted nothing (the exact gap the gate-reachability census exists
# to catch). Placed right after "unit": both are fast, server-free pytest, so
# they fail early together. Keep this list identical (order included) to
# run-all-tests.sh's SUITES array — test_typescript_suite_gate.py asserts it.
# 🔴 "v2_eval" is registered in SUITE_SCRIPTS but is deliberately ABSENT from this list
# (row 7e2125a7 D6). It is individually submittable, never part of "all": it runs ~105
# minutes and spends real money on the metered firewalled LLM path, so putting it in the
# merge pyramid would attach an hour and a half of billed work to every merge. Same
# treatment as "presentation". Registration and gate-membership are separate decisions,
# and conflating them is how a suite ends up either unreachable or unaffordable.
# 🔴 "typecheck" IS FIRST ON PURPOSE (row 7bc67019, Rick's ruling 2026-09-09). It is ~3s of
# static analysis against the ~25min TypeScript tier, so ordering it first means a type-red
# branch fails in seconds rather than after the pyramid has spent half an hour proving the
# same thing more slowly. Ordering here is not cosmetic: this list runs in sequence.
# 🔴 "stylelint" IS SECOND (row d3d4a18c, Rick's ruling 2026-09-18 21:06), for typecheck's
# reason: 1.5s of static analysis (measured), so a style-red branch fails before any tier runs.
# Before it existed no gate ran stylelint, and 329 errors accumulated as "pre-existing".
# "doclint" is third (row 2c48c717, Rick's ruling), for the same reason: 4.6s of
# static analysis (measured), so a branch with a docstring lint finding in a swept file fails
# before any tier runs.
# "reuse" is fourth (Plan 3 step C3, ruling 12), for the same reason: it reads the outcome lines a branch
# adds and the call log, makes no model call, and takes seconds, so a branch with a refused outcome
# line fails before any tier runs.
# 🔴 E2E RUNS AS TWO HALVES, "e2e_a" THEN "e2e_b" (row 2818dad7, Rick's ruling on decision row
# 4103ea0f, 2026-09-14). The whole suite measured 3038.1s and grows ~5.39 s/day, and one timeout
# threw away every result in the run (09-10: 633 passed, none written to JUnit). As two entries here,
# each half gets its own timeout, junit and log, and a timeout loses one half. They run one after
# the other, not side by side — see run-e2e-ui-tests.sh's header for why they cannot overlap. "e2e"
# stays registered for a deliberate whole-suite run.
ALL_SUITE_COMPONENTS = [ "typecheck", "stylelint", "doclint", "reuse", "unit", "cosa", "coverage", "typescript", "smoke", "docker_smoke", "websocket", "integration", "e2e_a", "e2e_b" ]


# Suites a container does not offer: they run on the host. The unit tier ran inside the :8000 container
# until it hit its own time limit, and part of it needs what only the host has (the venv at
# /var/lupin/.venv, systemd-run, the Dart SDK). Rick took it off the container's menu on 2026-10-07.
# The reuse gate joined them after run ts-04537a36: it reads the call log under /projects-data, a host path the
# container does not mount, and refused with PermissionError there.
HOST_ONLY_SUITES = ( "unit", "reuse", "docker_smoke" )
# Where each host-only suite runs. The refusal names this command, so each suite has to have its own.
HOST_COMMANDS    = {
    "unit"         : "`pytest src/tests/unit/` (or `src/tests/run-unit-tests.sh`)",
    "reuse"        : "`src/tests/run-reuse-gate.sh`",
    "docker_smoke" : "`src/tests/run-docker-smoke-gate.sh`",
}
NOT_RUN_HERE     = "not run here, host tier"


def container_refusal( test_types: List[ str ] ) -> Optional[ str ]:
    """
    Say why a request naming a host-only suite is refused, or None.

    Requires:
        - test_types is the list of names as submitted, before "all" is expanded

    Ensures:
        - returns None unless this process runs in a container and a name is in HOST_ONLY_SUITES
        - the message names the host, the command that runs the suite there, and the suites offered here
        - the suite name all is not a host-only name: the job expands it without them
    """
    if not running_in_container(): return None
    asked = [ t for t in test_types if t in HOST_ONLY_SUITES ]
    if not asked: return None
    offered = ", ".join( s for s in SUITE_SCRIPTS if s not in HOST_ONLY_SUITES )
    how     = "; ".join( f"{t} with {HOST_COMMANDS[ t ]}" for t in asked )
    return ( f"the {', '.join( asked )} suite is not offered through this server's test container: it runs on the host, "
             f"{how}. Suites offered here: {offered}." )


def suites_left_out( test_types: List[ str ], in_container: bool ) -> Dict[ str, str ]:
    """
    Name the host-only suites that "all" leaves out in a container, with where they run.

    Ensures:
        - returns { suite: NOT_RUN_HERE } for each host-only suite when in_container and "all" is requested
          and the suite was not also named on its own, else an empty dict
    """
    if not in_container or "all" not in test_types: return {}
    return { s: NOT_RUN_HERE for s in HOST_ONLY_SUITES if s not in test_types }


def unknown_suite_names( test_types: List[ str ] ) -> List[ str ]:
    """
    Names in `test_types` that are not keys of SUITE_SCRIPTS, in first-seen order.

    Requires:
        - test_types is a list of strings (possibly empty)

    Ensures:
        - returns [] iff every name is a registered suite ("all" included)
        - never mutates the input; duplicates are reported once

    "e2e_ui" is the directory, not a suite. A submit naming it was accepted, took the monopolize slot on :8000,
    found no script and wrote a zero report. The door asks this before the job exists.
    """
    unknown = []
    for t in test_types:
        if t not in SUITE_SCRIPTS and t not in unknown:
            unknown.append( t )
    return unknown


def _expand_all( test_types: List[ str ], in_container: bool = False, components: Optional[ List[ str ] ] = None ) -> List[ str ]:
    """
    Expand "all" in `test_types` into ALL_SUITE_COMPONENTS, keeping order and deduping.

    Non-"all" entries pass through unchanged.

    Requires:
        - test_types is a list of strings (possibly empty)

    Ensures:
        - returns a new list; never mutates the input
        - "all" is replaced in place by ALL_SUITE_COMPONENTS, minus HOST_ONLY_SUITES when in_container
        - with components given, "all" is replaced by components instead, which is how a repo's merge gates expand
        - a host-only suite named on its own still runs, so a row persisted earlier keeps its meaning
        - duplicates (e.g. test_types=["all","unit"]) are removed, first wins
    """
    expanded = []
    seen     = set()
    for t in test_types:
        pyramid    = [ c for c in ALL_SUITE_COMPONENTS if not ( in_container and c in HOST_ONLY_SUITES ) ] if components is None else components
        candidates = pyramid if t == "all" else [ t ]
        for c in candidates:
            if c not in seen:
                seen.add( c )
                expanded.append( c )
    return expanded

class BetweenSuiteResetError( RuntimeError ):
    """
    The shared test database could not be reset between two suites.

    Raised so the sweep stops: the next suite would otherwise run on the earlier suite's rows
    and report on someone else's data.
    """


def tables_with_fk_into( metadata, listed ) -> List[ str ]:
    """
    Return the tables outside `listed` that hold a foreign key into a table in `listed`.

    Requires:
        - metadata is a SQLAlchemy MetaData; listed is an iterable of table names

    Ensures:
        - returns the sorted names of tables that Postgres refuses to leave out of a truncate of
          the listed tables
        - an empty list means the truncate set is closed under foreign keys
    """
    listed  = set( listed )
    missing = set()
    for table in metadata.tables.values():
        if table.name in listed: continue
        if any( fk.column.table.name in listed for fk in table.foreign_keys ): missing.add( table.name )
    return sorted( missing )


class _StdoutReaderCrash:
    """
    Queue marker meaning the stdout reader thread died, not end of output.

    `None` on the stdout queue means clean EOF. Without a second, distinct marker, a crashed reader posts the same
    `None` from its `finally`. The poll loop then reports the run as a clean success. The crashed tier's exit code
    becomes `process.returncode`, which is 0 for a child that already exited 0. That is a green for a run whose
    output was never read.

    Carries the traceback text because the exception is re-raised on the main thread, where the original thread's
    stack is otherwise unrecoverable.
    """

    def __init__( self, exc, tb ):
        self.exc = exc
        self.tb  = tb


# The :8000 per-repo job. A job whose repo is not lupin runs that repo's own
# gates, listed in `external repo <name> merge gates`, each through this one runner in a detached copy of the commit.
DEFAULT_REPO     = "lupin"
REPO_GATE_SCRIPT = "src/tests/run-repo-gate.sh"


def repo_suite_refusal( repo, test_types, gates ):
    """
    Say why a per-repo request cannot run, or None.

    Requires:
        - repo is not DEFAULT_REPO; test_types is the list as submitted; gates is the repo's list from code_health_settings.merge_gates

    Ensures:
        - returns None when every name is "all" or one of gates, and gates is not empty
        - otherwise returns a message naming the repo, the names refused and the gates the repo lists
    """
    if not gates: return f"{repo} lists no merge gates, so it has no per-repo gate job; set `external repo {repo} merge gates`"
    bad = [ t for t in test_types if t != "all" and t not in gates ]
    if bad: return f"{', '.join( bad )} is not a merge gate of {repo}. Its gates are {', '.join( gates )}, or all"
    return None


def repo_merge_gates( repo, config=None ):
    """
    Read a registered repo's merge gates for the per-repo job.

    Requires:
        - config has a ConfigurationManager `get` method, or is None to build the process's own

    Ensures:
        - returns code_health_settings.merge_gates for repo

    Raises:
        - ValueError naming `external repos` when repo is not registered
        - CodeHealthSettingError, a ValueError, naming the key for a bad value
    """
    from cosa.repo import code_health_settings as chs
    from cosa.repo.symindex import paths as sym_paths
    if config is None:
        from cosa.config.configuration_manager import ConfigurationManager
        config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    if repo not in sym_paths.registered_repo_names( config ): raise ValueError( f"{repo} is not a registered repo; it is not in `external repos`" )
    return chs.merge_gates( config, repo )


class TestSuiteJob( AgenticJobBase ):
    """
    Background job for running test suites in CJ Flow.

    Wraps existing shell scripts (run-integration-tests.sh, run-e2e-ui-tests.sh)
    for execution within the COSA queue system. Supports scheduling, monopolize
    mode, cancellation, and voice notifications.

    Always runs with monopolize=True since test scripts hot-swap the database
    config, which is an exclusive operation.

    Attributes:
        test_types: List of suite types to run (e.g., ["integration", "e2e"])
        pytest_args: Optional extra pytest arguments
        dry_run: Simulate execution without running tests
        suite_results: Dict of per-suite results (populated after execution)
    """

    JOB_TYPE   = "test_suite"
    JOB_PREFIX = "ts"

    def __init__(
        self,
        test_types: List[ str ],
        user_id: str,
        user_email: str,
        session_id: str,
        pytest_args: Optional[ List[ str ] ] = None,
        dry_run: bool = False,
        auto_fix_on_failure: Optional[ bool ] = None,
        env_vars: Optional[ Dict[ str, str ] ] = None,
        repo: str = DEFAULT_REPO,
        repo_ref: str = "HEAD",
        repo_base: Optional[ str ] = None,
        debug: bool = False,
        verbose: bool = False
    ) -> None:
        """
        Initialize a Test Suite job.

        Requires:
            - test_types is a non-empty list of valid suite names ("integration", "e2e")
            - user_id is a valid system ID
            - user_email is a valid email address
            - session_id is a WebSocket session ID

        Ensures:
            - Job ID generated with "ts-" prefix
            - monopolize=True (DB hot-swap is exclusive)
            - All parameters stored for execution

        Args:
            test_types: List of test suite types to run
            user_id: System ID of the job owner
            user_email: Email address of the user
            session_id: WebSocket session for notifications
            pytest_args: Optional extra pytest arguments (e.g., ["-v", "-k", "test_auth"])
            dry_run: Simulate execution without running tests
            auto_fix_on_failure: Per-run override for the TestSuiteCompletionWatchdog.
                None  → use INI default ("test fix expediter auto fix enabled")
                True  → force-enable TFE auto-dispatch for this run only
                False → force-disable TFE auto-dispatch for this run only
                The override is read by TestSuiteCompletionWatchdog Gate 1 and
                does not mutate the INI file.
            repo: the repository whose gates run; DEFAULT_REPO runs Lupin's suites by name, any other registered
                repo runs its `merge gates` in a detached copy
            repo_ref: the commit of repo to measure, for a repo other than DEFAULT_REPO; default HEAD of its checkout
            repo_base: the branch the work merges into, for a repo other than DEFAULT_REPO; None means main or origin/main
            debug: Enable debug output
            verbose: Enable verbose output
        """
        super().__init__(
            user_id    = user_id,
            user_email = user_email,
            session_id = session_id,
            monopolize = True,
            debug      = debug,
            verbose    = verbose
        )

        # Test parameters
        self.test_types          = test_types or [ "integration", "e2e" ]

        # THE AUTHORITATIVE ALLOWLIST GATE (row 60f04102). It sits HERE, in the
        # constructor, rather than only in the submit router, because EVERY path
        # into execution runs through this constructor — HTTP submits, jobs
        # rehydrated from persistence (restore_pending_jobs in job_persistence.py), and side channels
        # such as capture-bounce-resubmit.py. A router-only check would leave all
        # of those unguarded. The router calls the same function so a bad request
        # is refused at the door with a clear 400, but that is usability; this is
        # the control.
        #
        # WHY IT MATTERS: pytest_args reach subprocess.Popen at :1184 with only
        # "--bg" stripped. There is no shell=True, so shell metacharacters are
        # not the vector — pytest IMPORTS whatever path it is asked to collect,
        # so an unconfined path is arbitrary code execution as the server's user.
        #
        # PytestArgsRejected subclasses ValueError, so the submit router's
        # existing `except ValueError` already renders this as a 400.
        validate_pytest_args( pytest_args or [], cu.get_project_root() )

        # THE BUDGET-CONTRADICTION GATE (row 64677f38). Also here rather than only
        # in the router, and for the same reason as the allowlist above: every path
        # into execution runs through this constructor. Attempt 11 of the paired eval
        # died because a --timeout typed into a submit request capped a single test at
        # 90 minutes while the suite budget granted it 8.3 hours — a contradiction no
        # file-reading test could see, because one of the two numbers was never in a file.
        validate_timeout_against_suite_budget(
            pytest_args or [], self.test_types, SUITE_TIMEOUTS_SECONDS, SUITE_TIMEOUT_DEFAULT_SECONDS )

        self.pytest_args         = pytest_args or []
        self.dry_run             = dry_run
        self.auto_fix_on_failure = auto_fix_on_failure
        self.env_vars            = self._filter_env_vars( env_vars or {} )
        self.repo                = repo
        self.repo_ref            = repo_ref
        self.repo_base           = repo_base
        self._suite_token        = None  # set per real run by _execute; None when the INI switch is off
        self._demo_plan          = None  # set per real run by _execute when env_vars name a row to record

        # Results (populated after execution)
        self.suite_results = {}
        self.cost_summary  = None  # Required by queues.py for unified job interface
        self.suites_not_run = {}   # host-only suites that "all" left out in a container, with where they run
        # The 4-way verdict from _classify_outcome, published by the REAL run path only
        # (row a9d19d18). Stays None on the dry-run path and on any early return, which
        # is exactly what do_all uses to tell "a real run executed nothing" apart from
        # "no real run happened" — a dry run also carries all-zero counts.
        self.overall_status = None

    # Env vars exposed to the pytest subprocess are prefix-filtered so arbitrary
    # client-supplied vars can't leak into the runner. Extend the allowlist here
    # when adding new test-scoped env contracts.
    _ENV_VAR_ALLOWED_PREFIXES = ( "TFE_", "BFE_", "LUPIN_TEST_" )

    # Names only the runner may set. A caller's value is dropped, not overridden later, so a
    # run with no token issued shows its children no token at all.
    _ENV_VAR_RESERVED = ( suite_run_token.TOKEN_ENV_NAME, demo_recording.TIMELINE_ENV, demo_recording.CLICK_PAUSE_ENV )

    @classmethod
    def _filter_env_vars( cls, raw: Dict[ str, str ] ) -> Dict[ str, str ]:
        """Drop keys that don't match the allowlist; coerce values to str."""
        if not raw:
            return {}
        filtered = {}
        dropped  = []
        for k, v in raw.items():
            if not isinstance( k, str ):
                dropped.append( repr( k ) )
                continue
            if k in cls._ENV_VAR_RESERVED:
                dropped.append( k )
            elif any( k.startswith( p ) for p in cls._ENV_VAR_ALLOWED_PREFIXES ):
                filtered[ k ] = str( v )
            else:
                dropped.append( k )
        if dropped:
            print( f"[TestSuiteJob] WARNING: dropped env_vars outside allowlist {cls._ENV_VAR_ALLOWED_PREFIXES}: {dropped}" )
        return filtered

    @classmethod
    def from_config( cls, config_mgr, user_id, user_email, session_id, debug=False ):
        """
        Create TestSuiteJob with defaults from configuration.

        Requires:
            - config_mgr is a valid ConfigurationManager instance
            - user_id, user_email, session_id are non-empty strings

        Ensures:
            - Returns TestSuiteJob with config-derived defaults

        Args:
            config_mgr: ConfigurationManager instance
            user_id: System ID of the job owner
            user_email: Email address of the user
            session_id: WebSocket session for notifications
            debug: Enable debug output

        Returns:
            TestSuiteJob: Configured job instance
        """
        default_types = config_mgr.get( "test suite default types", default="integration,e2e" )
        test_types    = [ t.strip() for t in default_types.split( "," ) ]

        default_args  = config_mgr.get( "test suite default pytest args", default="" )
        pytest_args   = [ a.strip() for a in default_args.split() if a.strip() ] if default_args else []

        return cls(
            test_types  = test_types,
            user_id     = user_id,
            user_email  = user_email,
            session_id  = session_id,
            pytest_args = pytest_args,
            debug       = debug
        )

    @property
    def last_question_asked( self ) -> str:
        """
        Display string for queue UI.

        Returns:
            str: Human-readable job description (e.g., "[Tests] integration, e2e")
        """
        suites = ", ".join( self.test_types )
        return f"[Tests] {suites}"

    def do_all( self ) -> str:
        """
        Execute test suites and return conversational answer.

        This is the main entry point called by RunningFifoQueue.
        Bridges to the async _execute() method via asyncio.run().

        Returns:
            str: Conversational answer summarizing test results
        """
        if self.debug: print( f"[TestSuiteJob] Starting do_all() for: {self.test_types}" )

        self.state      = JobState.RUNNING
        self.started_at = cu.get_current_datetime_iso()

        try:
            result = asyncio.run( self._execute() )

            # Check if cancellation was requested during execution
            if self._cancel_requested:
                self.state                 = JobState.CANCELLED
                self.completed_at          = cu.get_current_datetime_iso()
                self.error                 = "Cancelled by user request"
                self.answer_conversational = result or "Test suite run was cancelled by the user."
                if self.debug: print( "[TestSuiteJob] Cancelled by user request" )
                return self.answer_conversational

            # A run that executed ZERO tests did not complete its mandate — it is
            # FAILED, not COMPLETED (row a9d19d18). Measured on ts-76be90f0: the
            # subprocess exited 70 at startup, nothing ran, and the job still landed
            # in the `done` queue reading "completed". `_classify_outcome` had
            # already called it NOT EXECUTED; the state machine simply never asked.
            #
            # THE PREDICATE IS DELIBERATELY THE NARROW ONE — nothing executed at all,
            # which is exactly `_classify_outcome`'s own first branch. A PARTIAL run
            # (some tier ran, another did not) also classifies as NOT EXECUTED, and it
            # deliberately KEEPS JobState.COMPLETED here: its counts and `all_passed`
            # already tell the truth, and routing partials to the dead queue would be
            # a behaviour change well outside this defect. Widen this only with a
            # reason, not by tidying the condition.
            #
            # Genuine reds (tests ran, some failed) also stay COMPLETED: the JOB did
            # its work and is reporting a red. The TestSuiteCompletionWatchdog expects
            # exactly that — it reads the done queue and gates on all_passed.
            # ⚠️ `overall_status is not None` is what distinguishes a REAL run from a
            # DRY RUN, and it is load-bearing: the dry-run path also builds
            # suite_results with all-zero counts, so a predicate keyed on the counts
            # alone would mark every dry run FAILED. Only the real path publishes the
            # verdict.
            summary  = self.cost_summary or {}
            executed = (
                summary[ "total_passed" ] + summary[ "total_failed" ] +
                summary[ "total_errors" ] + summary[ "total_skipped" ]
            ) if self.overall_status is not None else -1

            if executed == 0:
                self.state        = JobState.FAILED
                self.completed_at = cu.get_current_datetime_iso()
                self.result       = result
                self.error        = (
                    f"Suite executed ZERO tests (verdict: {self.overall_status}). "
                    f"A run that never executed has not passed — see the report for the startup output."
                )
                self.answer_conversational = result
                if self.debug: print( f"[TestSuiteJob] NOTHING RAN — state=FAILED ({self.error})" )
                return result

            self.state        = JobState.COMPLETED
            self.completed_at = cu.get_current_datetime_iso()
            self.result       = result
            self.answer_conversational = result

            if self.debug:
                duration = self.get_execution_duration_seconds()
                print( f"[TestSuiteJob] Completed in {duration:.1f}s" )

            return result

        except Exception as e:
            import traceback
            tb_str = traceback.format_exc()

            self.state        = JobState.FAILED
            self.completed_at = cu.get_current_datetime_iso()
            self.error        = f"{type( e ).__name__}: {e}\n\n{tb_str}"
            self.answer_conversational = (
                f"Test suite run failed: **{type( e ).__name__}**: {e}\n\n"
                f"```\n{tb_str}\n```"
            )

            print( f"[TestSuiteJob] Failed: {e}" )
            print( tb_str )

            # Re-raise so the agentic-pool Future captures the exception.
            # Backlog item 5 (2026-04-29): canonical Future contract.
            raise

    # Compact per-suite icons for the report table + abstract, keyed by the
    # 3-way outcome so a non-executed suite never renders as a red "FAIL".
    _OUTCOME_ICON = {
        "PASSED"           : "PASS",
        "FAILED"           : "FAIL",
        "NOT EXECUTED"     : "NOT RUN",
        "COLLECTION ERROR" : "COLLECT ERR",
    }

    @staticmethod
    def _classify_outcome( passed: int, failed: int, errors: int, skipped: int,
                           not_executed: int = 0, collection_error: bool = False,
                           coverage_miss: bool = False ) -> str:
        """
        Classify a run outcome from its parsed counts.

        Requires:
            - passed, failed, errors, skipped, not_executed are non-negative ints
            - collection_error is True only when pytest failed during collection
            - coverage_miss is True only when the runner printed a coverage-threshold
              failure (see _parse_c8_threshold_failures), never inferred from exit code

        Ensures:
            - returns "COLLECTION ERROR" when collection_error is set, before any count
              is consulted. A collection error in a test module writes a junit carrying
              errors=1, which this method used to read as "FAILED", a string
              byte-identical to a genuine red. It is not a red, because nothing ran.
              Counts cannot distinguish these cases, so the caller passes the
              exit-code-derived fact instead of it being re-derived here.
            - returns "NOT EXECUTED" when nothing was collected (all counts zero).
              A zero-count run is non-execution, not a failure. A harness reporting
              "FAILED — 0/0/0/0" is trusted as a real red by the next reader, but the
              JUnit XML was never produced or no tests were collected, which is an
              error condition, not a test failure
            - returns "FAILED"  when at least one test failed or errored (a genuine
              failure dominates, even if some tiers also did not run)
            - returns "FAILED"  when tests ran and coverage_miss is set. The typescript
              tier can run every test green while c8 prints threshold `ERROR` lines.
              The caller passes that printed miss as its own fact, the same way it
              passes collection_error. A non-zero exit with only passes reaches here as
              one error, which _run_suite counts
            - returns "NOT EXECUTED" when nothing failed but at least one tier did
              not run (multi-tier runner: a tier that never ran is not a pass and
              not a failure, and it must not read as green)
            - returns "PASSED"  when tests ran, none failed or errored, and every
              tier ran
        """
        if collection_error:
            return "COLLECTION ERROR"
        if ( passed + failed + errors + skipped + not_executed ) == 0:
            return "NOT EXECUTED"
        if ( failed + errors ) > 0 or coverage_miss:
            return "FAILED"
        if not_executed > 0:
            return "NOT EXECUTED"
        return "PASSED"


    def _suite_abstract_line( self, suite_type: str, result: dict ) -> str:
        """
        One suite's line in the completion card the user actually reads.

        Extracted from do_all so it can be tested directly. The card is the only place most readers learn what a run did.

        Requires:
            - result carries passed / failed / errors / skipped counts.

        Ensures:
            - always opens with the outcome icon and the counts.
            - appends the startup-crash line when startup_crash_output is present.
            - appends the first failure's message when failure_details is non-empty,
              plus an "and N more" tail; the message is the notice, the junit XML
              stays the receipt.
            - never raises on a missing or malformed failure_details entry; a card
              that cannot be built is worse than a card missing one detail.

        Raises:
            - nothing
        """
        icon = self._OUTCOME_ICON[ self._classify_outcome(
            result[ "passed" ], result[ "failed" ], result[ "errors" ], result[ "skipped" ],
            result.get( "not_executed", 0 ),
            collection_error = result.get( "collection_diagnosis" ) is not None,
            coverage_miss    = bool( result.get( "coverage_threshold_failures" ) )
        ) ]
        ne  = result.get( "not_executed", 0 )
        des = result.get( "deselected", 0 )
        line = ( f"- **{suite_type}**: {icon} — "
                 f"{result[ 'passed' ]} passed, {result[ 'failed' ]} failed, "
                 f"{result[ 'errors' ]} errors, {result[ 'skipped' ]} skipped"
                 + ( f", {ne} not executed" if ne else "" )
                 + ( f", {des} deselected" if des else "" ) )

        crash_output = result.get( "startup_crash_output" )
        if crash_output:
            line += f"\n  **STARTUP CRASH** (exit={result[ 'exit_code' ]}): `{crash_output[ :500 ]}`"

        # The unit tier's own scope exits 72 when the kernel killed a process for memory. Say so,
        # because the counts alone read as failing tests (row d0b369af).
        if suite_type == "unit" and result.get( "exit_code" ) == 72:
            line += "\n  **OUT OF MEMORY**: the unit scope was killed for memory (exit 72); this is not a test failure"

        # A FAIL next to "0 failed" reads as a harness bug unless the card says why (row 1a11fe96).
        coverage_misses = result.get( "coverage_threshold_failures" ) or []
        if coverage_misses:
            line += "\n  **COVERAGE BELOW THRESHOLD**: " + "; ".join( coverage_misses )

        # WHY THE COUNTS ALONE ARE NOT ENOUGH (row 24a85385). The junit XML has carried
        # the failure message all along — _parse_junit_xml puts it in failure_details —
        # but THIS CARD is what a human reads, and it said only "1 failed". On
        # 2026-08-21 an eval run died on an integrity guard and the reader had to open
        # the XML to learn it was not a broken assertion. The XML is the receipt; this
        # is the notice.
        #
        # FIRST failure only, plus a count of the rest: this string is spoken aloud and
        # rendered on a card, so a full list would bury the one line that says what
        # happened. Same truncation discipline as the crash line above.
        details = result.get( "failure_details" ) or []
        if details:
            first    = details[ 0 ] if isinstance( details[ 0 ], dict ) else {}
            message  = ( first.get( "message" ) or "" ).strip()
            headline = message.splitlines()[ 0 ] if message else "(no message on the failure element)"
            line    += ( f"\n  **{first.get( 'type', 'FAILED' )}** "
                         f"{first.get( 'name', '?' )}: `{headline[ :300 ]}`" )
            if len( details ) > 1:
                line += f"\n  …and {len( details ) - 1} more"
        return line

    async def _execute( self ) -> str:
        """
        Internal async test suite execution.

        Runs each suite sequentially, always completing all suites regardless
        of individual failures. Reports progress via voice_io notifications.

        Ensures:
            - a failed between-suites reset stops the sweep: the suite that did not run gets a
              failure entry (errors=1, the reset error as its reason), the suites already run keep
              their entries, and the normal summary and report still run with a failing verdict

        Returns:
            str: Conversational summary of all suite results
        """
        from cosa.agents.test_suite import voice_io, cosa_interface

        # Re-establish core voice_io binding (import-order race)
        voice_io.reconfigure()

        # Handle dry-run mode
        if self.dry_run:
            return await self._execute_dry_run( voice_io, cosa_interface )

        # Set sender_id and target_user for notifications
        self._set_chain_identity( cosa_interface )

        # Set job_id for auto-injection into all notify() calls
        voice_io.set_job_id( self.id_hash )

        project_root = cu.get_project_root()

        if self.debug:
            print( f"[TestSuiteJob] Suites: {self.test_types}" )
            print( f"[TestSuiteJob] Pytest args: {self.pytest_args}" )
            print( f"[TestSuiteJob] Project root: {project_root}" )

        try:
            # Exclusivity preflight (bug caf58f71): fail loud BEFORE the first
            # suite if a non-test agentic job is inflight on the shared
            # lupin_db_test — a concurrent writer would contaminate this sweep.
            # NO-OP off the test DB / when the running queue is unreachable.
            self._preflight_assert_exclusive_test_db()

            await voice_io.notify(
                f"Starting test suite run: {', '.join( self.test_types )}",
                priority="medium",
                queue_name="run"
            )

            # Expand "all" into component suites so each runs with its own
            # timeout and its own suite_results entry. self.test_types stays
            # unchanged so the report filename ("all-results.md") and the
            # user-visible label in notifications/snapshots remain meaningful.
            in_container        = running_in_container()
            if self.repo == DEFAULT_REPO:
                suites_to_run       = _expand_all( self.test_types, in_container )
                self.suites_not_run = suites_left_out( self.test_types, in_container )
            else:
                suites_to_run       = _expand_all( self.test_types, components=repo_merge_gates( self.repo ) )
            if self.debug and suites_to_run != list( self.test_types ):
                print( f"[TestSuiteJob] Expanded {self.test_types} -> {suites_to_run}" )

            # The lineage token for the children this sweep starts (row 8d4a5a59). Issued after
            # the preflight, revoked in the finally below on every exit.
            self._suite_token = self._issue_suite_token( suites_to_run )

            # Between-suites reset seams (bug 8bd20375): _between_suite_pairs is
            # the SINGLE source of truth for WHERE the shared-DB reset fires —
            # one (prev, next) per gap. Map each non-first suite to its
            # predecessor so the loop CONSUMES that spec rather than re-deriving
            # it (suites_to_run is deduped by _expand_all, so each suite name is
            # a unique key). A suite present as a key opens a seam; the first
            # suite never is → no reset before it, none after the last, none at
            # all for a single-suite run.
            # A per-repo job touches no database, so it opens no seam.
            reset_predecessor = {
                nxt: prev for prev, nxt in self._between_suite_pairs( suites_to_run )
            } if self.repo == DEFAULT_REPO else {}

            if self.repo == DEFAULT_REPO:
                await self._plan_demo_recording( voice_io, project_root )

            for suite_type in suites_to_run:
                if self._cancel_requested:
                    await voice_io.notify(
                        "Test suite run cancelled by user.",
                        priority="medium",
                        queue_name="run"
                    )
                    break

                # Reset shared test-DB state BETWEEN suites so the earlier
                # suite's residue (refresh_tokens → 'Token already exists'
                # flood) can't cross the e2e→integration seam on the shared
                # :8000 DB. Fires iff this suite opens a seam.
                seam_prev = reset_predecessor.get( suite_type )
                if seam_prev is not None:
                    try:
                        self._reset_state_between_suites( seam_prev, suite_type )
                    except BetweenSuiteResetError as reset_err:
                        # Record the suite that did not run as a failure and stop, then fall through to
                        # the normal summary: the finished suites keep their report and the verdict
                        # is a failure. A bare break would summarise only the suites that ran and
                        # read as a pass (bug 07dde530, Tiberius B1).
                        self.suite_results[ suite_type ] = {
                            "passed"    : 0,
                            "failed"    : 0,
                            "skipped"   : 0,
                            "errors"    : 1,
                            "exit_code" : 1,
                            "log_path"  : None,
                            "duration"  : 0.0,
                            "error"     : f"{suite_type} did not run: {reset_err}",
                        }
                        await voice_io.notify(
                            f"{suite_type} did not run: the between-suites reset failed after {seam_prev}.",
                            priority="high",
                            queue_name="run"
                        )
                        break

                await voice_io.notify(
                    f"Starting {suite_type} tests...",
                    priority="low",
                    queue_name="run"
                )

                # Row 691d49db — attest that this tier RAN, durably.
                #
                # AT THE CALL SITE, IN A `finally`. Both halves are load-bearing:
                #
                # CALL SITE, because `_run_suite` has five terminal returns
                # (success, no-script, bad-type, timeout/kill, exception).
                # Attesting inside it means five edits and a sixth return added
                # later that nobody instruments.
                #
                # `finally`, because A CALL SITE IS NOT A BOUNDARY. The first
                # version of this was a bare call after `_run_suite` and it was
                # scope-correct and boundary-wrong: it covered all five RETURNS
                # and none of the ESCAPES. Proven on the very first real run
                # (ts-102267b8, 2026-07-27): `_write_stdout_log` raised on the
                # main path, the `except` handler re-invoked it and it raised
                # again, so the exception left `_run_suite` entirely — and the
                # one run most worth a receipt produced none.
                #
                # `result` is bound only on a normal return, so the crash arm
                # attests a synthesized record rather than nothing: an escape is
                # a tier outcome, and the ledger's whole purpose is runs that
                # went wrong.
                started_at = cu.get_current_datetime_iso()
                result     = None
                try:
                    result = self._run_suite( suite_type, project_root )
                    # The job's verdict is taken from totals, so a suite that counted nothing would add nothing and block
                    # nothing beside a passing one. Mark it not executed, whichever path returned it.
                    if sum( result.get( key, 0 ) for key in ( "passed", "failed", "errors", "skipped", "not_executed" ) ) == 0:
                        result[ "not_executed" ] = 1
                    self.suite_results[ suite_type ] = result
                finally:
                    self._attest_tier_run( suite_type, result, started_at )

                await self._finish_demo_recording( suite_type, result, voice_io, project_root )

                # Report per-suite results. A zero-count outcome is NON-EXECUTION
                # (no JUnit XML / nothing collected), reported as "NOT EXECUTED"
                # rather than the false-red "FAILED" (bug 89bfcc8f).
                status       = self._classify_outcome(
                    result[ "passed" ], result[ "failed" ], result[ "errors" ], result[ "skipped" ],
                    result.get( "not_executed", 0 ),
                    collection_error = result.get( "collection_diagnosis" ) is not None,
                    coverage_miss    = bool( result.get( "coverage_threshold_failures" ) )
                )
                await voice_io.notify(
                    f"{suite_type}: {status} — {result[ 'passed' ]} passed, "
                    f"{result[ 'failed' ]} failed, {result[ 'errors' ]} errors, "
                    f"{result[ 'skipped' ]} skipped, "
                    f"{result.get( 'not_executed', 0 )} not executed",
                    priority="low",
                    queue_name="run"
                )

            # Build summary
            total_passed       = sum( r[ "passed" ]                     for r in self.suite_results.values() )
            total_failed       = sum( r[ "failed" ]                     for r in self.suite_results.values() )
            total_skipped      = sum( r[ "skipped" ]                    for r in self.suite_results.values() )
            total_errors       = sum( r[ "errors" ]                     for r in self.suite_results.values() )
            total_not_executed = sum( r.get( "not_executed", 0 )        for r in self.suite_results.values() )
            # A cancel between suites leaves later ones with no entry at all, so the totals above cannot see them and
            # the run would read as a full pass. Each counts as not executed and is named with the reason.
            unstarted = [ s for s in suites_to_run if s not in self.suite_results ] if self._cancel_requested else []
            total_not_executed += len( unstarted )
            self.suites_not_run.update( { s: "cancelled before it started" for s in unstarted } )
            total_deselected   = sum( r.get( "deselected", 0 )          for r in self.suite_results.values() )
            # A filtered run (any deselected test) is a SLICE, not a full-suite
            # gate (row f3beb6d5). This does NOT touch _classify_outcome —
            # `all_passed` still reflects what actually ran; `filtered` tells the
            # dashboard + watchdog the run was scoped so a slice can't masquerade
            # as a full green.
            filtered = ( total_deselected > 0 )
            # Determine pass/fail from the parsed results. _run_suite has already counted a non-zero exit
            # with only passes as one error, so the exit code is not read again here.
            # A not-executed tier is neither a pass nor a failure: it blocks "all passed"
            # without inflating the failure count (bug 89bfcc8f).
            # A genuine failure anywhere still dominates the overall verdict — a suite
            # that collected fine and went red is a red, and must not be softened into
            # "collection error" because a DIFFERENT tier failed to collect. The
            # collection state applies only when nothing actually failed.
            any_collection_error = any(
                r.get( "collection_diagnosis" ) is not None for r in self.suite_results.values()
            )
            any_coverage_miss = any(
                r.get( "coverage_threshold_failures" ) for r in self.suite_results.values()
            )
            overall_status = self._classify_outcome(
                total_passed, total_failed, total_errors, total_skipped, total_not_executed,
                collection_error = any_collection_error and ( total_failed + total_errors ) == 0,
                coverage_miss    = any_coverage_miss
            )
            all_passed = ( overall_status == "PASSED" )

            # Hand the 4-way verdict up to do_all so the JOB STATE can reflect it
            # (row a9d19d18). do_all used to set JobState.COMPLETED for anything that
            # returned without raising, so a run whose subprocess crashed at startup
            # having executed ZERO tests landed in the `done` queue reading
            # "completed" — measured, ts-76be90f0. The correct verdict already exists
            # right here; it simply was not carried anywhere the state machine reads.
            #
            # ⚠️ NOT a false green today, and the scope is deliberately narrow because
            # of that: every machine consumer reads cost_summary["all_passed"], which
            # is already correct (the all_passed check in test_suite_completion_watchdog.py,
            # test_fix_expediter/snapshot_loader.py). Grepped for a caller gating
            # on JobState.COMPLETED / status == "completed" — every hit is queue
            # plumbing, none is a pass/fail gate. This closes the gap before some
            # future caller reaches for the more obvious field.
            self.overall_status = overall_status

            # Store artifacts + cost_summary (required by queues.py unified interface)
            self.cost_summary = {
                "suites_run"         : len( self.suite_results ),
                "total_passed"       : total_passed,
                "total_failed"       : total_failed,
                "total_errors"       : total_errors,
                "total_skipped"      : total_skipped,
                "total_not_executed" : total_not_executed,
                "total_deselected"   : total_deselected,
                "filtered"           : filtered,
                "all_passed"         : all_passed,
                "suites_not_run"     : dict( self.suites_not_run ),
            }
            self.artifacts[ "suite_results" ] = self.suite_results
            self.artifacts[ "cost_summary" ]  = self.cost_summary
            for suite_type, result in self.suite_results.items():
                if result.get( "log_path" ):
                    self.artifacts[ f"{suite_type}_log" ] = result[ "log_path" ]

            # Non-execution (nothing collected, or tiers that never ran with no
            # genuine failure) is reported as "NOT EXECUTED", never the false-red
            # "FAILURES DETECTED" (bug 89bfcc8f). overall_status already encodes the
            # 3-way rule (FAILED dominates; not-executed blocks a clean pass).
            overall = {
                "PASSED"           : "ALL PASSED",
                "FAILED"           : "FAILURES DETECTED",
                "NOT EXECUTED"     : "NOT EXECUTED",
                "COLLECTION ERROR" : "COLLECTION ERROR — THE SUITE DID NOT RUN",
            }[ overall_status ]
            # A pyramid without a tier must not read as a full green: the label carries what was left out.
            if self.suites_not_run:
                overall = f"{overall} ({'; '.join( f'{s}: {why}' for s, why in self.suites_not_run.items() )})"

            # ─── Write full report to io/ for the document viewer ───
            import urllib.parse
            import pathlib

            io_base    = project_root + "/io"
            report_dir = io_base + "/test-suite"
            pathlib.Path( report_dir ).mkdir( parents=True, exist_ok=True )

            # Timestamp in project-local timezone (America/New_York) with DST-aware
            # -EST/-EDT suffix, per project filename convention. The container's system
            # clock is UTC, so we explicitly convert rather than relying on datetime.now().
            now_local  = datetime.now( ZoneInfo( "America/New_York" ) )
            timestamp  = now_local.strftime( "%Y.%m.%d-at-%H:%M-%Z" )
            suites_str = "-".join( self.test_types )
            # The run id keeps two runs that finish in the same minute apart.
            file_stem  = f"{timestamp}-{suites_str}-{self.id_hash.split( '::' )[ 0 ]}"
            report_rel = f"test-suite/{file_stem}-results.md"
            report_abs = f"{io_base}/{report_rel}"

            # Name the scope in the header when the run was FILTERED (row f3beb6d5):
            # a -k/-m slice must never read as a full-suite gate. selected =
            # what actually ran; collected = selected + deselected.
            selected_total  = total_passed + total_failed + total_errors + total_skipped
            collected_total = selected_total + total_deselected
            header_scope    = f" — FILTERED — {selected_total} of {collected_total} selected" if filtered else ""

            # Build markdown report with full stdout for each suite
            report_lines = [
                f"# Test Suite Report — {overall}{header_scope}",
                f"",
                f"**Date**: {format_outreach_ts( now_local, now_local.tzinfo )}  ",
                f"**Suites**: {', '.join( self.test_types )}  ",
                f"**Total**: {total_passed} passed, {total_failed} failed, {total_errors} errors, {total_skipped} skipped"
                + ( f", {total_deselected} deselected" if filtered else "" ),
                f"",
                f"---",
                f"",
            ]

            for suite_type, result in self.suite_results.items():
                icon = self._OUTCOME_ICON[ self._classify_outcome(
                    result[ "passed" ], result[ "failed" ], result[ "errors" ], result[ "skipped" ],
                    result.get( "not_executed", 0 ),
                    collection_error = result.get( "collection_diagnosis" ) is not None,
                    coverage_miss    = bool( result.get( "coverage_threshold_failures" ) )
                ) ]
                report_lines.append( f"## {suite_type} — {icon}" )
                for miss in result.get( "coverage_threshold_failures" ) or []:
                    report_lines.append( f"" )
                    report_lines.append( f"**COVERAGE BELOW THRESHOLD**: {miss}" )
                report_lines.append( f"" )
                report_lines.append( f"| Metric | Count |" )
                report_lines.append( f"|--------|-------|" )
                report_lines.append( f"| Passed | {result[ 'passed' ]} |" )
                report_lines.append( f"| Failed | {result[ 'failed' ]} |" )
                report_lines.append( f"| Skipped | {result[ 'skipped' ]} |" )
                report_lines.append( f"| Errors | {result[ 'errors' ]} |" )
                report_lines.append( f"| Not executed | {result.get( 'not_executed', 0 )} |" )
                report_lines.append( f"| Deselected | {result.get( 'deselected', 0 )} |" )
                report_lines.append( f"| Duration | {result[ 'duration' ]:.1f}s |" )
                report_lines.append( f"" )

                # Include full stdout from log file
                log_path = result.get( "log_path" )
                if log_path:
                    try:
                        full_output = pathlib.Path( log_path ).read_text()
                        report_lines.append( f"<details><summary>Full output ({len( full_output.splitlines() )} lines)</summary>" )
                        report_lines.append( f"" )
                        report_lines.append( f"```" )
                        report_lines.append( full_output )
                        report_lines.append( f"```" )
                        report_lines.append( f"</details>" )
                    except ( FileNotFoundError, OSError ):
                        report_lines.append( f"*(log file not available)*" )
                else:
                    crash_output = result.get( "startup_crash_output" )
                    if crash_output:
                        report_lines.append( f"**STARTUP CRASH** (exit={result[ 'exit_code' ]}):" )
                        report_lines.append( f"```" )
                        report_lines.append( crash_output )
                        report_lines.append( f"```" )

                report_lines.append( f"" )
                report_lines.append( f"---" )
                report_lines.append( f"" )

            pathlib.Path( report_abs ).write_text( "\n".join( report_lines ) )
            self.artifacts[ "report_path" ] = report_rel
            self.report_path                = report_abs

            # ─── Write remediation snapshot JSON if any failures/errors ───
            if total_failed + total_errors > 0:
                snapshot = {
                    "schema_version" : "1.0",
                    "timestamp"      : timestamp,
                    "suites_run"     : list( self.test_types ),
                    "summary"        : {
                        "total_passed"  : total_passed,
                        "total_failed"  : total_failed,
                        "total_skipped" : total_skipped,
                        "total_errors"  : total_errors,
                        "all_passed"    : False,
                    },
                    "failures"       : [],
                }
                for suite_type, result in self.suite_results.items():
                    for fd in result.get( "failure_details", [] ):
                        fd_copy            = dict( fd )
                        fd_copy[ "suite" ] = suite_type
                        snapshot[ "failures" ].append( fd_copy )

                snapshot_rel = f"test-suite/{file_stem}-remediation.json"
                snapshot_abs = f"{io_base}/{snapshot_rel}"
                pathlib.Path( snapshot_abs ).write_text(
                    json.dumps( snapshot, indent=2 )
                )
                self.artifacts[ "remediation_snapshot_path" ] = snapshot_rel
                self.artifacts[ "remediation_snapshot" ]      = snapshot

            # ─── Build abstract with summary ───
            suite_lines = [ self._suite_abstract_line( suite_type, result )
                            for suite_type, result in self.suite_results.items() ]

            abstract = ( f"**Test Suite Results: {overall}{header_scope}**\n\n"
                         + "\n".join( suite_lines )
                         + f"\n\n**Total**: {total_passed} passed, {total_failed} failed, {total_errors} errors, {total_skipped} skipped"
                         + ( f", {total_deselected} deselected" if filtered else "" ) )
            self.artifacts[ "abstract" ] = abstract

            await voice_io.notify(
                f"Test suite complete: {overall}",
                priority="medium",
                abstract=abstract,
                queue_name="run"
            )

            # Conversational answer
            summary = ( f"Test suite run complete. {overall}.\n\n"
                        + "\n".join( f"  {st}: {r[ 'passed' ]} passed, {r[ 'failed' ]} failed, {r[ 'errors' ]} errors, {r[ 'skipped' ]} skipped"
                                    for st, r in self.suite_results.items() )
                        + f"\n\n  Total: {total_passed} passed, {total_failed} failed, {total_errors} errors, {total_skipped} skipped" )

            return summary

        finally:
            suite_run_token.revoke( self.id_hash )
            self._suite_token = None
            voice_io.clear_job_id()

    async def _plan_demo_recording( self, voice_io, project_root ) -> None:
        """
        Set up a demo video recording when env_vars name a row.

        Ensures:
            - sets self._demo_plan when the switch, row id and priority allow it
            - says why when a row was named and nothing will be recorded
        """
        if demo_recording.ROW_ENV not in self.env_vars: return

        from cosa.config.configuration_manager import ConfigurationManager
        config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        self._demo_plan, reason = demo_recording.plan_recording( self.env_vars, config_mgr, self.id_hash, project_root )
        if reason:
            await voice_io.notify( f"No demo video: {reason}", priority="low", queue_name="run" )

    async def _finish_demo_recording( self, suite_type, result, voice_io, project_root ) -> None:
        """
        Keep the video of a suite that recorded one, and announce it.

        Ensures:
            - does nothing for a suite that did not record
            - a kept video is announced with a low-priority card that carries the Narrate link
            - a video that was not kept, or a copy that failed, is announced with its reason
        """
        if not demo_recording.suite_args( self._demo_plan, suite_type ): return

        try:
            kept, message = demo_recording.collect_recording(
                self._demo_plan, result[ "exit_code" ], self.id_hash, cu.get_current_datetime_iso() )
        except ( OSError, ValueError, KeyError ) as error:
            kept, message = False, f"the recording could not be saved: {error}"
        result[ "demo_video" ] = message
        print( f"[TestSuiteJob] Demo video ({suite_type}): {message}" )

        if not kept:
            await voice_io.notify( f"No demo video from {suite_type}: {message}", priority="low", queue_name="run" )
            return
        card, abstract = demo_recording.ready_card( self._demo_plan, project_root )
        await voice_io.notify( card, priority="low", abstract=abstract, queue_name="run" )

    async def _execute_dry_run( self, voice_io, cosa_interface ) -> str:
        """
        Execute dry-run mode with breadcrumb notifications.

        Simulates the test suite workflow without actually running tests.

        Requires:
            - voice_io is a configured voice I/O module
            - cosa_interface is a configured COSA interface module

        Ensures:
            - Breadcrumb notifications sent for each suite
            - Mock artifacts populated
            - Returns mock conversational summary

        Args:
            voice_io: Voice I/O module for notifications
            cosa_interface: COSA interface module for sender ID

        Returns:
            str: Mock conversational summary
        """
        # Set sender_id and target_user
        self._set_chain_identity( cosa_interface )

        voice_io.set_job_id( self.id_hash )

        if self.debug: print( f"[TestSuiteJob] DRY RUN MODE for: {self.test_types}" )
        self.suites_not_run = suites_left_out( self.test_types, running_in_container() )
        left_out            = ''.join( f" ({s}: {why})" for s, why in self.suites_not_run.items() )

        try:
            await voice_io.notify(
                f"Dry run: Starting test suite simulation for {', '.join( self.test_types )}",
                priority="low",
                job_id=self.id_hash,
                queue_name="run"
            )
            await asyncio.sleep( 0.5 )

            for suite_type in self.test_types:
                await voice_io.notify(
                    f"[DRY RUN] Would run {suite_type} tests",
                    priority="low",
                    job_id=self.id_hash,
                    queue_name="run"
                )
                await asyncio.sleep( 0.5 )

            # Mock results
            self.suite_results = {
                suite_type: {
                    "passed"    : 0,
                    "failed"    : 0,
                    "skipped"   : 0,
                    "errors"    : 0,
                    "exit_code" : 0,
                    "log_path"  : None,
                    "duration"  : 0.0,
                }
                for suite_type in self.test_types
            }

            self.cost_summary = {
                "mode"       : "dry_run",
                "suites"     : self.test_types,
                "suites_run" : len( self.test_types ),
                "suites_not_run" : dict( self.suites_not_run ),
            }
            self.artifacts[ "suite_results" ] = self.suite_results
            self.artifacts[ "cost_summary" ]  = self.cost_summary

            abstract = (
                f"**Dry Run Complete**\n\n"
                f"- Suites: {', '.join( self.test_types )}\n"
                f"- Pytest args: {self.pytest_args or '(none)'}\n"
                f"- monopolize: True"
            )

            await voice_io.notify(
                "Dry run complete! Test suite simulation finished.",
                priority="medium",
                abstract=abstract,
                job_id=self.id_hash,
                queue_name="run"
            )

            return f"Dry run complete. Would have run: {', '.join( self.test_types )}{left_out}"

        finally:
            voice_io.clear_job_id()

    # Residue tables cleared at the between-suites seam (bug 8bd20375). Superset
    # of the per-test clean_test_db TRUNCATE list PLUS refresh_tokens — the
    # residue whose duplicate-jti survival across the e2e→integration seam
    # produced the "Token already exists" flood. Postgres refuses a TRUNCATE of a
    # table another table references unless that table is in the statement too,
    # so this set must be closed under foreign keys (bug 07dde530: it was not
    # once task_promotion_tickets was added). tables_with_fk_into() and its unit
    # test enforce that.
    _BETWEEN_SUITE_TRUNCATE_TABLES = (
        "auth_audit_log", "failed_login_attempts",
        "task_items", "task_events",
        "fcm_tokens", "refresh_tokens", "task_promotion_tickets",
    )

    @staticmethod
    def _between_suite_pairs( suites: List[ str ] ) -> List[ tuple ]:
        """
        Ordered (prev, next) adjacency pairs marking the between-suite reset seams.

        Requires:
            - suites is an ordered list of suite-type strings (possibly empty)

        Ensures:
            - returns one (suites[i-1], suites[i]) pair per gap → len(suites)-1 pairs
            - empty for 0 or 1 suite (single-suite-skip)
            - never a trailing pair after the last suite (no reset-after-last)
        """
        return [ ( suites[ i - 1 ], suites[ i ] ) for i in range( 1, len( suites ) ) ]

    def _preflight_assert_exclusive_test_db( self ) -> None:
        """
        Fail loudly if a non-test agentic job is inflight on the shared test DB at sweep start.

        Requires:
            - self.id_hash is this sweep's pool key (excluded from the count)

        Ensures:
            - on lupin_db_test with >=1 non-test inflight agentic job: raises
              RuntimeError naming the offenders, which aborts the sweep before any suite
            - on lupin_db_test with none: logs the pass and returns
            - off the test DB, or with no reachable running queue: logged no-op
            - after a clean pass, runs the grants preflight, which can raise for its own reason

        Raises:
            - RuntimeError when a foreign inflight writer shares lupin_db_test

        The sweep runs in monopolize mode, and `monopolize` is enforced. The consumer's Gate A drains foreign writers
        before dispatch, and its Gate B holds foreign intake for the run. The sweep's own lineage children are exempt
        from both. This preflight backs those gates with a same-instant detection guard. It turns any foreign writer
        already inflight at sweep start into an explicit, diagnosable startup failure. Being a one-shot preflight, it
        cannot see jobs dispatched later in the window. That is Gate B's job.

        Safety mirrors _reset_state_between_suites: the check is gated to lupin_db_test. On any other engine, such as a
        sweep aimed at :7999 dev where coexisting fleet jobs are legitimate, it is a logged no-op. If the running-queue
        singleton is unreachable or not yet initialised (unit context, alternate host), it is also a logged no-op.
        The only raise is the loud failure.
        """
        from cosa.rest.db import database as db_module

        db_url = str( db_module.engine.url )
        if "lupin_db_test" not in db_url:
            print( "[TestSuiteJob] preflight exclusivity SKIPPED: engine is not lupin_db_test — "
                   "coexisting jobs are legitimate off the test DB" )
            return

        try:
            import lupin_app.main as main_module
            running_queue = main_module.jobs_run_queue
        except ( ImportError, AttributeError ) as e:
            print( f"[TestSuiteJob] preflight exclusivity SKIPPED: running queue unavailable "
                   f"({type( e ).__name__}: {e})" )
            return

        if running_queue is None:
            print( "[TestSuiteJob] preflight exclusivity SKIPPED: running queue not yet initialised" )
            return

        offenders = running_queue.get_non_test_inflight_agentic_jobs( exclude_id_hash=self.id_hash )
        if offenders:
            detail = ", ".join( f"{o[ 'id_hash' ]}({o[ 'job_type' ]})" for o in offenders )
            raise RuntimeError(
                f"Merge-gate sweep preflight FAILED (bug caf58f71): {len( offenders )} non-test "
                f"agentic job(s) inflight on shared lupin_db_test — concurrent writers will "
                f"contaminate this sweep. Offenders: {detail}. Quiesce the agentic pool so "
                f":8000 is idle before scheduling the sweep."
            )

        print( "[TestSuiteJob] ✓ preflight exclusivity PASSED: no non-test inflight agentic "
               "jobs on lupin_db_test" )

        self._preflight_assert_grants_on_test_db()

    def _preflight_assert_grants_on_test_db( self ) -> None:
        """
        Fail at second zero if the database roles lack grants on lupin_db_test.

        Requires:
            - the engine is lupin_db_test, and the exclusivity preflight has just passed on a live server

        Ensures:
            - a gap in the privilege matrix raises RuntimeError naming each missing grant and the repair command
            - a clean check logs one summary line and returns
            - a cloud-backed deployment, a database the matrix does not name, or a check that could not run is a
              logged no-op, so a bug in the check cannot stop a sweep that would otherwise pass

        Raises:
            - RuntimeError when a role lacks a grant the matrix requires

        An integration or browser sweep over a table the roles cannot reach fails twenty tests with no common
        message. This turns that into one line before the first suite starts.
        """
        from cosa.rest.db import database as db_module
        from cosa.utils import db_grants

        try:
            if db_module.is_cloud_backed():
                print( "[TestSuiteJob] preflight grants SKIPPED: a cloud-backed deployment has its own roles" )
                return
            with db_module.engine.connect() as connection:
                report = db_grants.check_current_database( db_grants.query_runner( connection ) )
        except Exception as error:
            print( f"[TestSuiteJob] preflight grants SKIPPED: the check could not run ({type( error ).__name__}: {error})" )
            return

        if report is None:
            print( "[TestSuiteJob] preflight grants SKIPPED: this database is not one the matrix describes" )
            return
        lines = db_grants.report_lines( report )
        if not report[ "ok" ]:
            raise RuntimeError( "Merge-gate sweep preflight FAILED: the database roles lack grants the matrix requires.\n" + "\n".join( lines ) )
        print( f"[TestSuiteJob] ✓ preflight grants PASSED: {lines[ 0 ]}" )

    def _issue_suite_token( self, suites_to_run: List[ str ] ) -> Optional[ str ]:
        """
        Issue the per-run lineage token for this sweep when the INI switch is on.

        Requires:
            - suites_to_run is the expanded list of suite names this sweep will run

        Ensures:
            - returns None when the switch is off, and nothing is stored
            - otherwise returns a token bound to this job's id, expiring after the sum of the
              suites' budgets plus the module's slack
            - a failure to issue is printed and returns None: a missing token costs the children
              their lineage, and must not end the sweep
        """
        try:
            if not suite_run_token.token_enabled(): return None
            budget = sum( SUITE_TIMEOUTS_SECONDS.get( s, SUITE_TIMEOUT_DEFAULT_SECONDS ) for s in suites_to_run )
            return suite_run_token.issue( self.id_hash, budget + suite_run_token.EXPIRY_SLACK_SECONDS )
        except Exception as error:
            print( f"[TestSuiteJob] WARNING: suite token not issued ({type( error ).__name__}); children lose their lineage" )
            return None

    def _suite_token_env( self ) -> Dict[ str, str ]:
        """The token as a one-entry environment, or empty when none was issued."""
        return { } if self._suite_token is None else { suite_run_token.TOKEN_ENV_NAME: self._suite_token }

    def _reset_state_between_suites( self, prev_suite: str, next_suite: str ) -> None:
        """
        Hard-reset the shared test DB at the seam between two suites.

        Requires:
            - prev_suite / next_suite name the adjacent suites (logging only)

        Ensures:
            - on lupin_db_test: non-protected users deleted + residue TRUNCATEd
              (incl. refresh_tokens); protected companion rows survive
            - job_history keeps its pending rows scheduled in the future (the rule of
              cosa.rest.job_history_cleanup); every other row goes, the sweep's own included
            - on any other DB: no destructive op; logs the skip
            - a reset failure raises BetweenSuiteResetError and stops the sweep: a
              suite on an unreset database reports on the previous suite's rows, so
              the sweep stops before the next suite runs

        Raises:
            - BetweenSuiteResetError if the delete or the truncate fails

        The merge-gate sweep runs suites back-to-back on one shared :8000 DB (lupin_db_test). Without a reset here, the
        earlier suite's residue survives into the next suite's auth fixtures. Notably, `refresh_tokens` keeps a
        duplicate jti that collides with the login "Token already exists" 500, which caused the e2e to integration
        flood. A literal container bounce is impossible from inside this job, because the job would kill itself. So the
        equivalent isolation is an in-process residue truncate against the hot-swapped test engine.

        Safety mirrors clean_test_db: it refuses to touch anything but lupin_db_test. When the live engine is not the
        test DB, for example a multi-suite run submitted against the :7999 dev server, the reset is a logged no-op,
        never a destructive op on dev data.
        """
        from cosa.rest.db import database as db_module
        from cosa.rest.job_history_cleanup import clean_job_history
        from sqlalchemy import text

        try:
            engine = db_module.engine
            db_url = str( engine.url )
            if "lupin_db_test" not in db_url:
                print( f"[TestSuiteJob] between-suites reset SKIPPED ({prev_suite}->{next_suite}): "
                       f"engine is not lupin_db_test — no destructive op off the test DB" )
                return

            table_list = ", ".join( self._BETWEEN_SUITE_TRUNCATE_TABLES )
            with engine.begin() as conn:
                conn.execute( text( "DELETE FROM users WHERE NOT is_protected" ) )
                conn.execute( text( f"TRUNCATE TABLE {table_list}" ) )
                kept = clean_job_history( conn )
            print( f"[TestSuiteJob] ✓ between-suites DB reset ({prev_suite}->{next_suite}): "
                   f"non-protected users + residue cleared on lupin_db_test ({table_list}); "
                   f"job_history cleared except {len( kept )} pending job(s) scheduled ahead" )

        except Exception as reset_err:
            print( f"[TestSuiteJob] between-suites reset FAILED ({prev_suite}->{next_suite}): {reset_err}" )
            raise BetweenSuiteResetError(
                f"between-suites reset failed ({prev_suite}->{next_suite}); stopping the sweep so "
                f"{next_suite} does not run on {prev_suite}'s rows: {reset_err}"
            ) from reset_err

    def _attest_tier_run( self, suite_type: str, result: Dict, started_at: str ) -> None:
        """
        Append a durable, tamper-evident record that this tier ran.

        Requires:
            - result is a `_run_suite` return dict, or None when `_run_suite`
              raised and the exception is escaping
            - started_at is an ISO timestamp taken before the run

        Ensures:
            - a None result is attested as an escaped run rather than skipped:
              exit_code 1, errors 1, and an `error` naming the escape. A crashed
              tier that leaves no receipt is the hole this record exists to
              close, and it is the outcome most worth recording.
            - appends one chained record to the ledger under the `io/` bind mount
            - never raises: a failure to record must not fail the tier it records.
              An attestation that can abort the run would delete the evidence in
              the very case it exists for.
            - prints the failure rather than swallowing it, because a silent recorder is
              indistinguishable from one that was never wired
        """
        try:
            from cosa.agents.test_suite import attestation

            if result is None:
                result = {
                    "passed" : 0, "failed" : 0, "skipped" : 0, "errors" : 1,
                    "exit_code" : 1,
                    "error"     : "_run_suite raised and the exception escaped — see the job's own error",
                }

            attestation.append_attestation(
                result       = result,
                suite        = suite_type,
                job_id       = self.id_hash,
                started_at   = started_at,
                finished_at  = cu.get_current_datetime_iso(),
                project_root = self._attestation_project_root(),
            )
        except Exception as e:
            print( f"[TestSuiteJob] WARNING: tier-run attestation FAILED for {suite_type}: "
                   f"{type( e ).__name__}: {e} — the run itself is unaffected, but this "
                   f"run has NO durable receipt (row 691d49db)" )

    def _attestation_project_root( self ):
        """
        The project root the ledger hangs off, honoring a pinned artifact dir.

        Ensures:
            - returns None in production, so `attestation` resolves the real root
            - returns the pinned dir's parent chain when a test has redirected
              `_ARTIFACT_DIR`, so an attestation never lands in the live ledger
              from a test — the same fail-closed contract `artifact_root()` has
        """
        if self._ARTIFACT_DIR is None: return None
        return self._ARTIFACT_DIR

    def _repo_gate_command( self, suite_type: str, project_root: str ):
        """
        Build the command that runs one gate of a repo other than Lupin.

        Requires:
            - self.repo is not DEFAULT_REPO; suite_type is one of its merge gates

        Ensures:
            - returns ( cmd, None ): run-repo-gate.sh with the repo, the gate, the commit, the base when set, and a
              run folder of this job's own under the artifact root, where the reuse gate writes refusals.jsonl
            - pytest_args are not passed, and no junit file is asked for, because no gate is a pytest run
        """
        run_dir = self._artifact_path( f"{self.id_hash}-{self.repo}-{suite_type}" )
        cmd     = [ "bash", os.path.join( project_root, REPO_GATE_SCRIPT ), "--repo", self.repo, "--gate", suite_type,
                    "--run-dir", run_dir, "--ref", self.repo_ref ] + ( [ "--base", self.repo_base ] if self.repo_base else [] )
        return cmd, None

    def _suite_command( self, suite_type: str, project_root: str ):
        """
        Build the command that runs one of Lupin's own suites.

        Ensures:
            - returns ( cmd, junit_xml_path ), junit_xml_path None for a runner that is not pytest
            - returns the result dict of a failed run when the suite name or its script is unknown
        """
        script_rel = SUITE_SCRIPTS.get( suite_type )
        if not script_rel:
            return {
                "passed"    : 0,
                "failed"    : 0,
                "skipped"   : 0,
                "errors"    : 0,
                "exit_code" : 1,
                "log_path"  : None,
                "duration"  : 0.0,
                "error"     : f"Unknown suite type: {suite_type}",
            }

        script_path = os.path.join( project_root, script_rel )

        if not os.path.exists( script_path ):
            return {
                "passed"    : 0,
                "failed"    : 0,
                "skipped"   : 0,
                "errors"    : 0,
                "exit_code" : 1,
                "log_path"  : None,
                "duration"  : 0.0,
                "error"     : f"Script not found: {script_path}",
            }

        # Build command — pass through extra pytest args, never use --bg
        # Strip --bg: harmful when running as a subprocess (detaches, breaks tracking)
        sanitized_args = [ arg for arg in self.pytest_args if arg != "--bg" ]
        if len( sanitized_args ) < len( self.pytest_args ):
            print( f"[TestSuiteJob] WARNING: Stripped --bg flag from pytest_args (harmful for subprocess-tracked runs)" )

        # Append per-suite extra pytest args from INI (Phase 6 / Cluster B fix
        # for 2026-04-30 post-mortem). The smoke suite needs --auto-proxy +
        # --cost-cap-usd to satisfy the pre_run_hook of the two live_smoke
        # tests (test_presentation_live_smoke, test_research_to_presentation_
        # live_smoke); other suites are empty by default. The INI key shape is
        # "test suite {suite_type} extra pytest args" — empty / missing is OK.
        # `src/tests/smoke/conftest.py` registers --auto-proxy / --cost-cap-usd
        # / --no-confirm / --group / --scenario-id so pytest accepts the flags
        # without erroring; the actual flag values are consumed by each test's
        # own argparse (see the argparse setup in live_pipeline_base.py).
        try:
            from cosa.config.configuration_manager import ConfigurationManager
            extra_args_cfg = ConfigurationManager(
                env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS"
            )
            extra_args_raw = extra_args_cfg.get(
                f"test suite {suite_type} extra pytest args",
                default="",
                return_type="string"
            )
            if extra_args_raw:
                extra_args = [ a for a in extra_args_raw.split() if a.strip() ]
                if extra_args:
                    sanitized_args = sanitized_args + extra_args
                    if self.debug:
                        print( f"[TestSuiteJob] Appended per-suite extra args for "
                               f"'{suite_type}': {extra_args}" )
        except Exception as e:
            # ConfigurationManager unavailable — log and continue with the
            # caller-supplied args only. This is a best-effort augmentation;
            # failure to read the INI must not block the suite.
            print( f"[TestSuiteJob] WARNING: Could not load extra pytest args "
                   f"for '{suite_type}' suite from INI: {e}" )

        # Recording flags come from the job, after the caller's args were validated; the folder is
        # one this job alone uses, because pytest-playwright empties it at session start.
        sanitized_args = sanitized_args + demo_recording.suite_args( self._demo_plan, suite_type )

        # Inject --junit-xml for structured result parsing (no brittle regex).
        # Gated by SUITES_SUPPORTING_JUNIT_XML — non-pytest runners (e.g. the
        # websocket async orchestrator) will error at arg-parse if this flag
        # is appended, killing the subprocess before any tests run.
        if suite_type in SUITES_SUPPORTING_JUNIT_XML:
            junit_xml_path = self._artifact_path(
                f"{suite_type}-junit-{datetime.now().strftime( '%Y%m%d-%H%M%S' )}.xml"
            )
            sanitized_args += [ f"--junit-xml={junit_xml_path}" ]
        else:
            junit_xml_path = None  # _parse_junit_xml(None) returns zero-counts without raising

        cmd = [ "bash", script_path ] + sanitized_args
        return cmd, junit_xml_path

    def _run_suite( self, suite_type: str, project_root: str ) -> Dict:
        """
        Run a single test suite via subprocess.

        Uses subprocess.Popen with a poll loop to support cancellation.
        Does not use the --bg flag, because the AgenticJob is the background runner.

        Requires:
            - suite_type is "integration" or "e2e"
            - project_root is a valid directory path

        Ensures:
            - Returns dict with passed/failed/skipped/errors/exit_code/log_path/duration
            - Subprocess is terminated if cancellation requested

        Args:
            suite_type: Type of test suite ("integration" or "e2e")
            project_root: Absolute path to project root

        Returns:
            dict: Test results with keys: passed, failed, skipped, errors, exit_code, log_path, duration
        """
        built = self._suite_command( suite_type, project_root ) if self.repo == DEFAULT_REPO else self._repo_gate_command( suite_type, project_root )
        if isinstance( built, dict ): return built
        cmd, junit_xml_path = built

        if self.debug: print( f"[TestSuiteJob] Running: {' '.join( cmd )}" )

        start_time = time.monotonic()

        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=project_root,
                text=True,
                # Own process group (bug 8b93bcf5): terminate() reaches only the
                # direct child, so a grandchild survives the kill and keeps the
                # inherited stdout pipe open. One group = one signal, whole tree.
                start_new_session=True,
                env={
                    **os.environ,
                    "LUPIN_ROOT"          : project_root,
                    "LUPIN_TEST_PORT"     : os.environ.get( "PORT", "7999" ),
                    # When the runner executes inside lupin-rest-test, the server
                    # lives on internal port 7999 (host :8000 mapping is inaccessible
                    # from within the container). Honor any caller-set value first.
                    "LUPIN_TEST_BASE_URL" : os.environ.get( "LUPIN_TEST_BASE_URL", f"http://localhost:{os.environ.get( 'PORT', '7999' )}" ),
                    # Lineage token (bug 3a14292b): this sweep's own id_hash, exposed to
                    # the pytest subprocess so any child job it spawns (e.g. a swe_team
                    # dry-run via POST /api/v2/submit) can echo it back as
                    # parent_id_hash. The consumer's Gate B then admits those children
                    # THROUGH the monopoly intake hold instead of starving them. Always
                    # injected — harmless when this sweep is not monopolize (Gate B never
                    # fires, so nothing consults it). LUPIN_TEST_ prefix matches the
                    # subprocess env-allowlist convention.
                    "LUPIN_TEST_MONOPOLIZE_PARENT_ID" : self.id_hash,
                    # Caller-supplied env (allowlist-filtered in __init__) overrides defaults.
                    **self.env_vars,
                    # Turns on the E2E action timeline for a recording suite.
                    **demo_recording.suite_env( self._demo_plan, suite_type ),
                    # The tiers this job left out of an "all", for the coverage gate: without the unit tier's data it
                    # answers inconclusive. After **self.env_vars so a caller cannot clear it.
                    "LUPIN_TEST_TIERS_NOT_RUN" : ",".join( self.suites_not_run ),
                    # 🔴 PROVENANCE — DELIBERATELY AFTER **self.env_vars, so a caller cannot
                    # overwrite it (row 224fbb68). Everything above is a default a caller may
                    # override; this is a FACT about who ran the suite, and a run that can
                    # relabel itself provides no provenance at all.
                    #
                    # Why it exists: the paired-run test (no longer in the tree) read this variable, defaulting to
                    # the string "unknown-caller", and stamped it into the paired-run artifact. Krishna measured that nothing
                    # in the tree ever set that variable — no runner, no script, no compose file
                    # — so `written_by` had been "unknown-caller" on every artifact ever written.
                    # The dump function's own docstring calls that value the tell that nothing
                    # identified itself as a real run; the tell could never fire, and a previous
                    # session nearly read a scaffold artifact as a real result.
                    #
                    # The LUPIN_TEST_ prefix is already inside _ENV_VAR_ALLOWED_PREFIXES, so the
                    # plumbing to carry it existed and was simply unused.
                    "LUPIN_TEST_SUITE_JOB_ID" : self.id_hash,
                    # The per-run lineage token (row 8d4a5a59), also AFTER **self.env_vars so a
                    # caller cannot replace it. Present only while a token is issued. The name
                    # keeps a credential word, which is what makes the redaction layer hunt its
                    # value in test output; a unit test pins that.
                    **self._suite_token_env(),
                }
            )

            # Per-suite timeout (seconds)
            timeout_secs = SUITE_TIMEOUTS_SECONDS.get( suite_type, SUITE_TIMEOUT_DEFAULT_SECONDS )
            if self.debug: print( f"[TestSuiteJob] {suite_type} timeout: {timeout_secs}s" )

            # Bug 8b93bcf5 defect 2 — DRAIN STDOUT ON A SEPARATE THREAD.
            #
            # This loop used to call process.stdout.readline() inline. readline()
            # on a pipe BLOCKS until a newline or EOF, so both the timeout check
            # and the cancellation check below were reachable only BETWEEN lines.
            # A child that went quiet parked the loop inside readline() and
            # neither could fire until it spoke again. Measured live on
            # 2026-07-26: the smoke tier ran ~9 minutes past its 3600s budget,
            # because --auto-proxy smoke is dominated by real LLM round-trips and
            # its silences are long BY DESIGN. Cancellation inherited the same
            # deafness, in exactly the case where someone reaches for cancel.
            #
            # A reader thread + a queue with a short get() timeout puts the loop's
            # OWN clock in charge: both checks now run at least every
            # STDOUT_POLL_INTERVAL_SECONDS no matter how silent the child is.
            # subprocess.run(timeout=) is not a drop-in — this loop needs the
            # stdout incrementally for the log.
            stdout_queue = queue.Queue()

            def _drain_stdout( pipe, q ):
                try:
                    for drained in iter( pipe.readline, "" ):
                        q.put( drained )
                except BaseException as reader_exc:                          # noqa: BLE001 — see below
                    # A crash in HERE must not look like a clean EOF. Before the
                    # reader thread existed, readline() ran inline and any failure
                    # hit _run_suite's `except Exception`, returning errors=1 /
                    # exit_code=1. Moving it to a thread made the exception die
                    # unraisable and `finally` post the EOF sentinel, so the poll
                    # loop fell through to exit_code = process.returncode = 0 and
                    # reported a crashed tier as A SUCCESS (0 passed, 0 failed,
                    # 0 errors, exit 0) — strictly worse than the 0/0/0/1 that
                    # bug 8b93bcf5 was filed about, because it reads as green.
                    # BaseException, not Exception: a KeyboardInterrupt or
                    # SystemExit in the reader is still a lost stdout stream, and
                    # silently reporting success for one is the defect either way.
                    q.put( _StdoutReaderCrash( reader_exc, tb_mod.format_exc() ) )
                finally:
                    q.put( None )   # EOF sentinel — distinct from "nothing yet"

            reader_thread = threading.Thread(
                target = _drain_stdout, args=( process.stdout, stdout_queue ), daemon=True
            )
            reader_thread.start()

            # Poll loop for cancellation support + timeout enforcement
            stdout_lines  = []
            stdout_at_eof = False
            while True:
                # Check for cancellation
                if self._cancel_requested:
                    # Same group kill as the timeout path (bug 8b93bcf5). A cancel
                    # that leaves the grandchild running would report "Cancelled"
                    # while the work carries on holding the monopolize server —
                    # the worst of both outcomes, and silent.
                    self._terminate_process_group( process )
                    duration = time.monotonic() - start_time
                    return {
                        "passed"    : 0,
                        "failed"    : 0,
                        "skipped"   : 0,
                        "errors"    : 0,
                        "exit_code" : -1,
                        "log_path"  : None,
                        "duration"  : duration,
                        "error"     : "Cancelled by user",
                    }

                # Check for timeout
                elapsed = time.monotonic() - start_time
                if elapsed > timeout_secs:
                    print( f"[TestSuiteJob] TIMEOUT: {suite_type} exceeded {timeout_secs}s, killing process" )
                    self._terminate_process_group( process )

                    # Drain what the reader thread has already queued, so the tail
                    # captured in the synthetic failure reflects reality.
                    #
                    # This used to be `process.stdout.read()` — a BLOCKING read to
                    # EOF, which returns only once EVERY descriptor holding the
                    # pipe's write end is closed. terminate() signals the direct
                    # child only, so any surviving grandchild keeps that pipe open
                    # and the drain waits for IT. Measured: a suite script running
                    # `sleep 30` returned 30.0s after a 1s budget — the kill was
                    # punctual, the RETURN was not. Bounded queue drain instead;
                    # the reader thread owns the pipe and nothing else reads it.
                    drain_deadline = time.monotonic() + STDOUT_DRAIN_BUDGET_SECONDS
                    while time.monotonic() < drain_deadline:
                        try:
                            leftover = stdout_queue.get_nowait()
                        except queue.Empty:
                            break
                        if leftover is None:
                            break
                        if isinstance( leftover, _StdoutReaderCrash ):
                            # This path is already returning a timeout/kill verdict
                            # (exit_code -2, errors +1), so it must NOT raise and
                            # convert a measured timeout into an exception. But the
                            # marker is not a log line either — appending it would
                            # put a repr into the saved stdout. Record and continue
                            # draining.
                            stdout_lines.append(
                                f"\n[TestSuiteJob] stdout reader thread died: "
                                f"{type( leftover.exc ).__name__}: {leftover.exc}\n"
                            )
                            continue
                        stdout_lines.append( leftover )

                    stdout_text = "".join( stdout_lines )
                    log_path    = self._write_stdout_log( suite_type, stdout_text )
                    tail_text   = "".join( stdout_lines[ -40: ] ).strip()

                    # Bug 8b93bcf5: a killed tier used to report 0/0/0/1, which is
                    # indistinguishable from a tier that never ran — while sitting
                    # on results it had already produced. Recover what the progress
                    # output still holds, and say plainly that it is partial.
                    recovered = self._parse_pytest_progress_stdout( "".join( stdout_lines ) )
                    if recovered is None:
                        partial_note = "no pytest progress output was recognized, so NO partial results could be recovered"
                        p_passed = p_failed = p_skipped = p_errors = 0
                    else:
                        p_passed  = recovered[ "passed"  ]
                        p_failed  = recovered[ "failed"  ]
                        p_skipped = recovered[ "skipped" ]
                        p_errors  = recovered[ "errors"  ]
                        partial_note = (
                            f"PARTIAL results recovered from progress output: "
                            f"{p_passed} passed, {p_failed} failed, {p_errors} errors, "
                            f"{p_skipped} skipped across {len( recovered[ 'partial_files' ] )} files. "
                            f"FILE-level only — compact pytest output carries no test node-id, "
                            f"and the run was killed before the summary block, so no per-test "
                            f"name or traceback exists to recover."
                        )
                    print( f"[TestSuiteJob] {suite_type}: {partial_note}" )

                    return {
                        "passed"          : p_passed,
                        "failed"          : p_failed,
                        "skipped"         : p_skipped,
                        # +1 for the timeout itself, so a tier that was killed can
                        # never report a clean bill regardless of what it recovered.
                        "errors"          : p_errors + 1,
                        "exit_code"       : -2,
                        "log_path"        : log_path,
                        "duration"        : elapsed,
                        "error"           : f"Timeout: {suite_type} exceeded {timeout_secs}s — {partial_note}",
                        "failure_details" : [ self._synth_failure_detail(
                            suite_type     = suite_type,
                            name           = "timeout",
                            elapsed        = elapsed,
                            message        = f"Subprocess killed after {timeout_secs}s budget (actual {elapsed:.1f}s). {partial_note}",
                            traceback_text = tail_text,
                        ) ],
                    }

                # Read whatever the drain thread has produced. The get() timeout is
                # what bounds how long this loop can be away from its own checks.
                try:
                    line = stdout_queue.get( timeout=STDOUT_POLL_INTERVAL_SECONDS )
                except queue.Empty:
                    line = ""
                else:
                    if line is None:
                        stdout_at_eof = True
                        line = ""
                    elif isinstance( line, _StdoutReaderCrash ):
                        # Raise on the MAIN path so _run_suite's `except Exception`
                        # sees it — that handler is what turns a crash into
                        # errors=1 / exit_code=1 / an error string. Swallowing it
                        # here would restore the exact silence this marker exists
                        # to break.
                        raise RuntimeError(
                            f"stdout reader thread died: {type( line.exc ).__name__}: {line.exc}\n\n{line.tb}"
                        ) from line.exc
                    else:
                        stdout_lines.append( line )
                        if self.verbose: print( line, end="" )

                # Finished only when stdout hit EOF AND the process has exited.
                # Requiring BOTH matters: EOF alone can precede exit, and exit
                # alone can leave buffered lines undrained — breaking on either
                # one by itself truncates the log this job exists to preserve.
                if stdout_at_eof and process.poll() is not None:
                    break

            duration  = time.monotonic() - start_time
            exit_code = process.returncode
            stdout    = "".join( stdout_lines )

            # Write captured stdout to a log file (always, regardless of --bg mode)
            # This ensures crash output is always available for post-mortem diagnosis
            log_path = self._write_stdout_log( suite_type, stdout )

            # Parse structured junit-xml report (falls back to zeros if file missing)
            parsed = self._parse_junit_xml( junit_xml_path )
            # The junit-xml file is left on disk: removing it was switched off while an empty failures array was debugged, and has not been re-enabled.

            # WG-7 (2026-04-28): For non-pytest suites (websocket today), the
            # junit-xml path is None, so _parse_junit_xml returned zero counts.
            # Fall back to parsing the runner's stdout summary so we don't
            # mis-classify a 50/50 PASS as FAIL with metrics 0/0/0/0.
            if junit_xml_path is None and parsed[ "passed" ] == 0 and parsed[ "failed" ] == 0:
                fallback = self._parse_non_pytest_stdout( suite_type, stdout )
                if fallback is not None:
                    parsed.update( fallback )

            # The coverage gate prints no counts, so its exit code is its result: 0 passed, 1 floor or frame breach. Exits
            # 2, 3, 4 and 6 produced no trustworthy number, so they keep zero counts and read as not executed.
            if suite_type == "coverage" and exit_code in ( 0, 1 ):
                parsed[ "passed" if exit_code == 0 else "failed" ] = 1

            # Deselect count is stdout-only (junit-xml counts selected tests
            # only), so a -k/-m slice would otherwise read as a full pass
            # (row f3beb6d5). Kept SEPARATE from not_executed — deselection is
            # intentional scoping, not a tier that failed to run.
            parsed[ "deselected" ] = self._parse_deselected( stdout )

            parsed[ "exit_code" ] = exit_code
            parsed[ "log_path" ]  = log_path
            parsed[ "duration" ]  = duration

            # Row 1a11fe96: c8's threshold miss lives only in stdout, never in the counts.
            parsed[ "coverage_threshold_failures" ] = (
                self._parse_c8_threshold_failures( stdout ) if suite_type == "typescript" else []
            )

            # A collection error is SILENCE, not a red (row bc83f2df). Detect it from
            # the exit code, which is the only signal that survives BOTH shapes: an error
            # in a test module writes a junit (and used to read as FAILED), while an error
            # in a conftest writes no junit and fires no pytest hook at all, so nothing
            # in-process can see it. Failing soft on purpose — a diagnostic must never be
            # able to change a suite's outcome by raising.
            try:
                from cosa.utils.pytest_collection_diagnosis import diagnose
                parsed[ "collection_diagnosis" ] = diagnose( exit_code, stdout )
            except Exception as e:
                parsed[ "collection_diagnosis" ] = None
                if self.debug: print( f"[TestSuiteJob] collection diagnosis unavailable: {e!r}" )

            # The exit code is part of the verdict: a non-zero exit is never a pass. Counts alone read green when a run stops
            # early, or when src/conftest.py sets status 1 for a blocked network call or missing local data. So count one
            # error when nothing else is red. Exit 1 is a failed run, 2 interrupted, 3 internal error, 4 usage error, 5 no
            # tests, above 128 or negative killed by a signal. A run with no counts, a tier that did not run and a coverage
            # miss are already not a pass, and keep their own verdict.
            if ( exit_code != 0
                 and parsed[ "passed" ] + parsed[ "skipped" ] > 0
                 and parsed[ "failed" ] + parsed[ "errors" ] == 0
                 and parsed.get( "not_executed", 0 ) == 0
                 and not parsed[ "coverage_threshold_failures" ] ):
                parsed[ "errors" ] = 1
                parsed[ "error" ]  = f"the run did not finish cleanly: exit {exit_code}"

            # Capture stdout tail when subprocess crashed with no test output
            total_found = parsed[ "passed" ] + parsed[ "failed" ] + parsed[ "skipped" ] + parsed[ "errors" ]
            if exit_code != 0 and total_found == 0:
                tail_lines  = stdout_lines[ -20: ] if stdout_lines else [ "(no output captured)" ]
                parsed[ "startup_crash_output" ] = "".join( tail_lines ).strip()

            if self.debug:
                print( f"[TestSuiteJob] {suite_type} finished: exit={exit_code}, "
                       f"passed={parsed[ 'passed' ]}, failed={parsed[ 'failed' ]}, "
                       f"duration={duration:.1f}s" )

            return parsed

        except Exception as e:
            duration = time.monotonic() - start_time
            tb_text  = tb_mod.format_exc()

            # Best-effort: persist whatever stdout we managed to capture before
            # the exception so post-mortem is possible. stdout_lines may be
            # undefined if Popen itself failed — guard accordingly.
            try:
                stdout_so_far = "".join( stdout_lines )
            except NameError:
                stdout_so_far = ""
            log_path = self._write_stdout_log( suite_type, stdout_so_far )

            return {
                "passed"          : 0,
                "failed"          : 0,
                "skipped"         : 0,
                "errors"          : 1,
                "exit_code"       : 1,
                "log_path"        : log_path,
                "duration"        : duration,
                "error"           : str( e ),
                "failure_details" : [ self._synth_failure_detail(
                    suite_type     = suite_type,
                    name           = "exception",
                    elapsed        = duration,
                    message        = f"{type( e ).__name__}: {e}",
                    traceback_text = tb_text,
                ) ],
            }

    # ── artifact root: ONE knob, so the three paths cannot be moved apart ──────
    #
    # Row fd0cd863. Before this, the symlink map held absolute paths while
    # `actual_log` and `junit_xml_path` hardcoded "/tmp/" independently. A test could
    # therefore redirect the SYMLINK and still write the real FILE into the live
    # artifact directory — and that is exactly what happened:
    #
    #     /tmp/integration-latest.log  ->  line-1 line-2 line-3 line-4 line-5 line-6
    #     /tmp/unit-20260727-185252.log -> "first run"
    #
    # Fixture strings, in the path a human triaging a scheduled run reads. Not absent
    # — present and WRONG, with a plausible timestamped name and a correctly-rotated
    # symlink. A partial isolation seam is worse than none, because it reads as done.
    #
    # ⇒ Everything derives from _ARTIFACT_DIR. Redirect it and the log file, the
    # symlink and the junit XML all move together; there is no way to move one and
    # forget another, which is the failure this replaces.
    # ⚠️ None means "resolve the durable root at call time", NOT "/tmp". Kept as a
    # sentinel rather than an eagerly-resolved string because `artifact_root()` FAILS
    # CLOSED under pytest (attestation.py, commit `c29beb07`): resolving it at class-
    # definition time would fire that refusal at IMPORT, taking down every test that
    # merely imports this module. A test redirects it by setting this attribute to a
    # tmp_path — which is what the autouse `_isolate_artifact_root` fixture does.
    _ARTIFACT_DIR = None

    _LOG_BASENAMES = {
        "unit"         : "unit-latest.log",
        "typescript"   : "typescript-latest.log",
        "smoke"        : "smoke-latest.log",
        "smoke_direct" : "smoke-direct-latest.log",
        "pytest_direct": "pytest-direct-latest.log",
        "websocket"    : "websocket-latest.log",
        "integration"  : "integration-latest.log",
        "e2e"          : "e2e-ui-latest.log",
        # ADDED 2026-09-14 with the e2e halves (row 2818dad7). One basename per half: the
        # halves run back to back in one job, and a shared name would leave "latest" pointing
        # at half B with half A's log reachable only by timestamp.
        "e2e_a"        : "e2e-ui-half-a-latest.log",
        "e2e_b"        : "e2e-ui-half-b-latest.log",
        "all"          : "all-tests-latest.log",
        # ADDED 2026-08-29 with the coverage gate (row e2099400). Caught by
        # test_every_runnable_suite_can_write_a_stdout_log, which is the whole point of
        # that test: a suite absent from this map has its stdout silently discarded, and
        # a coverage gate that fails with no log on disk explains nothing about WHY.
        "coverage"     : "coverage-gate-latest.log",
        # ADDED 2026-09-09 with the typecheck gate (row 7bc67019). Caught by the same test
        # that caught "coverage" — which is now three suites in a row that this guard, not
        # the author, remembered. The gate is 3 seconds and its whole output is the reason a
        # branch is red; discarding that stdout would leave the FIRST step of the pyramid as
        # the one that explains itself least.
        "typecheck"    : "typecheck-gate-latest.log",
        # ADDED 2026-09-18 with the stylelint gate (row d3d4a18c). Its stdout names every
        # offending file:line:col, and it is the only record a non-pytest gate produces.
        "stylelint"    : "stylelint-gate-latest.log",
        # The doclint gate (row 2c48c717). Its stdout names every
        # finding as file:line: rule, and that is the only record this gate produces.
        "doclint"      : "doclint-gate-latest.log",
        # The reuse gate (Plan 3 step C3). Its stdout names every refused outcome line and every definition with none.
        "reuse"        : "reuse-gate-latest.log",
        # The docker smoke step. Its stdout names each skipped test with the reason, and that is the
        # only record this step produces.
        "docker_smoke" : "docker-smoke-gate-latest.log",
        # ⚠️ ADDED 2026-08-28. These three are registered in SUITE_SCRIPTS and were
        # MISSING here, and a suite absent from this map has its stdout silently thrown
        # away: `_write_stdout_log` no-ops on a falsy basename, so the run's only
        # explanation of itself never reaches disk.
        #
        # Measured the same day: a v2_eval run failed in 2.5 seconds. The report said
        # "0 passed, 1 failed" with no reason, the remediation snapshot carried
        # `failures: []`, and the container log held only the notify traffic. There was
        # no artifact anywhere naming what went wrong — the run had an explanation and
        # this dict discarded it.
        #
        # It bites the NON-pytest suites hardest, which is the reverse of harmless: they
        # have no junit-xml to fall back on, so stdout is the ONLY record they produce.
        "presentation" : "presentation-latest.log",
        "cosa"         : "cosa-latest.log",
        "v2_eval"      : "v2_eval-latest.log",
    }

    # Every suite that can be RUN must be able to explain itself. Kept next to the map
    # so the next suite registration trips the test rather than the operator.
    _SUITES_EXEMPT_FROM_STDOUT_LOG = frozenset()

    @classmethod
    def _log_symlink_path( cls, suite_type: str ) -> Optional[ str ]:
        """
        Canonical latest-log symlink path for a suite.

        Ensures:
            - returns the absolute canonical symlink path for a known suite
            - returns None for an unknown suite (callers treat that as a no-op)
        """
        basename = cls._LOG_BASENAMES.get( suite_type )
        return cls._artifact_path( basename ) if basename else None

    @classmethod
    def _artifact_dir( cls ) -> str:
        """
        The one place the artifact root is resolved.

        Ensures:
            - returns `cls._ARTIFACT_DIR` when a test (or an operator) has pinned it
            - otherwise resolves the durable root via attestation.artifact_root(), which
              raises under pytest when no root was pinned, so a test cannot reach the
              real directory through any call path, computed or literal

        The root is resolved lazily, per call. An eager module- or class-level resolution would trigger that refusal
        at import and take down every test that imports this file.
        """
        root = cls._ARTIFACT_DIR
        if root is None:
            from cosa.agents.test_suite.attestation import artifact_root
            root = artifact_root()
        # CREATE IT — and note WHERE this line is. Because every artifact path resolves
        # through here, one mkdir covers the log file, the symlink, the junit XML AND the
        # except handler's retry. Patching the call sites would have needed three.
        #
        # `/tmp` always existed, so no writer ever needed a mkdir. Moving the root to
        # io/test-suite/artifacts/ replaced a path that is always there with one that must
        # be created, and the first real tier run died on it (ts-102267b8, 311s):
        #     FileNotFoundError: /var/lupin/io/test-suite/artifacts/unit-20260727-201637.log
        # It then failed a SECOND time inside _run_suite's except handler, which calls
        # _write_stdout_log again — so the exception escaped instead of returning the error
        # dict. A handler that re-invokes what just failed turns one failure into an escape.
        #
        # ⚠️ NO UNIT TEST COULD HAVE CAUGHT THIS. The autouse isolation fixture pins
        # _ARTIFACT_DIR to pytest's `tmp_path`, WHICH ALWAYS EXISTS — a fixture that hands
        # you a working precondition cannot detect a missing one. That is a whole class,
        # not one case. The regression tests pin the root to a path that does NOT exist.
        os.makedirs( root, exist_ok=True )
        return root

    @classmethod
    def _artifact_path( cls, filename: str ) -> str:
        """Ensures: returns `filename` resolved under the current artifact root."""
        return os.path.join( cls._artifact_dir(), filename )

    @classmethod
    def _write_stdout_log( cls, suite_type: str, stdout_text: str ) -> Optional[ str ]:
        """
        Persist captured subprocess stdout to a timestamped file and refresh the latest symlink.

        The canonical symlink is /tmp/<suite>-latest.log.

        Requires:
            - suite_type is a known SUITE_SCRIPTS key (unknown keys are a no-op)
            - stdout_text is a (possibly empty) string

        Ensures:
            - returns the absolute path of the written log, or None if nothing
              was written (unknown suite or empty text)
            - updates /tmp/<suite>-latest.log symlink atomically (unlink+symlink)
        """
        symlink_path = cls._log_symlink_path( suite_type )
        if not ( symlink_path and stdout_text ):
            return None
        import pathlib
        actual_log = cls._artifact_path(
            f"{suite_type}-{datetime.now().strftime( '%Y%m%d-%H%M%S' )}.log"
        )
        pathlib.Path( actual_log ).write_text( stdout_text )
        pathlib.Path( symlink_path ).unlink( missing_ok=True )
        pathlib.Path( symlink_path ).symlink_to( actual_log )
        return actual_log

    @staticmethod
    def _synth_failure_detail( suite_type: str, name: str, elapsed: float, message: str, traceback_text: str ) -> Dict:
        """
        Build one failure_details entry for a synthesized error (timeout, caught exception).

        It keeps the remediation snapshot's `failures` array from being empty when `errors > 0`. It matches the shape
        _parse_junit_xml produces for real testcase failure and error elements.
        """
        return {
            "classname" : f"TestSuiteJob.{suite_type}",
            "name"      : name,
            "time"      : f"{elapsed:.1f}",
            "type"      : "ERROR",
            "message"   : message,
            "traceback" : traceback_text or "(no output captured)",
        }

    @staticmethod
    def _parse_junit_xml( xml_path: str ) -> Dict:
        """
        Parse pytest junit-xml report for pass/fail/skip/error counts.

        Uses pytest's built-in --junit-xml output for structured, order-independent
        result extraction. No brittle regex parsing of text output.

        Requires:
            - xml_path is a file path (may not exist if pytest crashed before writing)

        Ensures:
            - Returns dict with passed, failed, skipped, errors keys (all int)
            - Returns zeros if file not found or unparseable

        Args:
            xml_path: Path to the junit-xml report file

        Returns:
            dict: Parsed counts with keys: passed, failed, skipped, errors, not_executed
        """
        result = {
            "passed"       : 0,
            "failed"       : 0,
            "skipped"      : 0,
            "errors"       : 0,
            "not_executed" : 0,   # tiers that never ran (multi-tier runners); 0 for pytest suites
            "deselected"   : 0,   # -k/-m slice size (row f3beb6d5); parsed from stdout, NOT this XML
        }

        # None path = suite is not pytest-backed (e.g. websocket). Skip parse,
        # return zero-counts. Caller already captured stdout via _write_stdout_log.
        if not xml_path:
            return result

        try:
            # Debug: check raw file content before parsing
            with open( xml_path, "r" ) as f:
                raw = f.read()
            print( f"[DEBUG _parse_junit_xml] file={xml_path}, size={len( raw )}, has_failure={'<failure' in raw}, has_error={'<error' in raw}" )

            # Use ET.fromstring() instead of ET.parse() — confirmed that ET.parse()
            # strips <failure> children in the live server process (CPython C accelerator issue)
            root      = ET.fromstring( raw )
            testsuite = root if root.tag == "testsuite" else root.find( "testsuite" )

            print( f"[DEBUG _parse_junit_xml] root.tag={root.tag}, testsuite={'found' if testsuite is not None else 'None'}" )

            if testsuite is not None:
                tests    = int( testsuite.get( "tests", 0 ) )
                failures = int( testsuite.get( "failures", 0 ) )
                errors   = int( testsuite.get( "errors", 0 ) )
                skipped  = int( testsuite.get( "skipped", 0 ) )

                result[ "passed" ]  = tests - failures - errors - skipped
                result[ "failed" ]  = failures
                result[ "skipped" ] = skipped
                result[ "errors" ]  = errors

                # Extract per-failure details for remediation snapshots
                # Use root (not testsuite) to find testcases across ALL <testsuite> children
                failure_details = []
                loop_count      = 0
                children_count  = 0
                for testcase in root.iter( "testcase" ):
                    loop_count += 1
                    failure_el = testcase.find( "failure" )
                    error_el   = testcase.find( "error" )
                    el         = failure_el if failure_el is not None else error_el
                    if el is not None:
                        children_count += 1
                    if loop_count <= 3 or el is not None:
                        print( f"[DEBUG] tc={testcase.get( 'name', '?' )[:40]}, children={[c.tag for c in testcase]}, failure_el={failure_el}, error_el={error_el}" )
                    if el is None:
                        continue
                    failure_details.append( {
                        "classname" : testcase.get( "classname", "" ),
                        "name"      : testcase.get( "name", "" ),
                        "time"      : testcase.get( "time", "" ),
                        "type"      : "FAILED" if failure_el is not None else "ERROR",
                        "message"   : el.get( "message", "" ),
                        "traceback" : ( el.text or "" ).strip(),
                    } )
                result[ "failure_details" ] = failure_details
                print( f"[DEBUG _parse_junit_xml] loop_count={loop_count}, children_found={children_count}, failure_details={len( failure_details )}" )
        except ( FileNotFoundError, ET.ParseError, ValueError ) as e:
            print( f"[DEBUG _parse_junit_xml] EXCEPTION caught: {type( e ).__name__}: {e}" )

        return result

    @staticmethod
    def _parse_node_tap_summary( stdout: str ) -> Optional[ Dict ]:
        """
        Parse the `node --test` `TAP` trailer counts emitted by the typescript suite.

        Requires:
            - stdout is the captured runner stdout (may be empty)

        Ensures:
            - returns passed/failed/skipped/errors when a `# pass` line is present
            - returns None when the trailer is absent, so the caller keeps its
              zero-count default and downstream classification is unchanged
            - counts the last trailer, so a nested `# pass` inside test output
              cannot shadow the run's real total

        Without this parser the typescript suite would land in the state the websocket suite once did. That is a green
        run classified as a failure with metrics 0/0/0/0, because no junit-xml exists to parse.

        Example:
            # tests 2245
            # pass 2245
            # fail 0
            # skipped 0
        """
        import re

        passed_matches = re.findall( r"^# pass (\d+)$",    stdout, re.MULTILINE )
        if not passed_matches:
            return None

        failed_matches  = re.findall( r"^# fail (\d+)$",    stdout, re.MULTILINE )
        skipped_matches = re.findall( r"^# skipped (\d+)$", stdout, re.MULTILINE )

        return {
            "passed"  : int( passed_matches[ -1 ] ),
            "failed"  : int( failed_matches[ -1 ] )  if failed_matches  else 0,
            "skipped" : int( skipped_matches[ -1 ] ) if skipped_matches else 0,
            "errors"  : 0,
        }

    @staticmethod
    def _parse_c8_threshold_failures( stdout: str ) -> List[ str ]:
        """
        Extract c8's coverage-threshold failures from the typescript runner's stdout.

        Requires:
            - stdout is the captured runner stdout (may be empty)

        Ensures:
            - returns each threshold `ERROR` line, stripped, in the order printed
            - returns [] when there is none, including a --report-only run, where
              c8 does not check thresholds and prints no `ERROR` line
            - never keys on the exit code, because reading it gave the 335/0/0 false positive

        run-typescript-tests.sh runs c8 with --check-coverage. A miss prints a line like
        `ERROR: Coverage for branches (99.75%) does not meet global threshold (100%)` and exits 1.
        The `TAP` counts stay green, so without this parser the job reports all_passed=True with threshold failures in
        its log.
        """
        import re

        return [
            m.group( 0 ).strip()
            for m in re.finditer( r"^ERROR: Coverage for .+ does not meet .*threshold.*$", stdout, re.MULTILINE )
        ]

    @staticmethod
    def _terminate_process_group( process ) -> None:
        """
        Kill the subprocess and everything it spawned.

        Requires:
            - process is a Popen started with start_new_session=True

        Ensures:
            - SIGTERM to the group, escalating to SIGKILL after a grace period
            - falls back to the plain process-level terminate/kill when the group
              is already gone (ProcessLookupError) or the platform has no killpg;
              a cleanup helper must never raise into the caller's error path,
              because the caller is already handling a failure

        The runner is `bash <script>`, and process.terminate() signals that bash alone. A script that does not exec
        into pytest leaves a grandchild holding the inherited stdout pipe, which outlives the kill. Then the tier's own
        budget stops governing the machine. Popen is started with start_new_session=True, which gives the child its own
        process group, so one signal reaches the whole tree.
        """
        stop_process_group( process )

    @staticmethod
    def _parse_deselected( stdout: str ) -> int:
        """
        Parse pytest's deselect count from captured stdout.

        Requires:
            - stdout is the captured runner stdout (may be empty)

        Ensures:
            - returns the deselected count when either form is present
            - returns 0 when neither is present (an unfiltered run)
            - prefers the collection form (the authoritative "/ M deselected /")
              when both are present; the two forms agree in practice

        The junit-xml carries no deselect information, because its `tests` attribute counts only what was selected.
        A `-k` or `-m` slice is therefore invisible to _parse_junit_xml, and a 5-of-692 run looks byte-identical to a
        full green. This recovers the slice size so cost_summary can flag the run as `filtered` and the report header
        can name the scope.

        Deselection is intentional scoping, not non-execution. The count returned here must never be routed into
        `not_executed`. That would red every filtered run, including the TFE landing and confirm runs. Those runs
        are meant to be filtered.

        Two pytest forms carry the count, and either one suffices.

        Example:
            collected 692 items / 687 deselected / 5 selected
            ============== 5 passed, 687 deselected in 23.08s ==============
        """
        collected = re.search( r"collected\s+\d+\s+items?\s*/\s*(\d+)\s+deselected", stdout )
        if collected:
            return int( collected.group( 1 ) )
        trailer = re.search( r"(\d+)\s+deselected", stdout )
        if trailer:
            return int( trailer.group( 1 ) )
        return 0

    @staticmethod
    def _parse_pytest_progress_stdout( stdout: str ) -> Optional[ Dict ]:
        """
        Recover per-file result counts from pytest's compact progress output.

        Requires:
            - stdout is the captured (possibly truncated) subprocess output

        Ensures:
            - returns a dict with passed/failed/skipped/errors counts plus a
              `partial_files` list of ( filename, chars ) for the reader
            - returns None when no progress line was recognized, because an empty parse
              must not read as "zero of everything", the indistinguishable-zeros failure
              this method exists to end

        --junit-xml is written only at session end. A tier killed by the timeout leaves no junit file, so
        _parse_junit_xml falls back to zeros. The tier would then publish "0 passed, 0 failed, 1 errors". That string is
        byte-identical to a tier that crashed at import, one whose script was missing, and one that collected nothing.
        It would hide failures the tier had already found.

        The progress line survives in captured stdout, so the counts are recoverable even though the junit file is not.

        This is a mitigation, not the fix. It recovers file-level resolution only. Compact mode never emits a test
        node-id, and a killed run never reaches the "short test summary info" block. So no per-test name and no
        traceback exist anywhere to recover. A reader learns "4 tests in this file failed" and cannot learn which four
        or why. Full per-test detail needs incremental capture, and pytest-reportlog is not installed in the test image.
        That is a separate change.

        Example:
            src/tests/smoke/test_alembic_....py FFF.F                    [  1%]
        """
        # Progress chars pytest emits in compact mode. 'x'/'X' are xfail/xpass and
        # count as neither pass nor failure, matching the junit parser's treatment.
        counts = { "passed": 0, "failed": 0, "skipped": 0, "errors": 0 }
        partial_files = []
        current_file  = None
        recognized    = False

        for raw in stdout.split( "\n" ):
            line = re.sub( r"\[\s*\d+%\]\s*$", "", raw ).rstrip()
            if not line.strip():
                continue
            m = re.match( r"^(\S+\.py)\s+(.*)$", line )
            if m:
                current_file = m.group( 1 )
                chars        = m.group( 2 )
            else:
                # A wrapped continuation carries progress chars with no filename.
                chars = line.strip()
                if current_file is None:
                    continue
            chars = chars.replace( " ", "" )
            # Anything outside the progress alphabet means this is not a progress
            # line (a banner, a traceback, a summary). Skip rather than guess —
            # miscounting a traceback as results would be worse than no recovery.
            if not chars or re.search( r"[^.FEsxX]", chars ):
                continue
            recognized = True
            counts[ "passed"  ] += chars.count( "." )
            counts[ "failed"  ] += chars.count( "F" )
            counts[ "errors"  ] += chars.count( "E" )
            counts[ "skipped" ] += chars.count( "s" )
            partial_files.append( ( current_file, chars ) )

        if not recognized:
            return None
        counts[ "partial_files" ] = partial_files
        return counts

    @staticmethod
    def _parse_non_pytest_stdout( suite_type: str, stdout: str ) -> Optional[ Dict ]:
        """
        Parse a non-pytest suite runner's stdout into pytest-compatible counts.

        Requires:
            - suite_type is a known suite name
            - stdout is the captured stdout string (may be empty)

        Ensures:
            - Returns a dict with keys passed, failed, skipped, errors when the
              format is recognized.
            - Returns None when the format isn't recognized, so the caller keeps the
              zero-count default and downstream classification stays unchanged.

        The websocket suite's bash-driven runner emits its own log format, so _parse_junit_xml returns zero counts
        because there is no junit-xml file. Without this fallback, the test_suite parser classifies 50/50 passing as a
        failure with metrics 0/0/0/0.

        Recognized signals (websocket runner today):
            - `ALL SMOKE TESTS PASSED!` means green
            - `ALL SMOKE TESTS FAILED` or `tests failed` means red
            - `Total Tests: N`, `Passed: X`, `Failed: Y` give the counts

        Args:
            suite_type: Suite name (e.g., "websocket")
            stdout: Captured stdout from the runner

        Returns:
            dict | None: Parsed counts or None if format unrecognized.
        """
        # "typecheck" needs NO parse branch of its own: run-typecheck-gate.sh prints
        #     Total Tests: N / Passed: X / Failed: Y
        # byte-identical in shape to the websocket summary, so the shared regexes below
        # already read it (verified against the runner's output, 2026-09-09, row 7bc67019).
        # ⚠️ ITS UNIT IS PROJECTS, NOT TESTS. "Failed: 1" means one tsconfig project is red,
        # which may be one type error or four hundred. The two readings coincide at 1, which
        # is exactly how a count whose unit is unstated gets quoted later as something it
        # never measured.
        #
        # 🟢 AND ITS REFUSAL PATH LANDS CORRECTLY HERE, which is why no branch was added.
        # run-typecheck-gate.sh exits 2 WITHOUT printing a summary when a tsconfig or tsc is
        # missing — deliberately, because a gate that checked nothing otherwise prints exactly
        # what a clean tree prints. That stdout matches none of the regexes, so this returns
        # None, the caller keeps its zero counts, and _classify_suite_status reads all-zero as
        # NOT EXECUTED — never PASSED. Verified by driving both paths 2026-09-09 (row 7bc67019):
        # a real green run parses {passed:3, failed:0}; "REFUSING: ..." parses None.
        # "stylelint" (row d3d4a18c) is in the same position: run-stylelint-gate.sh prints the
        # same three lines, and ITS UNIT IS FILES — "Failed: 1" is one red .css file, whatever
        # its error count. The extra "Errors: N" line it prints matches none of these regexes.
        # Its refusals exit 2 with no summary, so they too read NOT EXECUTED, never PASSED.
        # "doclint" (row 2c48c717) prints the same three lines. Its unit is files, plus one for the
        # dashboard check that is its second step. That check failing adds one to "Failed:".
        # Its refusals exit 2 or 3 with no summary, so they read not executed, never passed.
        # "reuse" (Plan 3 step C3) prints the same lines, and its unit is checks. With gating off it prints
        # "Failed: 0" and its would-be refusals under "Report-only:", so the suite reads as passed.
        # A run that could not check exits 3 with no summary, so it reads not executed, never passed.
        # "repo-command" and "docstring-presence" are per-repo gates from repo_gates.py, which prints the same
        # lines. The docstring unit is checks: one for the scan, one per new definition, one per file that does not parse.
        if suite_type not in ( "websocket", "typescript", "presentation", "v2_eval", "typecheck", "stylelint", "doclint", "reuse", "docker_smoke", "repo-command", "docstring-presence" ):
            return None
        if not stdout:
            return None

        import re

        if suite_type == "typescript":
            return TestSuiteJob._parse_node_tap_summary( stdout )

        # presentation (run-presentation-regression.sh) prints a tier summary:
        #   Total:  N tiers
        #   Passed: N
        #   Failed: N
        # Its "Passed:/Failed:" lines are counts of TIERS, which we surface as
        # passed/failed the same way websocket's runner summary is parsed. The
        # shared Passed/Failed regexes below already match it (bug 89bfcc8f).

        total_match         = re.search( r"Total Tests:\s*(\d+)",   stdout )
        passed_match        = re.search( r"\bPassed:\s*(\d+)",      stdout )
        failed_match        = re.search( r"\bFailed:\s*(\d+)",      stdout )
        # "Not executed: N" — tiers that never ran (multi-tier runners like
        # run-presentation-regression.sh). Surfaced distinctly so a tier that
        # did not run reads NOT EXECUTED, not FAILED (bug 89bfcc8f).
        not_executed_match  = re.search( r"Not executed:\s*(\d+)",  stdout )

        if not ( total_match or passed_match or failed_match or not_executed_match ):
            return None

        total        = int( total_match.group( 1 ) )        if total_match        else 0
        passed       = int( passed_match.group( 1 ) )       if passed_match       else 0
        failed       = int( failed_match.group( 1 ) )       if failed_match       else 0
        not_executed = int( not_executed_match.group( 1 ) ) if not_executed_match else 0

        # Sanity: prefer Passed/Failed over Total subtraction; reconcile if both available.
        if passed_match and failed_match and not total_match:
            total = passed + failed
        elif total_match and not ( passed_match or failed_match ):
            # Only "Total Tests: N" — assume all-passed iff success marker present.
            if "ALL SMOKE TESTS PASSED" in stdout:
                passed = total
                failed = 0
            else:
                # Couldn't disambiguate — fall back to None to preserve zero-counts.
                return None

        return {
            "passed"       : passed,
            "failed"       : failed,
            "skipped"      : 0,
            "errors"       : 0,
            "not_executed" : not_executed,
        }


def quick_smoke_test():
    """
    Quick smoke test for TestSuiteJob.
    """
    cu.print_banner( "TestSuiteJob Smoke Test", prepend_nl=True )

    try:
        # Test 1: Import
        print( "Testing module import..." )
        from cosa.agents.test_suite.job import TestSuiteJob
        print( "  Module imported successfully" )

        # Test 2: Instantiation
        print( "Testing job instantiation..." )
        job = TestSuiteJob(
            test_types = [ "integration", "e2e" ],
            user_id    = "user123",
            user_email = "test@test.com",
            session_id = "session456",
            debug      = True
        )
        print( f"  Job created with id: {job.id_hash}" )

        # Test 3: ID format
        print( "Testing ID format..." )
        assert job.id_hash.startswith( "ts-" ), "ID should start with ts-"
        print( f"  ID format correct: {job.id_hash}" )

        # Test 4: last_question_asked
        print( "Testing last_question_asked..." )
        lqa = job.last_question_asked
        assert "[Tests]" in lqa
        print( f"  last_question_asked: {lqa}" )

        # Test 5: monopolize
        print( "Testing monopolize flag..." )
        assert job.monopolize == True
        print( "  monopolize correctly set to True" )

        # Test 6: is_cacheable
        print( "Testing is_cacheable property..." )
        assert job.is_cacheable == False
        print( "  is_cacheable correctly returns False" )

        # Test 7: Attributes
        print( "Testing job attributes..." )
        assert job.test_types == [ "integration", "e2e" ]
        assert job.user_email == "test@test.com"
        assert job.state == JobState.PENDING
        assert job.dry_run == False
        print( "  All attributes set correctly" )

        # Test 8: Class constants
        print( "Testing class constants..." )
        assert TestSuiteJob.JOB_TYPE == "test_suite"
        assert TestSuiteJob.JOB_PREFIX == "ts"
        print( "  Class constants correct" )

        # Test 9: Parse junit-xml output
        print( "Testing _parse_junit_xml..." )
        import tempfile
        with tempfile.NamedTemporaryFile( mode="w", suffix=".xml", delete=False ) as f:
            f.write( '<?xml version="1.0" encoding="utf-8"?>\n'
                     '<testsuite name="pytest" errors="1" failures="3" skipped="32" tests="231" time="350.12">\n'
                     '</testsuite>\n' )
            xml_path = f.name
        parsed = TestSuiteJob._parse_junit_xml( xml_path )
        os.unlink( xml_path )
        assert parsed[ "passed" ] == 195, f"Expected 195 passed, got {parsed[ 'passed' ]}"
        assert parsed[ "failed" ] == 3
        assert parsed[ "skipped" ] == 32
        assert parsed[ "errors" ] == 1
        print( f"  Parsed: {parsed}" )

        # Test 10: Missing XML file returns zeros (startup crash scenario)
        print( "Testing _parse_junit_xml with missing file..." )
        parsed = TestSuiteJob._parse_junit_xml( "/tmp/nonexistent-junit.xml" )
        assert parsed[ "passed" ] == 0
        assert parsed[ "failed" ] == 0
        print( f"  Missing file returns zeros: {parsed}" )

        print( "\n  Smoke test completed successfully" )

    except Exception as e:
        print( f"\n  Smoke test failed: {e}" )
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    quick_smoke_test()
