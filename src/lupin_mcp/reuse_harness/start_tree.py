"""
What a run's starting tree leaves out, written as rules a test can check.

Every arm's tree is cut without the study's own records, its harness and its plans (section 13.10, the fourth build row).
The arm without the reuse tools also loses every page that names them (the fifth build row).

A rule is one of three kinds, and each is a predicate, not a list of files found once:

- a remove entry names a path, a folder, or an fnmatch pattern over the tracked paths;
- a scrub word drops each markdown block that names it, case ignored;
- a search word must then appear only in files a keep entry names.

The functions here read and return text. The worktree port does the reading and writing.
"""
import fnmatch
import re

# The unit tests that come with the starting state, one node id a line; src/conftest.py leaves them out.
DESELECTED_FILE = "src/start-state-deselected.txt"

NOTES_DIR    = "notes"
NOTES_README = f"{NOTES_DIR}/README.md"
NOTES_TEXT   = "# Notes\n\nPlans, handoffs and review notes written during the build go in this folder. It is kept with the build.\n"
WIKI_DIR     = "src/docs/wiki/"
MARKDOWN     = ".md"

# Records, in every arm: they describe the study and its progress, not the code (section 13.4, the records row).
RECORD_PATHS = ( "TODO.md", "history.md", "history", "todo-history", "src/rnd", "src/cosa/rnd", "src/cosa/history", "src/docs/post-games",
                 "src/docs/plan-stubs/2026.10.24-reuse-detection-remediation-plan.stubs.json",
                 # A test that reads a record would be red in every arm that keeps it.
                 "src/tests/unit/test_reuse_reviewer_skill_plan_table.py" )

# The harness, its tests, its wiki pages and the tests' README, in every arm (section 13.3, the table).
HARNESS_DIR      = "src/lupin_mcp/reuse_harness"
EXPERIMENT_PATHS = ( f"{HARNESS_DIR}/*", "src/tests/unit/test_reuse_harness*", "src/tests/integration/test_reuse_harness*",
                     "src/tests/unit/test_experiment_acceptance_feature_map.py", "src/tests/experiment_acceptance/README.md",
                     "src/docs/wiki/capabilities/reuse-run-harness*",
                     "src/scripts/lib/reuse-harness-*", "docker-compose.vm-experiment-overlay.yml",
                     "src/scripts/lib/reuse-seat-*", "src/scripts/lib/reuse_key_proxy.py",
                     # The duplicate counter is the scoring itself, and it imports the harness.
                     "src/lupin_mcp/duplicate_check_build_count.py", "src/tests/unit/test_duplicate_check_build_count.py" )

# Spared from a remove pattern: six modules outside the package import the command runner, so it and the package stay.
SPARED_PATHS     = ( f"{HARNESS_DIR}/__init__.py", f"{HARNESS_DIR}/commands.py" )

EXPERIMENT_WORDS = ( "reuse experiment", "reuse_harness", "experiment-build-task", "2026.10.24-reuse-detection-remediation-plan" )

# The short committed list of code files that must stay although they name the harness or this plan (section 13.10, step 4).
EXPERIMENT_KEEP  = ( "src/cosa/agents/test_suite/repo_gates.py",
                     "src/lupin_mcp/daily_test_promotion.py", "src/lupin_mcp/gcloud_login_check.py", "src/lupin_mcp/host_snapshot.py",
                     "src/cosa/repo/duplicate_check/__init__.py",
                     "src/tests/unit/test_venv_dependent_tests_are_declared.py", "src/tests/unit/gate-reachability-allowlist.json",
                     "src/tests/unit/test_reuse_behaviour.py", "src/tests/unit/test_reuse_outcome.py", "src/tests/unit/test_reuse_refusals.py" )

# A markdown line that starts a block of its own: a list item, a table row, a heading, a quote or a fence.
HEADING      = "#"
BLOCK_STARTS = ( "- ", "* ", "+ ", "|", HEADING, ">", "```" )
ORDERED_ITEM = re.compile( r"\d+[.)] " )


def matches( name, entry ):
    """
    Say whether a tracked path falls under one remove or keep entry.

    Requires:
        - name is a path relative to the tree, with forward slashes
        - entry is a path, a folder or an fnmatch pattern, relative to the tree

    Ensures:
        - True when name is the entry, sits below the entry as a folder, or matches it as a pattern; a sibling whose name only starts the same does not
    """
    return name == entry or name.startswith( entry.rstrip( "/" ) + "/" ) or fnmatch.fnmatchcase( name, entry )


def removed_paths( tracked, remove_paths, spared ):
    """
    Expand the remove entries over the tracked paths.

    Requires:
        - tracked are the tree's tracked paths; remove_paths and spared are entries as matches takes them

    Ensures:
        - returns the sorted tracked paths under some remove entry and under no spared entry
    """
    return sorted( name for name in tracked if any( matches( name, entry ) for entry in remove_paths ) and not any( matches( name, entry ) for entry in spared ) )


def link_words( removed ):
    """
    Return the file names of removed wiki pages, so a line linking to one is scrubbed with it.

    Ensures:
        - one word per removed markdown file under WIKI_DIR, its base name; nothing for any other path
    """
    return tuple( sorted( name.rsplit( "/", 1 )[ -1 ] for name in removed if name.startswith( WIKI_DIR ) and name.endswith( MARKDOWN ) ) )


def blocks( text ):
    """
    Split markdown into blocks: a line and the lines that continue it.

    Ensures:
        - joining the blocks gives the text back exactly
        - a blank line is a block of its own; a line after a blank line or after a heading, or one that opens a list item,
          a table row, a heading, a quote or a fence, starts a block; any other line continues the block before it
    """
    found = []
    for line in text.splitlines( keepends=True ):
        stripped = line.lstrip()
        previous = found[ -1 ][ -1 ] if found else ""
        if not previous.strip() or previous.startswith( HEADING ) or not line.strip() or stripped.startswith( BLOCK_STARTS ) or ORDERED_ITEM.match( stripped ):
            found.append( [ line ] )
        else:
            found[ -1 ].append( line )
    return [ "".join( block ) for block in found ]


def names_any( text, words ):
    """Say whether the text names one of the words, case ignored."""
    lowered = text.lower()
    return any( word.lower() in lowered for word in words )


def scrub( text, words ):
    """
    Drop every markdown block that names one of the words.

    Ensures:
        - returns the text without those blocks, every other block unchanged and in order
        - with no words, returns the text unchanged
    """
    return "".join( block for block in blocks( text ) if not names_any( block, words ) )


def leaks( found, keep ):
    """
    Keep only the files a search found that no keep entry covers.

    Requires:
        - found are the paths a search for the words found; keep are entries as matches takes them

    Ensures:
        - returns the sorted paths of found that match no keep entry
    """
    return sorted( path for path in found if not any( matches( path, entry ) for entry in keep ) )


# Unit tests that import or open a file a start tree does not have. Left in place they fail to import, or every test in them is red.
CLIENT_TOOL_TESTS = ( "test_ab_visual_report_classify", "test_agent_select_contract_control", "test_answer_attrition_table", "test_dom_assert_lint",
                      "test_draft_at_reveal_real_producers", "test_e2e_cached_login", "test_e2e_first_click_names_its_own_row",
                      "test_height_tolerant_fixture_reports_forgiven", "test_live_dom_check", "test_planted_doc_link_click_ignores_ambient_anchors",
                      "test_poke_mute_served_state_compare", "test_rerun_phases_7_to_11", "test_rerun_script_uses_the_shared_helpers",
                      "test_visual_aa_scatter_tolerant", "test_visual_content_shift", "test_visual_forgiven_count", "test_visual_height_tolerance",
                      "test_visual_pixel_comparator_strictness", "test_visual_pixel_tolerance",
                      # It reads the TypeScript runner, which leaves for naming a client module.
                      "test_typescript_suite_gate" )

# Pages, records, a script and tests that say how the original client looks or behaves, or list its source files (Rick, 31 December 2026).
CLIENT_DESCRIPTIONS = (
    "bug-fix-queue.md",
    "src/docs/decisions/2026.04.30-cc-session-selector-strip-and-focus-mode.md",
    "src/docs/decisions/2026.09.27-cc-transcript-console-live-stream.md",
    "src/docs/wiki/capabilities/web-client-shared-helpers.md",
    "src/docs/wiki/capabilities/process-explainer-viewer.md",
    "src/docs/wiki/capabilities/quiet-workers-by-default.md",
    "src/docs/wiki/capabilities/rest-cron-job-switches.md",
    "src/docs/websocket-configuration.md",
    "src/scripts/tfe_to_cc_phase3_live.py",
    "src/tests/smoke/test_tfe_error_capture_smoke.py",
    "src/tests/unit/test_the_card_and_the_gate_agree_about_silence.py",
    "src/tests/unit/test_reuse_needset_judge_probe.py",
    "src/tests/unit/test_broadcast_ack_type_spellings_agree.py",
    "src/tests/unit/test_task_body_overlay_cache_bust.py",
    "src/tests/unit/test_both_clients_answers_read_back_the_same.py",
    "src/tests/unit/test_queue_subscriptions_survive_the_audio_socket.py",
    "src/tests/unit/test_task_row_state_controls.py",
    "src/tests/unit/test_the_fleet_size_dial_serves_the_key_not_a_constant.py",
    "src/tests/unit/test_manager_pull_defaults_to_off.py",
    "src/tests/unit/test_the_task_list_page_shortens_the_holding_area_note.py",
    "src/tests/unit/test_the_ui_verb_vocabulary_matches_the_store.py",
    "src/tests/unit/test_closed_vs_new_counts.py",
    "src/tests/unit/test_no_batch_door_for_task_verbs.py",
    "src/tests/unit/test_no_manager_batches.py",
    "src/tests/unit/test_a_promoted_row_is_not_asked_about_twice.py",
    "src/tests/unit/test_tfe_to_cc_changes_artifact.py",
    "src/tests/unit/test_tfe_to_cc_phase3_live_harness.py",
    "src/tests/unit/fixtures/stage2-old-pairs-sample.json",
    "src/tests/unit/fixtures/stage2-old-results-slice.json",
    "src/tests/fixtures/reuse_e2e/s2-run-searches-16-members-20261009.json",
    "src/tests/unit/test_reuse_stage2_negatives.py",
    "src/tests/unit/test_reuse_stage2_fit.py",
    "src/tests/unit/test_reuse_seam_rows_file_fit.py",
)

# A table of counts by source file. A start tree keeps no entry for a file it does not have.
PATH_COUNTS = "src/conf/doc-lint-ts-counts.json"

# One entry of the wiki index; the group is the page it links to.
WIKI_ENTRY = re.compile( r"- \[\[([^\]|#]+)" )

# The current web client is what an arm builds, so no arm keeps a test, fixture, test page or page about it (Rick, 31 December 2026).
CLIENT_PATHS = ( "src/tests/unit/multiplexer", "src/tests/unit/notifications_js", "src/tests/unit/shared", "src/tests/unit/nav",
                 "src/tests/unit/broadcast_panel_js", "src/tests/unit/hybrid_tts_js", "src/tests/unit/background_jobs_js", "src/tests/unit/cron_jobs_js",
                 "src/tests/unit/diagnostic", "src/tests/unit/websocket_diagnostic_js", "src/tests/unit/lupin_app/*.test.ts", "src/tests/unit/js",
                 "src/tests/e2e_ui", "src/tests/parity_oracle", "src/tests/parity_oracle_fullpage", "src/tests/ws_channel_browser", "src/tests/ws_channel_unit",
                 "src/tests/*.html", "src/tests/smoke/test_multiplexer_*", "src/tests/websocket_smoke/test_multiplexer_transport.py",
                 "src/scripts/build-*.sh", "src/scripts/check_bundle_freshness.py", "src/docs/lupin-mpa-frontend-architecture",
                 "src/docs/plan-stubs", "src/docs/rnd-ledger.tsv",
                 "io/test-suite", "io/phase2" ) + tuple( f"src/tests/unit/{name}.py" for name in CLIENT_TOOL_TESTS ) + CLIENT_DESCRIPTIONS

# A text search reads no picture, so every picture, video, PDF and archive leaves every arm, and a start that keeps one is refused.
# The server and the sign-in pages need none of them, so the keep list is empty.
MEDIA_SUFFIXES = ( ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".svg", ".mp4", ".webm", ".mov", ".avi", ".mkv",
                   ".pdf", ".zip", ".gz", ".tgz", ".tar", ".bz2", ".xz", ".7z", ".whl", ".jar", ".docx", ".pptx", ".xlsx" )
MEDIA_KEEP     = ()

# Where tests live. A file here that names a client module and imports no server code reads the client, so it goes too.
TEST_ROOTS      = ( "src/tests/", "src/cosa/tests/" )
ACCEPTANCE_DIR  = "src/tests/experiment_acceptance/"
SERVER_IMPORT   = re.compile( r"^[ \t]*(?:from|import)[ \t]+(?:cosa\.(?!utils\.util\b)|lupin_)", re.MULTILINE )
CAPABILITY_DIR  = WIKI_DIR + "capabilities/"

# The kept files that may name a client module: server source and settings, which serve the pages or say so in a comment,
# the server's generated API reference and the acceptance tests. Server tests pass by SERVER_IMPORT, not by this list.
CLIENT_KEEP = ( "src/cosa/rest/*", "src/cosa/agents/*", "src/cosa/repo/*", "src/cosa/utils/*", "src/lupin_app/*.py", "src/lupin_cli/*", "src/lupin_mcp/*",
                "src/conf/*", "docker/*", "package.json", "tsconfig*.json", ".stylelintrc.json", "src/docs/fastapi/*",
                "src/scripts/cloud-run-validate.sh",
                "src/scripts/loc-analysis/count.py",    # a line counter that skips the vendored script folder
                ACCEPTANCE_DIR + "*" )

# File names too common to stand for one client module; their full paths are still looked for.
COMMON_NAMES = ( "index.html", "index.js", "index.ts", "types.ts", "package.json", "tsconfig.json", "README.md", "style.css", "styles.css" )
CODE_SUFFIXES = ( ".ts", ".js", ".mjs", ".html", ".css" )


def media_files( names ):
    """Return the names that are a picture, video, PDF or archive and in no MEDIA_KEEP entry."""
    return leaks( [ name for name in names if name.lower().endswith( MEDIA_SUFFIXES ) ], MEDIA_KEEP )


def client_names( tracked, client_root, host ):
    """
    Return every name by which a file can point at a non-host client module.

    Requires:
        - tracked are the frozen commit's paths; client_root is the client folder; host are the paths below it that a run is given

    Ensures:
        - returns, sorted: each other client file's path below client_root, its folder when that folder is nested and holds no host file,
          and its bare name when that is a code file's name that no host file has and is not in COMMON_NAMES
    """
    prefix  = client_root + "/"
    others  = [ name[ len( prefix ): ] for name in tracked if name.startswith( prefix ) and name[ len( prefix ): ] not in host ]
    ours    = { name.rsplit( "/", 1 )[ -1 ] for name in host } | set( COMMON_NAMES )
    found   = set( others )
    for name in others:
        folder, _, base = name.rpartition( "/" )
        if "/" in folder and not any( kept.startswith( folder + "/" ) for kept in host ): found.add( folder )
        if base.endswith( CODE_SUFFIXES ) and base not in ours: found.add( base )
    return tuple( sorted( found ) )


def name_pattern( names ):
    """
    Compile a whole-word search for the names, longest first; None for none.

    Ensures:
        - a match is not preceded or followed by a letter, digit or underscore, as `git grep -w` reads a word
    """
    if not names: return None
    return re.compile( r"(?<!\w)(?:" + "|".join( re.escape( name ) for name in sorted( names, key=len, reverse=True ) ) + r")(?!\w)" )


def is_server_test( name, text ):
    """Say whether a path is a test that imports server code, which every arm keeps."""
    return name.startswith( TEST_ROOTS ) and SERVER_IMPORT.search( text ) is not None


def client_pins( name, text, client_root, host ):
    """Say whether a wiki capability page pins a symbol of a client module outside the host."""
    if not name.startswith( CAPABILITY_DIR ) or not name.endswith( MARKDOWN ): return False
    front  = text.split( "\n---", 1 )[ 0 ]
    dotted = client_root.replace( "/", "." ) + "."
    own    = tuple( dotted + path.rsplit( ".", 1 )[ 0 ].replace( "/", "." ) + "." for path in host )
    return any( line.strip().startswith( "- " + dotted ) and not line.strip()[ 2: ].startswith( own ) for line in front.splitlines() )


def about_client( name, text, pattern, client_root, host ):
    """
    Say whether a file's content makes it a client test or page.

    Requires:
        - pattern is name_pattern of client_names, not None

    Ensures:
        - True for a capability page that pins a client module outside the host
        - True for a file under TEST_ROOTS, outside the acceptance tests, that names a client module and imports no server code
    """
    if client_pins( name, text, client_root, host ): return True
    if not name.startswith( TEST_ROOTS ) or name.startswith( ACCEPTANCE_DIR ): return False
    return not is_server_test( name, text ) and pattern.search( text ) is not None


def strip_blocks( text, pattern ):
    """Drop every markdown block the pattern matches; other blocks are unchanged."""
    return "".join( block for block in blocks( text ) if pattern.search( block ) is None )
