"""
The control for row f42ac20c: unit tests whose result depends on the tree having a `.venv`.

THE DEFECT THIS WATCHES. `.venv` is gitignored, so `git worktree add` never produces one —
measured 2026-08-29, only 5 of 29 trees had a usable `.venv/bin/python`. A test that shells out
to `<PROJECT_ROOT>/.venv/bin/python` therefore PASSES in the main tree and FAILS in almost every
worktree with no code difference between them. Measured on ONE clean tree at ONE sha with only
a `.venv` symlink added and removed:

    no .venv    14 failed · 835 passed · 2 skipped
    .venv       1 failed · 848 passed · 2 skipped

(The remaining 1 is `test_pragma_reason_policy`, an unrelated genuine failure — not venue.)

WHAT THIS FILE IS: item 3 of the row — the control that reddens when the venv-dependent
population GROWS, so a remedy applied to today's files does not silently accumulate a fifth.
The remedy itself is `src/scripts/link-worktree-venv.sh`.

🔴 THE DETECTOR OVER-REPORTS, AND THE DECLARATION SAYS SO RATHER THAN HIDING IT.
Seven files name something that looks like a venv interpreter path. Only four actually break
without one. The other three are declared below with the measured reason they survive — two
because the path is test DATA rather than a command, one because it skips before ever reaching
the spawn. Recording "detected but harmless" separately from "breaks" is the point: a control
that quietly dropped the three would be a census hiding what its instrument saw, which is this
row's own defect family (cross-ref 5c3f3d94).

🔴 AND ONE CLAIM OF MINE WAS WRONG, recorded because this row exists because of a correction.
I first declared `test_runner_venv_pytest_guard.py` UNDETECTABLE by pattern, reasoning from its
failure MECHANISM: it breaks via the shared resolver (`src/scripts/lib/resolve-venv-pytest.sh`,
row c98bce3f) refusing with exit 3, not via a direct spawn. That part is true. What I inferred
without checking is that it therefore holds no `.venv` literal. It holds three, in live
assertion code. A different mechanism does not imply different detectability, and I asserted
the second from the first by eyeballing grep hits that happened to look like comments.
"""

import ast
import os

import cosa.utils.util as cu


UNIT_DIR = os.path.join( cu.get_project_root(), "src", "tests", "unit" )
SELF     = os.path.basename( __file__ )


# ── the population, measured rather than grepped ─────────────────────────────────
#
# Every classification below was PROVEN on 2026-08-29 by running the file twice in one clean
# tree at one sha with only a `.venv` symlink added and removed. Do not move a file between
# these sets on the strength of a pattern match — run it both ways.

BREAKS_WITHOUT_VENV = {
    "test_runner_coverage_blindness.py",        # 5 cases — joins PROJECT_ROOT/.venv/bin/pytest
    "test_v2_survives_v1_excision.py",          # 6 cases — joins PROJECT_ROOT/.venv/bin/python
    "test_coverage_frame_excludes_non_src.py",  # 1 case  — joins PROJECT_ROOT/.venv/bin/pytest
    # 1 case. Fails by a DIFFERENT mechanism — the shared resolver refuses with exit 3 in a
    # tree with no venv — but is still visible to the detector, which asserts on venv paths.
    "test_runner_venv_pytest_guard.py",
    # 1 case — row e625e608. Its subprocess arm EXECUTES
    # `$LUPIN_ROOT/.venv/bin/python` to drive a FRESH pytest process, which is the only
    # way to show a new tier is contained: PYTEST_CURRENT_TEST belongs to the process
    # that sets it, so an in-process arm cannot speak for a fresh one. Measured BOTH
    # ways in this worktree at 938f805a, the `.venv` symlink moved aside and restored
    # between the two runs, the interpreter pinned to the main checkout so only the
    # target moved: 7 passed with a `.venv`, 1 failed / 6 passed without.
    "test_a_test_cannot_ask_a_human.py",
    # 2 cases — row 27760534. Author: Tiberius. Its `staging_root` fixture (:210) does
    # `( root / ".venv" ).symlink_to( LUPIN_ROOT/".venv" )` to build a staging checkout, and
    # the script it drives resolves `VENV_PYTHON="$LUPIN_ROOT/.venv/bin/python3"` (:193), so
    # with no venv the symlink dangles and the regeneration subprocess has no interpreter.
    # ⚠️ `symlink_to()` does NOT require its target to exist, so the fixture does NOT raise —
    # the break lands later, on the two tests that actually EXECUTE the regeneration, which
    # is why this had to be measured rather than reasoned. Measured BOTH ways in this
    # worktree at c6f8f6cf3, the `.venv` symlink moved aside and restored between the arms
    # with `readlink` read before and after EACH arm, and the interpreter pinned to the main
    # checkout so only the TARGET moved: 1 failed / 8 passed WITH a venv, 3 failed / 6 passed
    # WITHOUT. The two extra reds are
    # `test_regenerating_the_api_docs_leaves_api_json_byte_identical` and
    # `test_regenerating_the_api_docs_changes_api_md_only_on_its_footer_line` — their
    # assertions cannot be evaluated at all without an interpreter, so this is a real break
    # and not a vacuous pass. (The 1 red common to both arms is
    # `test_the_generated_spec_names_the_cc_transcript_rest_path`, which is venue-coupled and
    # cannot pass until phase 1 merges and :7999 is bounced — it is unrelated to the venv.)
    "test_cc_transcript_registry_and_docs.py",
    # 12 of its 14 cases — joins PROJECT_ROOT/.venv/bin/pytest and SPAWNS it, because the
    # property under test is what a real pytest prints in its summary line (a hand-written
    # summary would make every assertion a restatement of this file's own string). The 2
    # survivors are the two that need no pytest: the unknown-scope fail-safe, whose subject is
    # the ABSENCE of pytest output, and the runner-wiring check, which reads the script's source.
    #
    # Measured BOTH ways at 3c8cf4342 in ONE tree built for it
    # (.claude/worktrees/tiberius-novenv-3c8cf4342), the `.venv` symlink added and removed
    # between runs with the interpreter pinned to the main checkout so only the target moved —
    # then removed a second time as a restore control that reproduced arm A exactly:
    #     no .venv   12 failed ·  2 passed
    #     .venv      14 passed
    #     no .venv   12 failed ·  2 passed   (restore control)
    "test_runner_filtered_run_banner.py",
    # The documentation lint gate's runner and the pre-push hook (row 2c48c717). Both fixtures
    # link PROJECT_ROOT/.venv into a scratch tree, and the scripts under test find their
    # interpreter through resolve-venv-pytest.sh, which accepts that link or /opt/venv. Neither
    # file skips when both are absent, so the tests fail by name.
    #
    # Measured both ways in one worktree (mr-radio-2c48c717-doclint-gate, on 0225b7535 plus this
    # change), the `.venv` link moved aside and restored, the interpreter pinned to the main
    # checkout, the two files run together, on a host with no /opt/venv:
    #     .venv      37 passed
    #     no .venv   26 failed, 11 passed
    #     .venv      37 passed   (restore control)
    "test_doclint_gate_runner.py",
    # The reuse gate's runner (Plan 3 step C3). Its `repo` fixture links PROJECT_ROOT/.venv into a
    # scratch git tree, and the script under test finds its interpreter through
    # resolve-venv-pytest.sh. The file does not skip when both are absent, so the tests fail by name.
    # Measured both ways in one worktree (seat-cc-author-cheech-1, on 578eac2e2 plus this change), the
    # `.venv` link moved aside and restored, the interpreter pinned to the main checkout, on a host
    # with no /opt/venv present:
    #     .venv      7 passed
    #     no .venv   7 failed
    #     .venv      7 passed   (restore control)
    "test_reuse_gate_runner.py",
    "test_pre_push_chain.py",
    # 3 of its 24 cases. Its `tree` fixture links PROJECT_ROOT/.venv into a scratch git
    # tree, and the census runner it drives resolves its interpreter through
    # resolve-venv-pytest.sh. With no venv the three tests that run the runner fail:
    # `test_the_runner_lists_a_named_file_whole_and_a_guard_function_in_an_ordinary_file_by_node_id`,
    # `test_the_runner_refuses_with_two_when_the_selection_cannot_read_a_file` and
    # `test_the_runner_refuses_with_two_when_nothing_is_selected`. The other 21 never run the runner.
    # Measured at f4033cc08 in one worktree, the `.venv` symlink added and removed, the
    # interpreter pinned to the seat's venv so only the target moved:
    #     no .venv   3 failed · 21 passed
    #     .venv      24 passed
    #     no .venv   3 failed · 21 passed   (restore control)
    "test_census_selection_helper.py",
}

# Detected, but measured GREEN without a venv. Each entry states why it survives, so the next
# reader can refute the classification instead of re-deriving it.
DETECTED_BUT_DOES_NOT_BREAK = {
    "test_reuse_harness_start_reds.py":
        "the `/tree/.venv/bin/python` string is an EXPECTED VALUE: the interpreter `run_some` is asserted to name, "
        "handed to a stand-in runner. Nothing starts it. Measured both ways on 14 Dec 2026 at 6d9e9b56f, the "
        "`.venv` symlink moved aside and restored between the runs, the interpreter pinned to the main checkout: "
        "25 passed with, 25 passed without, 25 passed with again.",
    "test_lupin_reuse_plugin_manifest.py":
        "the `${LUPIN_ROOT}/.venv/bin/python` string is an EXPECTED VALUE: the command the plugin manifest "
        "is asserted to name. Nothing starts that interpreter. Measured both ways on 4 Dec 2026 at 1478f35f2: "
        "10 passed in a detached worktree with no `.venv`, 10 passed in a seat tree with one.",
    "test_code_home_apart_from_target.py":
        "the `.venv/bin/python` strings are EXPECTED VALUES: the argv the job service is asserted to build "
        "for Lupin's rows and for a second repo's row. Nothing starts that interpreter. Measured both ways at "
        "67af13cba plus this change, the `.venv` symlink moved aside and restored between the runs, the "
        "interpreter pinned to the main checkout: 38 passed with, 38 passed without, 38 passed with again.",
    "test_preflight_bundle_probe.py":
        "the `.venv/bin` path is BUILT inside a tmp_path tree the test plants itself (a "
        "mkdir plus a symlink to the system python3), so the file never walks this tree's "
        "own venv. Measured BOTH ways at 1dc52d187 in this worktree, the `.venv` symlink "
        "moved aside and restored between the runs: 19 passed with, 19 passed without, "
        "19 passed after the restore.",
    "test_bounce_watcher_promotes_landings.py":
        "the one `.venv/bin` path is BUILT inside the throwaway git repo `TestAGateThatAnswersNonsense` makes, "
        "where it plants a stub interpreter that answers the landing gate with nonsense, to prove "
        "`bounce-watcher.sh` prefers `$LUPIN_ROOT/.venv/bin/python` over `python3` from PATH. It never walks the "
        "tree's own venv. Every test's setUp also puts a `python3` that execs `sys.executable` first on PATH, so "
        "the 20 tests that reach `python3` do not depend on the host's PATH either (row a98b55b9). "
        "Measured BOTH ways at c85e22f52 plus this change in seat-cc-author-mr-radio-4, the interpreter pinned to "
        "the main checkout: 21 passed with a venv; 21 passed with the seat's `.venv` link moved aside AND every "
        "venv entry removed from PATH (PATH `python3` = miniconda, which cannot import the module bare); the link "
        "read back identical after the restore. Before the setUp shim, that second arm was 18 failed, 3 passed.",
    "test_purge_pycache_args.py":
        "the two `.venv/bin/python` strings are ASSERTION SUBJECTS, not paths this file "
        "walks. One is the literal the drift check greps for inside both shell scripts "
        "(`PYTHON=\"${PYTHON:-$LUPIN_ROOT/.venv/bin/python}\"`), the other is prose in a "
        "docstring. Every subprocess here runs a COPY of the script planted in a tmp_path "
        "checkout, and every interpreter is either `sys.executable` or a deliberately "
        "nonexistent path used to prove the refusal fires. Measured BOTH ways at 998dd427 "
        "in this worktree, the `.venv` symlink moved aside and restored between the two "
        "runs: 10 passed without, 10 passed with.",
    "test_job_registry_and_service.py":
        "the two `.venv/bin/python` strings are EXPECTED VALUES: one is the argv the service is "
        "asserted to build and the other a command template the registry is asserted to expand. "
        "The spawn is a recording stub (`Spawner`), so no interpreter is started. Measured both ways at "
        "325deac2a in a detached worktree, the `.venv` symlink moved aside and restored between "
        "the two runs: 28 passed without, 28 passed with.",
    "test_coverage_contention.py":
        "the `.venv/bin/pytest` strings are FIXTURE DATA — command lines the checker under "
        "test is asked to parse. Nothing is executed, so no interpreter is needed.",
    "test_run_unit_tests_fail_loud.py":
        "`_REAL_VENV_PATHS` holds the literals the test string-replaces inside a patched copy "
        "of the runner. They are the subject of a substitution, not a command that runs.",
    "test_contended_coverage_guard.py":
        "the single `.venv/bin/python` is inside a BRIEFING STRING at line 403 — the fake "
        "spawn-brief argv the guard must NOT mistake for a running suite. It is handed to "
        "`exec -a` as a process name and never executed; the file's only interpreter spawn "
        "(line 361) uses `sys.executable`, whatever that happens to be. Measured green in a "
        "tree with no `.venv` (lupin-wt-krishna-f99bed95, 31 passed) — ⚠️ that checkout is "
        "125 commits behind, so the run corroborates the MECHANISM rather than this exact "
        "revision; the current revision's independent evidence is the grep (one hit, at 403) "
        "plus the sys.executable spawn.",
    "test_new_worktrees_come_up_with_an_interpreter.py":
        "every `.venv/bin/python` it names lives inside a TEMP REPO THE FIXTURE BUILDS — "
        "`main_checkout` makes a throwaway git repo and plants an executable stub at "
        "`<tmp>/.venv/bin/python` itself. The paths are therefore properties of the fixture, "
        "never of the tree running the suite, so the running tree's own `.venv` is irrelevant "
        "to it. Measured BOTH ways at ee027c8c in two separately-built worktrees, not one "
        "reused: 6 passed with a `.venv` (lupin-wt-rio-rachel2) and 6 passed without one "
        "(lupin-wt-rio-novenv, no `.venv` ever created).",
    "test_new_worktrees_come_up_tier_capable.py":
        "same shape as `test_new_worktrees_come_up_with_an_interpreter.py` and for the same "
        "reason: the one `.venv/bin/python` it names is planted BY THE FIXTURE inside a "
        "throwaway git repo (`_init_main_checkout` writes an executable stub there), so the "
        "path is a property of the temp tree it builds and never of the tree running the "
        "suite. Measured BOTH ways at b78c7651 in this worktree, the `.venv` symlink moved "
        "aside and restored between the two runs, the second driven by the main checkout's "
        "interpreter: 14 passed with a `.venv`, 14 passed without.",
    "test_run_test_suite_live_smoke.py":
        "the one `.venv/bin/pytest` it names is planted BY THE FIXTURE inside a scratch copy of the "
        "runner (`root / \".venv/bin\"` under tmp_path, with a fake pytest script written into it), "
        "so the path is a property of the temp tree it builds and never of the tree running the "
        "suite. Measured BOTH ways at 7aa064187 in one worktree, the `.venv` symlink moved aside "
        "and restored between the runs, the interpreter pinned to the main checkout so only the "
        "target moved: 12 passed with a `.venv`, 12 passed without, 12 passed with again.",
    "test_reuse_harness_acceptance.py":
        "the one `os.path.join( tree[ \"path\" ], \".venv\", \"bin\", \"python\" )` (the "
        "pytest-environment test) is the argv the test EXPECTS the adapter to build for a "
        "throwaway git repo in tmp_path. The adapter is handed a recording Runner there, so "
        "nothing is executed; the two cases that run a real pytest pass `python=sys.executable`. "
        "The path is a property of the fixture tree, never of the tree running the suite. "
        "Measured BOTH ways at 9d978cb0a in this worktree, the `.venv` symlink moved aside and "
        "restored between the arms with `readlink` read before and after, the interpreter "
        "pinned to the main checkout so only the target moved: 39 passed with a `.venv`, "
        "39 passed without, 39 passed with again.",
    "test_install_cosa_voice_keeps_reuse_settings.py":
        "the `.venv/bin/python` it names is planted BY THE FIXTURE (`home` writes an empty file "
        "at `root / \".venv/bin/python\"` inside a tmp_path tree the installer is pointed at), so "
        "the path is a property of the temp tree it builds and never of the tree running the "
        "suite. Measured BOTH ways at 3aae6575b in one worktree, the `.venv` symlink moved aside "
        "and restored with `readlink` read before and after, the interpreter pinned to the main "
        "checkout so only the target moved: 12 passed with a `.venv`, 12 passed without, "
        "12 passed with again.",
    "test_reuse_behaviour.py":
        "the two `/r/.venv/bin/python` strings are the interpreter argument the cron-line test hands "
        "to `cron_lines` and expects back inside the line it builds. Nothing opens, runs or checks "
        "that path, so it is text in the test and never a property of the tree running the suite. "
        "Measured BOTH ways at c7c456cb6 in one worktree, the `.venv` symlink moved aside and "
        "restored, the interpreter pinned to the main checkout so only the target moved: 33 passed "
        "with a `.venv`, 33 passed without, 33 passed with again.",
    "test_librarian_tick.py":
        "the one `.venv/bin/python` is the EXPECTED TEXT of the retired-install message "
        "(`install_moved_text( \"/m\" )` is asserted equal to a literal). Nothing opens, runs or checks "
        "that path, so it is text in the test and never a property of the tree running the suite. "
        "Measured BOTH ways at 17fce2541 in one worktree, the two files below run together, the `.venv` "
        "symlink moved aside and restored with `readlink` read after, the interpreter pinned to the main "
        "checkout so only the target moved: 222 passed with a `.venv`, 222 passed without, 222 passed with again.",
    "test_duplicate_check_daily.py":
        "the one `.venv/bin/python` is the EXPECTED TEXT of the reinstall instruction "
        "(`reinstall_command( ... )` is asserted equal to a literal). Nothing opens, runs or checks that "
        "path. Measured in the same three-arm run as `test_librarian_tick.py` (both files together, 222 tests): "
        "222 passed with a `.venv`, 222 passed without, 222 passed with again.",
    "test_v2_eligible_routing_denominator.py":
        "does spawn PROJECT_ROOT/.venv/bin/python, but skips first when the pinned baseline "
        "worktree is absent — which it is. Reaching the spawn again in an unprovisioned tree "
        "WOULD break it, so this entry is a live hazard, not a permanent exemption.",
    "test_w16_lupin_pins.py":
        "the `.venv/bin/python` strings are pinned argv literals compared with what "
        "run_command builds; nothing opens or runs them. Measured both ways on 29 November: "
        "the file passes in a tree with a `.venv` and in a detached worktree without one.",
    "test_code_health_gate.py":
        "the one `.venv/bin/python` it names is planted by the helper `_commit_through_copy`, which writes a "
        "stub script into a copied checkout under tmp_path. The copy links this tree's `src` only, never its "
        "`.venv`. Measured both ways on 8 December 2026 at a7269e751, the `.venv` symlink removed and restored, "
        "the interpreter pinned to the main checkout: 50 passed with, 50 passed without, 50 passed with again.",
    "test_job_run_reads_the_hosts_settings_block.py":
        "one `.venv/bin/python` is a failing stub the test writes into its own temp tree, and the other is a "
        "suffix that no built argv or environment value may end with. Neither reads this tree's `.venv`. "
        "Measured in the same three-arm run as `test_code_health_gate.py`: 21 passed with, 21 passed without, "
        "21 passed with again.",
    "test_cron_generate_missing.py":
        "one `.venv/bin/python` is a stub the helper `_dev` writes into its own tmp_path tree, and the other is the "
        "expected text of the install command. Neither reads this tree's `.venv`. Measured both ways on 8 December "
        "2026 at 223fcc853, the `.venv` symlink removed and restored, the interpreter pinned to the main checkout: "
        "13 passed with, 13 passed without, 13 passed with again.",
    "test_reuse_harness_mcp_config.py":
        "the one `.venv/bin/python` is the EXPECTED VALUE of the command `write_config` is asserted to put in "
        "the MCP config, built from the made-up root `/srv/lupin`. No server or interpreter is started. Measured "
        "three ways on 14 December 2026 at 0eef6536e, the `.venv` symlink removed and restored, the interpreter "
        "pinned to the main checkout, on a host with no /opt/venv: 5 passed with, 5 passed without, 5 passed with again.",
    "test_reuse_harness_seat_account.py":
        "the `.venv/bin/python` strings are a stub the test writes into a clone under tmp_path and a path in the "
        "expected layout of the experiment folder. Neither reads this tree's `.venv`. "
        "Measured three ways on 30 December 2026 at ceca88b1b, the three reuse-harness files run together, the `.venv` "
        "symlink moved aside and restored, the interpreter pinned to the main checkout: 236 passed with a `.venv`, "
        "236 passed without, 236 passed with again.",
    "test_reuse_harness_seat_wrapper.py":
        "the one `.venv/bin/python` is the expected first word of the argv, under a fixed VM path. Nothing opens or "
        "runs it. "
        "Measured three ways on 30 December 2026 at ceca88b1b, the three reuse-harness files run together, the `.venv` "
        "symlink moved aside and restored, the interpreter pinned to the main checkout: 236 passed with a `.venv`, "
        "236 passed without, 236 passed with again.",
    "test_reuse_harness_vm_run.py":
        "the one `.venv/bin/python` is the EXPECTED VALUE of the `ExecStopPost` line that the runner is asserted to "
        "give its systemd unit, under a made-up clone in `tmp_path`. Nothing starts that interpreter. Measured both "
        "ways on 30 Dec 2026 at 4bd4f9b9a: 24 passed with no `.venv`, 24 passed with one.",
    "test_reuse_harness_vm_provision.py":
        "the one `.venv/bin/python` is a recording stub the test plants in its own tmp_path clone. "
        "Measured three ways on 30 December 2026 at ceca88b1b, the three reuse-harness files run together, the `.venv` "
        "symlink moved aside and restored, the interpreter pinned to the main checkout: 236 passed with a `.venv`, "
        "236 passed without, 236 passed with again.",
    "test_run_unit_tests_missing_named_file.py":
        "the one `.venv/bin/pytest` is a recording stub the test writes in its own tmp_path tree. "
        "Measured both ways on 31 December 2026 at 9aafb7ed3: 2 passed with a `.venv` symlink, 2 passed in a "
        "detached worktree with no `.venv`.",
}

KNOWN_VENV_PATH_BUILDERS = BREAKS_WITHOUT_VENV | set( DETECTED_BUT_DOES_NOT_BREAK )


def _builds_a_venv_interpreter_path( tree ):
    """
    True when the module contains an expression naming a path into a `.venv` bin directory.

    Reads the AST rather than grepping because two spellings are already in the tree:
    `os.path.join( ROOT, ".venv", "bin", X )` and a literal containing ".venv/bin/".

    Deliberately NOT a bare ".venv" substring test — fixture strings like
    "/mnt/repo/.venv/lib/python3.13/site-packages/..." mention it without depending on it.
    Docstrings and bare string statements are skipped for the same reason: they are
    `ast.Constant` nodes too, so a module that merely DESCRIBES `.venv/bin/pytest` would
    otherwise read as depending on it.
    """
    prose = {
        id( node.value )
        for node in ast.walk( tree )
        if isinstance( node, ast.Expr ) and isinstance( node.value, ast.Constant )
    }

    for node in ast.walk( tree ):
        if isinstance( node, ast.Call ):
            target  = node.func
            is_join = (
                isinstance( target, ast.Attribute ) and target.attr == "join"
                and any(
                    isinstance( a, ast.Constant ) and a.value == ".venv"
                    for a in node.args
                )
            )
            if is_join:
                return True
        if isinstance( node, ast.Constant ) and isinstance( node.value, str ):
            if id( node ) in prose:
                continue
            if ".venv/bin/" in node.value:
                return True
    return False


def _scan():
    """Return the set of unit-test filenames that name a venv interpreter path."""
    found = set()
    for entry in sorted( os.listdir( UNIT_DIR ) ):
        if not ( entry.startswith( "test_" ) and entry.endswith( ".py" ) ):
            continue
        if entry == SELF:
            # this control NAMES venv-dependent files; scanning itself would be circular
            continue
        with open( os.path.join( UNIT_DIR, entry ), encoding="utf-8" ) as handle:
            tree = ast.parse( handle.read(), filename=entry )
        if _builds_a_venv_interpreter_path( tree ):
            found.add( entry )
    return found


# ── the control ──────────────────────────────────────────────────────────────────

def test_no_new_test_has_started_naming_a_venv_that_worktrees_lack():
    """
    THE GUARD. A file that builds `<root>/.venv/bin/<interpreter>` passes in the main tree and
    fails in the ~24 of 29 trees without one. When a new one appears this reddens and names it,
    so the author classifies it deliberately instead of leaving the tier's answer dependent on
    which tree happened to run it.
    """
    unexpected = _scan() - KNOWN_VENV_PATH_BUILDERS

    assert not unexpected, (
        "A NEW unit test names a path into `.venv/bin/`, which only 5 of 29 trees have:\n"
        + "".join( f"    {name}\n" for name in sorted( unexpected ) )
        + "\nRun it BOTH ways before classifying it — with and without a `.venv` — then:\n"
          "  - if it BREAKS without one: provision the tree with\n"
          "    src/scripts/link-worktree-venv.sh, and add it to BREAKS_WITHOUT_VENV;\n"
          "  - if it is green without one: add it to DETECTED_BUT_DOES_NOT_BREAK with the\n"
          "    measured reason it survives;\n"
          "  - if it chooses an interpreter for real work, route it through the shared\n"
          "    resolver src/scripts/lib/resolve-venv-pytest.sh (row c98bce3f), which refuses\n"
          "    honestly with exit 3 rather than degrading to whatever python is on PATH.\n"
          "Do NOT silence it with a bare skip: skips measured identical at 2 in both arms, so\n"
          "nothing hides today, and a skip would trade a loud red for a quiet green."
    )


def test_every_declared_file_is_still_actually_detected():
    """
    Keeps the declaration honest in the other direction. If a declared file stops matching —
    fixed, renamed, or deleted — the list is stale and the guard is watching for something no
    longer there. A stale allow-list is how a control keeps passing after it stopped covering
    anything.
    """
    stale = KNOWN_VENV_PATH_BUILDERS - _scan()

    assert not stale, (
        "Declared as naming a venv path, but no longer detected:\n"
        + "".join( f"    {name}\n" for name in sorted( stale ) )
        + "\nIf they were fixed, remove them so the declaration keeps describing the tree.\n"
          "If they were renamed, update the entry."
    )


def test_every_surviving_file_records_why_it_survives():
    """
    A file in DETECTED_BUT_DOES_NOT_BREAK is an exception to the guard, and an exception with
    no stated reason is indistinguishable from an oversight. This forces each to carry an
    explanation a later reader can check or refute.
    """
    for name, reason in sorted( DETECTED_BUT_DOES_NOT_BREAK.items() ):
        assert reason and len( reason ) > 40, (
            f"{name} is exempted from the venv guard without a usable reason. Say what makes "
            f"it green in a tree with no venv, measured — not assumed."
        )


def test_the_two_sets_do_not_overlap():
    """
    A file cannot both break and not break. An overlap means the classification was edited in
    one place and not the other, and the guard would still pass.
    """
    overlap = BREAKS_WITHOUT_VENV & set( DETECTED_BUT_DOES_NOT_BREAK )

    assert not overlap, f"classified as both breaking and surviving: {sorted( overlap )}"


def test_the_detector_ignores_a_venv_mention_that_cannot_break_anything():
    """
    The detector's negative control, and why it is not a substring search. Fixture strings
    naming site-packages inside a `.venv` are data, not a dependency — counting them would
    inflate the population with files that run fine in a tree with no venv at all.
    """
    harmless = ast.parse(
        'PATHS = [ "/mnt/repo/.venv/lib/python3.13/site-packages/pytest/__init__.py",\n'
        '          "/mnt/repo/.venv/src/editable-package/module.py" ]\n'
        'SKIP_DIRS = { "__pycache__", ".venv", "node_modules" }\n'
    )

    assert not _builds_a_venv_interpreter_path( harmless )


def test_the_detector_does_not_mistake_documentation_for_a_dependency():
    """
    The negative control I owed and did not have. Docstrings are `ast.Constant` nodes like any
    other string, so a file that merely DESCRIBES `.venv/bin/pytest` in its prose read as a
    dependency — which is how the first version of this detector classified a file on the
    strength of its own documentation rather than its behaviour.
    """
    documented = ast.parse(
        '"""A module explaining it must not settle for .venv/bin/pytest on PATH."""\n'
        'def f():\n'
        '    """Explains that .venv/bin/python is the subject, without ever running it."""\n'
        '    return 1\n'
    )

    assert not _builds_a_venv_interpreter_path( documented )


def test_the_detector_catches_both_spellings_that_exist_in_the_tree():
    """
    The positive control. Two spellings are already present, so a detector handling only one
    would under-report and the guard would pass while blind — the exact shape of the defect
    this row was split out of.
    """
    joined  = ast.parse( 'import os\nP = os.path.join( ROOT, ".venv", "bin", "python" )\n' )
    literal = ast.parse( 'CMD = f"{root}/.venv/bin/pytest"\n' )

    assert _builds_a_venv_interpreter_path( joined ),  "the os.path.join spelling was missed"
    assert _builds_a_venv_interpreter_path( literal ), "the string-literal spelling was missed"
