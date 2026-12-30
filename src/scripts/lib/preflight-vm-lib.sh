#!/bin/bash
#
# preflight-vm-lib.sh — PURE helpers for preflight-vm.sh (task 47c4801b).
#
# Every function here is VM-uncoupled: no SSH, no docker, no gcloud, no network.
# The runner (preflight-vm.sh) gathers real state and feeds it to these; that split
# is what makes the logic unit-testable, following the precedent set by
# src/scripts/lib/deploy-cloud-test-lib.sh (task d8c699aa; that lib was retired
# 2026-08-26, row 0d175dac — the precedent it set is what this file still follows).
#
# Naming: every function is prefixed `pfv_` so a `source` into the runner cannot
# collide with the runner's own names.
#
# Unit tests: src/tests/unit/deploy/test_preflight_vm_lib.py
#

# ── pfv_parse_manifest ───────────────────────────────────────────────────────
# Emit the manifest's data rows, stripped of comments and blank lines.
#
# Requires:
#   - $1 is a readable path to a TSV manifest in the vm-unversioned-manifest.tsv format
# Ensures:
#   - prints one tab-separated row per entry: local<TAB>remote<TAB>owner<TAB>mode<TAB>req
#   - '#' comment lines and blank/whitespace-only lines are dropped
#   - returns 1 (printing nothing) when the file is unreadable
#   - returns 0 with NO output for a manifest that is all comments — an empty
#     manifest is a legitimate state, NOT an error; the caller decides what it means
pfv_parse_manifest() {
    local path="$1"
    [ -r "$path" ] || return 1
    # NB: the field count is NOT validated here. A malformed row must reach
    # pfv_manifest_field, which reports it by name — dropping it silently here
    # would make a typo'd row indistinguishable from an absent one.
    grep -v '^[[:space:]]*#' "$path" | grep -v '^[[:space:]]*$'
    return 0
}

# ── pfv_manifest_field ───────────────────────────────────────────────────────
# Extract field N (1-5) from a manifest row.
#
# Requires:
#   - $1 is a manifest row, $2 is a field index 1..5
# Ensures:
#   - prints the field's value with NO trailing newline, matching pfv_classify_probe.
#     `cut` appends one; it is stripped here so every printf-style helper in this lib
#     has the same output contract and a caller can compare with `=` without $( ) first
#   - returns 2 and prints nothing when the row has fewer than 5 tab-separated
#     fields — a short row is a MALFORMED MANIFEST, not a missing value, and the
#     two must not collapse onto the same empty string
pfv_manifest_field() {
    pfv_row_field "$1" "$2" 5
}

# ── pfv_row_field ────────────────────────────────────────────────────────────
# Generic TSV field extractor with an arity floor.
#
# Requires:
#   - $1 = row, $2 = field index, $3 = minimum field count the row must have
# Ensures:
#   - prints the field with NO trailing newline
#   - returns 2 and prints nothing when the row has fewer than $3 fields
#   - returns 3 and prints nothing to stdout when awk or cut itself fails; stderr
#     names the tool and its exit status. A failed tool is not a short row, and
#     reading it as one dropped a contract row without a word (row 5c1413eb)
#   - the arity floor is a PARAMETER, not a constant, so the manifest (5 columns)
#     and the env contract (6 columns) share one implementation and cannot drift
#     into two subtly different parsers — which is the very defect class this
#     whole body of work exists to remove
pfv_row_field() {
    local row="$1" idx="$2" min="$3"
    local n field rc
    n="$( printf '%s' "$row" | awk -F'\t' '{ print NF }' )"; rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "pfv_row_field: awk failed (exit $rc) counting the fields of: $row" >&2
        return 3
    fi
    [ "$n" -ge "$min" ] 2>/dev/null || return 2
    field="$( printf '%s' "$row" | cut -d"$( printf '\t' )" -f"$idx" )"; rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "pfv_row_field: cut failed (exit $rc) reading field $idx of: $row" >&2
        return 3
    fi
    printf '%s' "$field"
}

# ── pfv_contract_field ───────────────────────────────────────────────────────
# Field N (1-6) of an env-contract.tsv row.
#
# Requires:  $1 = row, $2 = index 1..6
# Ensures:   as pfv_row_field with an arity floor of 6
pfv_contract_field() {
    pfv_row_field "$1" "$2" 6
}

# ── pfv_req_effective ────────────────────────────────────────────────────────
# Resolve a contract `req` field to REQUIRED or OPTIONAL against the LIVE env.
#
# WHY THIS EXISTS (2026-07-26, first real `preflight pre` run — 7 warnings, 5 of
# them false). The contract already said these vars were OPTIONAL and the runner
# still reported UNSET-and-optional as UNKNOWN-WARN with a remedy. An OPTIONAL var
# that is absent is COMPLIANT; warning on it makes a reader triage a non-defect
# every run, which is how a reader learns to stop reading the tier — and then the
# one real warning is invisible. Same defect class as b5b6d252.
#
# It also adds the form the flat OPTIONAL/REQUIRED split could not express:
#
#     OPTIONAL_UNLESS:<VAR>=<VALUE>
#
# meaning "REQUIRED exactly when <VAR> currently equals <VALUE>, OPTIONAL otherwise".
# The Vertex trio is why. All three absent is a SAFE, coherent state — Vertex is off.
# The dangerous state is a PARTIAL set: CLAUDE_CODE_USE_VERTEX=1 with no
# CLOUD_ML_REGION yields model-not-found, which the CC wizard mis-reports as
# "permission denied" (the contract's own note on that row). A flat OPTIONAL cannot
# distinguish the safe emptiness from the dangerous half-fill, so it warned on the
# safe one and would have stayed quiet on the dangerous one — the alarm was
# loudest exactly where nothing was wrong.
#
# Requires:
#   - $1 = the contract's req field, verbatim
# Ensures:
#   - prints REQUIRED for "REQUIRED", or for OPTIONAL_UNLESS whose condition HOLDS
#   - prints OPTIONAL for "OPTIONAL", or for OPTIONAL_UNLESS whose condition does not
#   - an unparseable OPTIONAL_UNLESS prints REQUIRED — a malformed condition must not
#     silently downgrade an assertion; not-knowing makes the waiver unsafe
#   - prints REQUIRED for any unrecognised value, for the same reason
#   - never raises; reads the env, writes nothing
pfv_req_effective() {
    local req="$1"
    case "$req" in
        OPTIONAL) printf 'OPTIONAL'; return 0 ;;
        REQUIRED) printf 'REQUIRED'; return 0 ;;
        OPTIONAL_UNLESS:*)
            local cond var val observed
            cond="${req#OPTIONAL_UNLESS:}"
            case "$cond" in
                *=*) ;;
                *)   printf 'REQUIRED'; return 0 ;;    # malformed ⇒ assert, never waive
            esac
            var="${cond%%=*}"
            val="${cond#*=}"
            [ -n "$var" ] || { printf 'REQUIRED'; return 0; }
            observed="$( eval "printf '%s' \"\${$var:-}\"" )"
            if [ "$observed" = "$val" ]; then printf 'REQUIRED'; else printf 'OPTIONAL'; fi
            return 0 ;;
        *) printf 'REQUIRED'; return 0 ;;
    esac
}

# ── pfv_contract_push_env_names ──────────────────────────────────────────────
# The set of env vars `lupin-vm.sh push-env` is contractually responsible for
# writing to the VM's ~/.bashrc, DERIVED from env-contract.tsv (R3b).
#
# WHY THIS EXISTS: env-contract.tsv's own header says push-env "SHOULD generate
# from this file rather than carrying its own hardcoded echo list (follow-on;
# the list is duplicated today)". Until this function the contract had ONE
# consumer (preflight check A1) where it needed TWO — so a var could be added
# to the contract, asserted by preflight, and never written by push-env. The
# operator's remedy for that preflight failure is "run push-env", which would
# not have fixed it. An alarm whose prescribed remedy cannot clear it is worse
# than no alarm.
#
# The selection predicate is the contract's own columns, not a second list:
#   surface  HOST or BOTH  — CONTAINER-only vars are compose's job, not bashrc's
#   writer   mentions push-env
# LUPIN_API_KEY is excluded by the DATA, not by a special case here: its writer
# column reads "minted ON the target" precisely because the key is validated
# per-database and a dev-box value can never authenticate against the VM.
#
# Requires:
#   - $1 is a readable env-contract.tsv path
#
# Ensures:
#   - prints each qualifying var NAME on its own line, in contract order
#   - returns 1 and prints nothing when $1 is unreadable — an unreadable
#     contract is a BROKEN INPUT, and must not read as "no vars to write",
#     which would let push-env silently write nothing and report success
#   - returns 0 with NO output when the contract is readable but has no
#     qualifying row; that is a legitimate (if unlikely) empty answer and is
#     deliberately distinguished from the unreadable case above
#   - malformed rows (fewer than 6 fields) are SKIPPED, not guessed at; the
#     contract's own well-formedness is check A1's assertion, not this one's
#   - returns 1 when awk or cut fails on a row, with the cause on stderr; the
#     names printed before the failure are not a complete set and must be
#     discarded. A tool failure is never read as a malformed row
pfv_contract_push_env_names() {
    local contract="$1" row name surface writer rc
    [ -r "$contract" ] || return 1
    while IFS= read -r row; do
        [ -n "$row" ] || continue
        name="$( pfv_contract_field "$row" 1 )"; rc=$?
        [ "$rc" -eq 2 ] && continue
        [ "$rc" -eq 0 ] || return 1
        surface="$( pfv_contract_field "$row" 2 )" || return 1
        writer="$(  pfv_contract_field "$row" 3 )" || return 1
        case "$surface" in HOST|BOTH) ;; *) continue ;; esac
        case "$writer"  in *push-env*) ;; *) continue ;; esac
        printf '%s\n' "$name"
    done < <( pfv_parse_manifest "$contract" )
    return 0
}

# ── pfv_contract_remedy ──────────────────────────────────────────────────────
# The remedy line for a failing/unset contract var, DERIVED from the var's own
# `writer` column rather than assumed.
#
# WHY THIS EXISTS — found live 2026-07-26 by running preflight after wiring R3b.
# A1 hardcoded "lupin-vm.sh push-env" as the remedy for EVERY host var. Four of
# the contract's vars are not push-env's to write, and the contract says so in
# the column right next to them:
#     LUPIN_API_KEY                writer = minted ON the target
#     CLAUDE_CODE_USE_VERTEX       writer = operator ~/.bashrc
#     ANTHROPIC_VERTEX_PROJECT_ID  writer = operator ~/.bashrc
#     CLOUD_ML_REGION              writer = operator ~/.bashrc
# So the instrument told the operator to run a command that CANNOT clear the
# alarm — for LUPIN_API_KEY it is worse than useless, because push-env
# deliberately refuses to ship a per-database key and running it would look like
# compliance while changing nothing.
#
# This is the same defect R3b closes on the WRITE side, surviving on the READ
# side: one fact (who writes this var) asserted in two places, with nothing
# comparing them. Now there is one place, and it is the contract.
#
# Requires:
#   - $1 = the row's writer field, $2 = the var name
#
# Ensures:
#   - prints a remedy string with NO trailing newline
#   - an UNRECOGNIZED writer yields a remedy that names the writer verbatim and
#     points at the contract, rather than guessing a command. A wrong remedy is
#     more expensive than an honest "the contract says X writes this" — the
#     operator can act on the second and is misled by the first
pfv_contract_remedy() {
    local writer="$1" name="$2"
    case "$writer" in
        *push-env*)
            printf '%s' "lupin-vm.sh push-env   # writes $name to the VM ~/.bashrc" ;;
        *minted*)
            printf '%s' "MINT it on the target (push-env deliberately will NOT ship this): create_service_account_postgres.py with LUPIN_ENV=testing, then export $name by hand. A dev-box value can never validate against the VM's own database." ;;
        *operator*)
            printf '%s' "set $name by hand in the operator's ~/.bashrc on that machine (contract writer: $writer) — push-env does NOT write it" ;;
        *cloud-gpu.env*)
            printf '%s' "add $name to cloud-gpu.env on the VM (git-ignored, VM-local; ship the file with: lupin-vm.sh push-unversioned)" ;;
        *compose*)
            printf '%s' "set $name in the compose environment: block (contract writer: $writer)" ;;
        *)
            printf '%s' "no known remedy path — env-contract.tsv names the writer as '$writer' for $name; fix it there or at that writer" ;;
    esac
}

# ── pfv_compose_strip_comments ───────────────────────────────────────────────
# Print a compose file with its YAML comments removed, line for line.
#
# Requires:  $1 = path to a readable compose file
# Ensures:
#   - a `#` starts a comment only where YAML says it does: at the start of a line, or
#     after whitespace, and OUTSIDE quoted scalars. So `key: "a # b"` keeps its whole
#     value, and `key: v # ${X}` loses `# ${X}`
#   - a quote OPENS a quoted scalar only where a scalar can start (after indentation, or
#     after `:`, `-`, `[`, `{` or `,` and optional spaces). An apostrophe inside a plain
#     scalar — `KEY: it's` — is text, not a quote
#   - quote state CARRIES across lines, because a YAML quoted scalar may span lines; a
#     `#` on a continuation line is text. Inside double quotes a backslash escapes the
#     next character; inside single quotes `''` is the escaped quote
#   - a BLOCK SCALAR (a value of `|` or `>`, with optional chomping/indent indicators)
#     is text: every following line indented deeper than the line that opened it, and
#     every blank line within it, prints verbatim. Compose interpolates block-scalar
#     content (a `command: |` script), so a `#` there must not hide a reference
#   - line count is preserved (a comment-only line prints as an empty line), so a
#     line number in the output is a line number in the file
#   - an unreadable file prints nothing and returns 2
pfv_compose_strip_comments() {
    local path="$1"
    [ -r "$path" ] || return 2
    awk '
    function indent_of( s ) { match( s, /^[ \t]*/ ); return RLENGTH }
    BEGIN { sq = 0; dq = 0; block = -1 }
    {
        line = $0
        # Inside a block scalar: deeper-indented and blank lines are content, verbatim.
        if ( block >= 0 ) {
            if ( line ~ /^[ \t]*$/ || indent_of( line ) > block ) { print line; next }
            block = -1
        }
        out = ""; prev = " "; last = ""
        if ( !sq && !dq ) last = "^"          # a new line is a place a scalar can start
        n = length( line )
        for ( i = 1; i <= n; i++ ) {
            c = substr( line, i, 1 )
            if ( dq ) {
                out = out c
                if ( c == "\\" && i < n ) { i++; out = out substr( line, i, 1 ); prev = "x"; continue }
                if ( c == "\"" ) { dq = 0; last = "x" }
            } else if ( sq ) {
                out = out c
                if ( c == "\047" ) {
                    if ( substr( line, i + 1, 1 ) == "\047" ) { i++; out = out "\047"; prev = "x"; continue }
                    sq = 0; last = "x"
                }
            } else if ( c == "#" && ( prev == " " || prev == "\t" || i == 1 ) ) {
                break
            } else {
                out = out c
                if ( c == " " || c == "\t" ) { prev = c; continue }
                starts = ( last == "^" || last == ":" || last == "-" || last == "[" || last == "{" || last == "," )
                if ( c == "\"" && starts ) dq = 1
                else if ( c == "\047" && starts ) sq = 1
                last = c
            }
            prev = c
        }
        # A value of `|` or `>` (plus indicators) opens a block scalar on the next line.
        if ( !sq && !dq && out ~ /(^|[:-][ \t]+)[|>][-+0-9]*[ \t]*$/ ) block = indent_of( line )
        print out
    }' "$path"
}

# ── pfv_compose_var_regime ───────────────────────────────────────────────────
# How does THIS compose file treat this variable? (row b5ca8fd5)
#
# WHY DERIVE INSTEAD OF DECLARING (Mr. Radio's ruling, 2026-07-27)
#   env-contract.tsv has ONE `requirement` column, and the venues disagree:
#       docker-compose.cloud-gpu.yml:193   ${LUPIN_MODEL_SERVER_URL:?…}       required
#       docker-compose.yml:193,299         ${LUPIN_MODEL_SERVER_URL:-http://…} defaulted
#       (a third venue, docker-compose.cloud-test.yml, hardcoded it outright; that file
#        was retired 2026-08-26, row 0d175dac — the two above still disagree)
#   The obvious fix is a per-venue requirement column. That would be a SECOND
#   authority for a fact compose already states — the shape decision 2b20a6d6 found
#   with FOUR authorities for "which store backs this data" and no comparator
#   between them. The compose interpolation regime IS the requirement, declared
#   where the venue is defined. Adding a column duplicates it; deriving reads it.
#
# ⚠️ THE RISK THIS TRADE ACCEPTS: it replaces a STATED fact with a PARSED one, so
#   this parser becomes the authority. A parser that silently mis-classifies a form
#   nobody enumerated does it quietly, at a rate that reads like noise. So every
#   form in the compose grammar is enumerated EXPLICITLY, and anything else is a
#   loud UNKNOWN — never a default to OPTIONAL, which would waive an assertion by
#   accident.
#
# THE FULL GRAMMAR (docker compose interpolation), all seven forms:
#     ${VAR}       BARE       unset interpolates to empty; compose only WARNS
#     ${VAR:-d}    DEFAULTED  default when unset OR empty
#     ${VAR-d}     DEFAULTED  default when unset only
#     ${VAR:?e}    REQUIRED   compose ABORTS when unset OR empty
#     ${VAR?e}     REQUIRED   compose ABORTS when unset only
#     ${VAR:+r}    ALTERNATE  substitutes only when SET; unset is fine
#     ${VAR+r}     ALTERNATE  substitutes only when set (even if empty)
#   Measured 2026-07-27 across every docker-compose*.yml in the repo: 27
#   interpolations total = 13 `:?` + 13 `:-` + 1 bare, and the three classes sum to
#   the total (a count that did NOT reconcile is what exposed my first, broken
#   tally). The other four forms are absent TODAY — which is not a reason to leave
#   them unhandled, because absence now is not absence later.
#
# Requires:
#   - $1 = path to a compose file, $2 = variable name
# Ensures:
#   - prints exactly one of:
#       REQUIRED | DEFAULTED | ALTERNATE | BARE | LITERAL | ABSENT | CONFLICT | UNKNOWN
#   - returns 0 for a confidently-classified regime, 2 for CONFLICT/UNKNOWN and for
#     an unreadable file or empty name — the caller must treat 2 as
#     cannot-determine, never as a pass
#   - LITERAL means the name appears as a compose KEY with a hardcoded value and is
#     interpolated NOWHERE — cloud-test.yml's shape. The env var is not consulted at
#     all on that venue, so asserting the HOST/container env for it would be asking
#     about a knob that is not wired
#   - CONFLICT means ONE file interpolates the same var under two different
#     operators. That is a real inconsistency in the file, and reporting it as
#     either requirement would pick a side silently
#   - matching is anchored on the character AFTER the name, so ${LUPIN_ROOT} and
#     ${LUPIN_ROOT_EXTRA} can never be confused for one another
#   - YAML COMMENTS ARE NOT READ. Compose never interpolates a comment, so a comment
#     that mentions a variable is not a reference to it (see pfv_compose_strip_comments)
pfv_compose_var_regime() {
    local path="$1" name="$2" ops="" n=0 op pat body
    [ -r "$path" ] || { printf 'UNKNOWN'; return 2; }
    [ -n "$name" ] || { printf 'UNKNOWN'; return 2; }

    # Every search below reads the file as COMPOSE reads it: comments removed. Row
    # abe4188d's VM deploy was blocked by exactly this — docker-compose.cloud-gpu.yml
    # requires LUPIN_BRIDGE_GID as `${LUPIN_BRIDGE_GID:?…}` and a later COMMENT names
    # it as `${LUPIN_BRIDGE_GID}`, so the reader saw REQUIRED plus BARE and reported
    # CONFLICT about a file that compose reads without any conflict at all.
    body="$( pfv_compose_strip_comments "$path" )"

    # ⚠️ STRUCTURED AS "IS IT REFERENCED AT ALL?" THEN "WHICH OPERATOR?", DELIBERATELY.
    # The first cut of this function matched only the KNOWN operators in one regex.
    # That made an UNENUMERATED operator — say `${VAR:%odd}` — fail to match at all,
    # so the var fell through to the not-interpolated branch and was reported
    # **ABSENT: not present in this file**, about a variable sitting right there on
    # line N. My own negative control caught it, because the verdict was predicted
    # before the run.
    #
    # That is the parser's reach standing in for the file's content — the same defect
    # class this instrument exists to remove, in the instrument. The tier happened to
    # land safe (ABSENT maps to UNDETERMINED, not OPTIONAL), but the FACT reported was
    # false, and a reader would have concluded the venue does not wire the var.
    #
    # ⇒ Detect the reference FIRST, on the name alone. Only then classify. Anything
    #   referenced-but-unclassifiable is a loud UNKNOWN.

    # Referenced as ${NAME…} or as braceless $NAME. Braceless is legal compose
    # (equivalent to a bare ${NAME}) and appears ZERO times in this repo today —
    # which is a reason to handle it, not a reason to skip it.
    local braced=false bare_ref=false
    grep -qE '\$\{'"$name"'([^A-Za-z0-9_]|$)'  <<<"$body" && braced=true
    grep -qE '\$'"$name"'([^A-Za-z0-9_{]|$)'   <<<"$body" && bare_ref=true

    if [ "$braced" = true ]; then
        # EVERY form in the grammar, tried longest-operator-first so `:-` is never
        # read as a bare `-`. This list IS the enumeration; adding a compose operator
        # means adding a line here, and forgetting to yields UNKNOWN rather than a
        # confident wrong answer.
        for pat in ':-:DEFAULTED' ':\?:REQUIRED' ':\+:ALTERNATE' \
                   '-:DEFAULTED'  '\?:REQUIRED'  '\+:ALTERNATE' '}:BARE'; do
            op="${pat##*:}"
            local sym="${pat%:*}"
            if grep -qE '\$\{'"$name$sym" <<<"$body"; then
                case " $ops " in *" $op "*) ;; *) ops="$ops $op"; n=$(( n + 1 )) ;; esac
            fi
        done
        # Referenced with braces but matching NO known operator ⇒ a form this reader
        # does not understand. Say so.
        [ "$n" -eq 0 ] && { printf 'UNKNOWN'; return 2; }
    fi

    if [ "$bare_ref" = true ]; then
        case " $ops " in *" BARE "*) ;; *) ops="$ops BARE"; n=$(( n + 1 )) ;; esac
    fi

    # One file interpolating the same var under two operators is a real
    # inconsistency in that file. Reporting either requirement would pick a side
    # silently.
    if [ "$n" -gt 1 ]; then printf 'CONFLICT'; return 2; fi
    if [ "$n" -eq 1 ]; then printf '%s' "${ops# }"; return 0; fi

    # Not referenced anywhere. Distinguish "wired to a hardcoded value here" from
    # "not present at all" — collapsing them would report a var this venue
    # deliberately pins as though the venue had forgotten it.
    if grep -qE "^[[:space:]]*$name:" <<<"$body"; then
        printf 'LITERAL'; return 0
    fi
    printf 'ABSENT'; return 0
}

# ── pfv_regime_requirement ───────────────────────────────────────────────────
# Map a compose regime to the requirement tier preflight should assert at.
#
# Requires:  $1 = a regime token from pfv_compose_var_regime
# Ensures:
#   - prints REQUIRED for REQUIRED (compose itself aborts the bring-up without it,
#     so asserting it as blocking adds NO new abort surface — it moves an existing
#     failure earlier and gives it a name)
#   - prints OPTIONAL for DEFAULTED / ALTERNATE / BARE — in all three, an unset var
#     is a state compose tolerates
#   - prints UNDETERMINED for LITERAL / ABSENT / CONFLICT / UNKNOWN / anything else.
#     ⚠️ An UNRECOGNIZED token maps to UNDETERMINED, never to OPTIONAL: a typo or a
#     future regime must surface as "I cannot tell", because silently waiving an
#     assertion is the failure this whole file exists to prevent, and it is the
#     quiet one
pfv_regime_requirement() {
    case "$1" in
        REQUIRED)                    printf 'REQUIRED'     ; return 0 ;;
        DEFAULTED|ALTERNATE|BARE)    printf 'OPTIONAL'     ; return 0 ;;
        *)                           printf 'UNDETERMINED' ; return 2 ;;
    esac
}

# ── pfv_requirement_agrees ───────────────────────────────────────────────────
# Does the CONTRACT's requirement column agree with what the compose file does?
#
# WHY THIS IS THE HALF THAT PAYS FOR THE TRADE: deriving the requirement removes a
# duplicate authority, but the contract column still exists and is still read by
# other consumers (pfv_contract_push_env_names, the coverage comparator). Two
# authorities with nothing comparing them is the defect; two authorities WITH a
# comparator is a check. This is the comparator.
#
# Requires:  $1 = contract requirement field (verbatim), $2 = derived requirement
# Ensures:
#   - returns 0 when they agree, 1 when they DISAGREE, 2 when the comparison cannot
#     be made (derived is UNDETERMINED, or either side is empty)
#   - the contract side is resolved through pfv_req_effective first, so an
#     OPTIONAL_UNLESS row is compared on what it means RIGHT NOW rather than on its
#     literal text
#   - a 2 is never an agreement. A comparator that answers "fine" whenever it cannot
#     parse its input is quietest exactly when something has changed underneath it
pfv_requirement_agrees() {
    local contract_req="$1" derived="$2" effective
    [ -n "$contract_req" ] || return 2
    [ -n "$derived" ]      || return 2
    [ "$derived" = "UNDETERMINED" ] && return 2
    effective="$( pfv_req_effective "$contract_req" )"
    [ "$effective" = "$derived" ] && return 0
    return 1
}

# ── pfv_config_block_id ──────────────────────────────────────────────────────
# Extract the `config_block_id=<value>` token from a LUPIN_CONFIG_MGR_CLI_ARGS
# string.
#
# Requires:  $1 = the full CLI-args string (may contain other space-separated tokens)
# Ensures:
#   - prints the block id with NO trailing newline, returns 0
#   - returns 2 and prints nothing when no config_block_id token is present —
#     ABSENT and EMPTY must not collapse, because "the knob is missing" and
#     "the knob is set to nothing" have different remedies
pfv_config_block_id() {
    local args="$1" tok
    tok="$( printf '%s' "$args" | tr ' ' '\n' | grep -m1 '^config_block_id=' || true )"
    [ -n "$tok" ] || return 2
    printf '%s' "${tok#config_block_id=}"
}

# ── pfv_env_block_agree ──────────────────────────────────────────────────────
# Do LUPIN_ENV and the INI block id name the SAME environment? (R4)
#
# WHY THIS EXISTS: two knobs with similar names, set side by side in every
# compose file, choosing COUPLED facts — and nothing compares them.
#   LUPIN_ENV                  chooses the DATABASE.  cloud-test.yml's own
#                              comment says it is "never inferred".
#   config_block_id            chooses the INI BLOCK.
# They can disagree silently, and the failure mode is the worst kind: an app
# reading testing config while writing to the development database, or the
# reverse. Nothing crashes. All four shipped service blocks agree TODAY, which
# is exactly why this needs a comparator rather than an inspection — agreement
# now is not a property, it is a coincidence nobody is holding in place.
#
# THE AGREEMENT RULE, stated so it can be argued with:
#   strip a leading "Lupin:+", take the segment before the first "-", lowercase,
#   and require equality with a lowercased LUPIN_ENV. The suffix is deliberately
#   ignored — "Lupin:+Testing-GCS" is a testing block with a storage variant,
#   and treating the variant as a disagreement would make the check cry wolf on
#   the shipped configuration.
#
# Requires:  $1 = LUPIN_ENV value, $2 = config block id
# Ensures:
#   - returns 0 when they agree, 1 when they DISAGREE
#   - returns 2 (UNDETERMINED) when either input is empty, or when the block id
#     does not carry the "Lupin:+" prefix this rule knows how to read. An
#     unreadable block id is NOT reported as agreement: a comparator that
#     answers "fine" whenever it cannot parse its input is quietest exactly
#     when something has changed underneath it. Callers must treat 2 as
#     blocking-and-loud, not as a pass
pfv_env_block_agree() {
    local lupin_env="$1" block_id="$2" head
    [ -n "$lupin_env" ] || return 2
    [ -n "$block_id" ]  || return 2
    case "$block_id" in Lupin:+*) ;; *) return 2 ;; esac
    head="${block_id#Lupin:+}"
    head="${head%%-*}"
    [ -n "$head" ] || return 2
    [ "$( printf '%s' "$head" | tr '[:upper:]' '[:lower:]' )" \
      = "$( printf '%s' "$lupin_env" | tr '[:upper:]' '[:lower:]' )" ] && return 0
    return 1
}

# ── pfv_secret_fingerprint ───────────────────────────────────────────────────
# A comparable fingerprint for a secret VALUE, never the value itself (R2).
#
# WHY A FINGERPRINT AND NOT THE VALUE: the whole point of `creds-status` is to
# print several authorities SIDE BY SIDE so a divergence is visible. Printing the
# secrets would make the tool itself the leak — and it would be run precisely
# when someone is already confused, i.e. when they are most likely to paste the
# output somewhere.
#
# Requires:
#   - $1 = the value (may be empty)
#
# Ensures:
#   - prints "sha256:<first 12 hex>" for a non-empty value, returns 0
#   - prints "EMPTY" and returns 2 for a present-but-empty value — a key file
#     that exists and holds nothing is a DIFFERENT failure from one that is
#     missing, and the two have different remedies. Collapsing them is how a
#     truncated write reads as "not configured yet"
#   - returns 3 and prints "NO-SHA-TOOL" when no sha256 utility exists, rather
#     than printing something that looks like a fingerprint
pfv_secret_fingerprint() {
    local value="$1" sum
    if [ -z "$value" ]; then printf 'EMPTY'; return 2; fi
    if   command -v sha256sum >/dev/null 2>&1; then sum="$( printf '%s' "$value" | sha256sum | cut -c1-12 )"
    elif command -v shasum    >/dev/null 2>&1; then sum="$( printf '%s' "$value" | shasum -a 256 | cut -c1-12 )"
    else printf 'NO-SHA-TOOL'; return 3; fi
    printf 'sha256:%s' "$sum"
}

# ── pfv_read_secret_file ─────────────────────────────────────────────────────
# Read a secret file, distinguishing every way it can fail to yield a value.
#
# WHY FOUR STATES AND NOT A STRING-OR-EMPTY: the 2026-07-25 outage was a key file
# that EXISTED and was UNREADABLE (mode 600, uid 1001) — `os.path.exists()` said
# yes and a plain `cat` by the SSH user printed nothing, with no error. A reader
# that returns "" for absent, unreadable, and empty alike cannot tell the
# operator which of three different things to do.
#
# Requires:  $1 = path
# Ensures:
#   - prints the trimmed contents and returns 0 when readable and non-empty
#   - prints ABSENT (1) / UNREADABLE (2) / EMPTY (3), each distinct, otherwise
pfv_read_secret_file() {
    local path="$1" content
    [ -e "$path" ] || { printf 'ABSENT'; return 1; }
    [ -r "$path" ] || { printf 'UNREADABLE'; return 2; }
    content="$( tr -d '\n\r' < "$path" 2>/dev/null )"
    [ -n "$content" ] || { printf 'EMPTY'; return 3; }
    printf '%s' "$content"
}

# ── pfv_fingerprints_agree ───────────────────────────────────────────────────
# Do a set of fingerprints all name the same secret?
#
# Requires:  "$@" = zero or more fingerprint strings
# Ensures:
#   - returns 0 when every COMPARABLE fingerprint is identical
#   - returns 1 when two comparable fingerprints differ
#   - returns 2 when FEWER THAN TWO comparable fingerprints were supplied —
#     "they all agree" is not a claim one value can support, and reporting
#     agreement from a single surface is how a lone stale key reads as verified.
#     Non-fingerprints (ABSENT/UNREADABLE/EMPTY/UNAVAILABLE/NO-SHA-TOOL) are
#     excluded from the comparison rather than counted as a mismatch: an absent
#     surface is a fact about coverage, not a disagreement about the value
pfv_fingerprints_agree() {
    local first="" fp n=0
    for fp in "$@"; do
        case "$fp" in sha256:*) ;; *) continue ;; esac
        n=$(( n + 1 ))
        if [ -z "$first" ]; then first="$fp"
        elif [ "$fp" != "$first" ]; then return 1; fi
    done
    [ "$n" -ge 2 ] || return 2
    return 0
}

# ── pfv_shape_matches ────────────────────────────────────────────────────────
# Validate an env var's VALUE against the SHAPE its contract row declares.
#
# Requires:
#   - $1 = observed value, $2 = shape token, $3 = the VM root prefix (for PATH_VM)
# Ensures:
#   - returns 2 when the value is EMPTY — unset is a distinct outcome from wrong,
#     and the two have different remedies
#   - returns 0 when the value satisfies the shape, 1 when it does not
#   - an UNRECOGNIZED shape token returns 0 (accept) and is NOT treated as a
#     failure of the VALUE: a typo in the contract must not be reported as a
#     broken environment. The contract's own well-formedness is a separate
#     assertion, and conflating the two would send the operator to the wrong file
#   - SECRET is never pattern-matched, only checked non-empty — a shape rule that
#     inspected a secret's content would be one more place a secret can leak
pfv_shape_matches() {
    local value="$1" shape="$2" vm_prefix="$3"
    [ -n "$value" ] || return 2
    case "$shape" in
        PATH_VM)
            pfv_env_is_vm_path "$value" "$vm_prefix"
            local rc=$?
            # 0 = ok; anything else (dev path, wrong root) is a shape failure here.
            [ "$rc" -eq 0 ] && return 0
            return 1 ;;
        PATH_ANY)
            case "$value" in /*) return 0 ;; *) return 1 ;; esac ;;
        EMAIL)
            case "$value" in *?@?*.?*) return 0 ;; *) return 1 ;; esac ;;
        NUMERIC)
            case "$value" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac ;;
        ENUM:*)
            local allowed="${shape#ENUM:}" one
            local IFS='|'
            for one in $allowed; do
                [ "$value" = "$one" ] && return 0
            done
            return 1 ;;
        SECRET|LITERAL)
            return 0 ;;
        *)
            return 0 ;;
    esac
}

# ── pfv_mode_matches ─────────────────────────────────────────────────────────
# Compare an observed octal mode against an expected one.
#
# Requires:
#   - $1 = observed mode (e.g. "644", "0644", "2770"), $2 = expected ("-" = skip)
# Ensures:
#   - returns 0 when expected is "-" (assertion deliberately waived)
#   - returns 0 on an exact match after normalizing a leading zero, so "0644"
#     and "644" agree — `stat` output differs by platform and a false RED from
#     formatting is the instrument lying, not a finding
#   - returns 1 on a real mismatch
#   - returns 2 when the observed value is empty (could not be read) — UNKNOWN is
#     never folded into a pass (the secret_drift rule)
pfv_mode_matches() {
    local observed="$1" expected="$2"
    [ "$expected" = "-" ] && return 0
    [ -n "$observed" ]    || return 2
    # Normalize: strip leading zeros but keep at least 3 digits of significance.
    local o e
    o="$( printf '%s' "$observed" | sed 's/^0*\([0-7][0-7][0-7][0-7]*\)$/\1/' )"
    e="$( printf '%s' "$expected" | sed 's/^0*\([0-7][0-7][0-7][0-7]*\)$/\1/' )"
    [ "$o" = "$e" ] && return 0
    return 1
}

# ── pfv_mode_within ──────────────────────────────────────────────────────────
# Say whether an observed octal mode grants nothing beyond a ceiling mode.
#
# Requires:
#   - $1 = observed octal mode (as `stat -c %a` prints it), $2 = ceiling octal mode
# Ensures:
#   - returns 0 when every permission bit set in $1 is also set in $2 (750 is within 750 and 700; 755 is not)
#   - returns 1 when $1 grants any bit $2 does not
#   - returns 2 when either value is empty or not octal (UNKNOWN is never folded into a pass)
pfv_mode_within() {
    local observed="$1" ceiling="$2"
    case "$observed" in ""|*[!0-7]*) return 2 ;; esac
    case "$ceiling"  in ""|*[!0-7]*) return 2 ;; esac
    [ $(( 8#$observed & ~8#$ceiling & 8#7777 )) -eq 0 ]
}

# ── pfv_owner_matches ────────────────────────────────────────────────────────
# Compare an observed numeric uid:gid against an expected one.
#
# Requires:
#   - $1 = observed "uid:gid", $2 = expected "uid:gid" ("-" = skip)
# Ensures:
#   - returns 0 when expected is "-"
#   - returns 0 on exact match, 1 on mismatch, 2 when observed is empty
#   - comparison is NUMERIC-STRING exact: a name ("rruiz:rruiz") never matches a
#     number, deliberately. The whole persona-404 defect was a uid divergence that
#     read fine by NAME on each side (bug: host 1721846087 vs container 1001).
pfv_owner_matches() {
    local observed="$1" expected="$2"
    [ "$expected" = "-" ] && return 0
    [ -n "$observed" ]    || return 2
    [ "$observed" = "$expected" ] && return 0
    return 1
}

# ── pfv_diff_mount_sets ──────────────────────────────────────────────────────
# Report compose-declared mount targets that are ABSENT from the running set.
#
# Requires:
#   - $1 = newline-separated list of DECLARED container paths (from the compose file)
#   - $2 = newline-separated list of RUNNING container paths (from docker inspect)
# Ensures:
#   - prints one missing target per line, sorted; prints nothing when none are missing
#   - returns 0 when nothing is missing, 1 when at least one is
#   - the comparison is ONE-WAY by design: a running container legitimately carries
#     mounts the compose file does not declare (anonymous volumes, runtime binds), so
#     an extra is not a defect. A DECLARED-but-absent one always is — it means the
#     container predates the compose edit (mount tables are fixed at creation).
pfv_diff_mount_sets() {
    local declared="$1" running="$2"
    local missing
    missing="$( comm -23 \
        <( printf '%s\n' "$declared" | grep -v '^[[:space:]]*$' | sort -u ) \
        <( printf '%s\n' "$running"  | grep -v '^[[:space:]]*$' | sort -u ) )"
    [ -z "$missing" ] && return 0
    printf '%s\n' "$missing"
    return 1
}

# ── pfv_env_is_vm_path ───────────────────────────────────────────────────────
# Assert an env var's value is a VM path, not a dev-box path.
#
# Requires:
#   - $1 = the value to check, $2 = the VM root prefix it must start with
# Ensures:
#   - returns 2 when the value is EMPTY (unset var — a distinct failure from wrong)
#   - returns 3 when the value looks like a DEV-BOX path (/mnt/DATA01/...) — reported
#     separately because the remedy differs: unset means "run push-env", whereas a dev
#     path means "push-env shipped the wrong values", and conflating them sends the
#     operator down the wrong branch
#   - returns 0 when it starts with the VM prefix, 1 otherwise
pfv_env_is_vm_path() {
    local value="$1" vm_prefix="$2"
    [ -n "$value" ] || return 2
    case "$value" in
        /mnt/DATA01/*) return 3 ;;
    esac
    case "$value" in
        "$vm_prefix"*) return 0 ;;
    esac
    return 1
}

# ── pfv_venv_is_foreign ──────────────────────────────────────────────────────
# Detect the trap that cost a whole bring-up: $LUPIN_ROOT/.venv is a SYMLINK into
# another service's venv (.venv-arbiter, uid 1001, python 3.10). The dev box masks
# this completely — there .venv is operator-owned, so the check cannot be developed
# by observation on dev alone.
#
# Requires:
#   - $1 = the resolved venv path, $2 = "true"/"false" is-a-symlink, $3 = its owner uid,
#     $4 = the expected operator uid
# Ensures:
#   - returns 1 when it is a symlink AND owned by a uid other than the operator's
#   - returns 2 when it is a symlink owned by the operator (suspicious, not fatal)
#   - returns 0 otherwise
#   - a non-symlink is ALWAYS 0 regardless of owner: a real directory owned by
#     someone else is a permissions problem the mode checks catch, not this one
pfv_venv_is_foreign() {
    local path="$1" is_link="$2" owner_uid="$3" operator_uid="$4"
    [ -n "$path" ] || return 0
    [ "$is_link" = "true" ] || return 0
    [ "$owner_uid" = "$operator_uid" ] && return 2
    return 1
}

# ── pfv_classify_probe ───────────────────────────────────────────────────────
# Turn a probe's raw outcome into the verdict vocabulary, enforcing the standing
# rule that UNKNOWN is never folded into PASS.
#
# Requires:
#   - $1 = "pass" | "fail" | "unknown", $2 = tier "BLOCK" | "WARN"
# Ensures:
#   - prints exactly one of: OK | FAIL | WARN | UNKNOWN-BLOCK | UNKNOWN-WARN
#   - returns 0 for a non-blocking outcome, 1 for a blocking one
#   - an UNKNOWN at BLOCK tier is BLOCKING. A probe that could not see one side has
#     verified nothing, and calling that a pass is the alarm-gated-on-the-healthy-
#     value defect that let a deleted Cloud SQL socket read as "healthy" for hours.
pfv_classify_probe() {
    local outcome="$1" tier="$2"
    case "$outcome" in
        pass)    printf 'OK';   return 0 ;;
        fail)    if [ "$tier" = "WARN" ]; then printf 'WARN'; return 0; fi
                 printf 'FAIL'; return 1 ;;
        unknown) if [ "$tier" = "WARN" ]; then printf 'UNKNOWN-WARN'; return 0; fi
                 printf 'UNKNOWN-BLOCK'; return 1 ;;
        *)       printf 'UNKNOWN-BLOCK'; return 1 ;;
    esac
}

# ── pfv_phase_includes ───────────────────────────────────────────────────────
# Decide whether a layer runs in the given phase (Rick's both-arms ruling).
#
# Requires:
#   - $1 = phase "pre" | "post" | "full", $2 = layer "A".."E"
# Ensures:
#   - returns 0 when the layer runs in that phase, 1 when it is skipped
#   - PRE runs A, C, E and the B3 payload check, but NOT B-parity or D — the deploy
#     is about to change HEAD, so asserting the OLD ref is meaningless, and the
#     D-tier app probes would be measuring a server that is about to restart
#   - POST and FULL run everything
#   - an unknown layer RUNS (returns 0) rather than being skipped: a typo must
#     surface as a noisy extra probe, never as silently-skipped coverage
pfv_phase_includes() {
    local phase="$1" layer="$2"
    case "$phase" in
        post|full) return 0 ;;
        pre)
            case "$layer" in
                B|D) return 1 ;;
                *)   return 0 ;;
            esac ;;
        *) return 0 ;;
    esac
}

# ── pfv_pyc_expected_source ──────────────────────────────────────────────────
# Map a compiled-bytecode path back to the source file it must have come from.
#
# WHY THIS EXISTS (2026-08-18, row 70364793). The LanceDB sweep deleted
# lancedb_solution_manager.py and vector_store_backend.py. The VM deploys by git
# checkout and __pycache__ is gitignored, so git removed the .py files and LEFT the
# .pyc. Python imports a stale .pyc perfectly happily when the .py is gone, so the
# VM executed three-week-old bytecode for weeks. That dead code read a config key
# that had since been RENAMED, got None, and every voice transcription returned 500.
#
# The pairing rule is the whole detector, so it is the part worth testing:
#   pkg/__pycache__/mod.cpython-313.pyc                -> pkg/mod.py
#   pkg/__pycache__/mod.cpython-313.opt-2.pyc          -> pkg/mod.py
#   pkg/__pycache__/mod.cpython-313-pytest-8.4.2.pyc   -> pkg/mod.py
#   pkg/mod.pyc  (pre-PEP-3147 sibling layout)         -> pkg/mod.py
#
# That third form is why the tag is stripped at the FIRST dot and not the last.
# pytest's assertion rewriter writes a DOTTED tag (`cpython-313-pytest-8.4.2`), so
# stripping one trailing component leaves `mod.cpython-313-pytest-8.4`, whose .py
# never existed — and the detector reports every rewritten test file in the repo as
# an orphan. Measured on this tree the first time: 1375 findings, ~all of them that.
# A detector that cries wolf 1375 times is a detector nobody reads. PEP 3147 puts the
# module name before the first dot and a module name cannot contain one, so the first
# dot is the correct and only safe cut.
#
# Requires:
#   - $1 is a path ending in .pyc
# Ensures:
#   - prints the .py path that .pyc must correspond to, with NO trailing newline,
#     matching the output contract of every other printf-style helper here
#   - the cache tag (everything from the first dot: .cpython-313, .opt-N, pytest tags) is stripped
#     ONLY inside a __pycache__ directory, because only there does PEP 3147 put them.
#     A sibling foo.pyc keeps its whole stem — guessing a tag off a legacy name would
#     invent a source path and then report a file that never existed as missing
#   - returns 2 and prints nothing for a path that is not a .pyc — a caller that
#     hands this a .py is asking the wrong question, and answering it would fabricate
#   - never touches the filesystem; existence is the CALLER's question
pfv_pyc_expected_source() {
    local pyc="$1"
    case "$pyc" in *.pyc) ;; *) return 2 ;; esac
    local dir base stem
    case "$pyc" in */*) dir="${pyc%/*}" ;; *) dir="." ;; esac
    base="${pyc##*/}"
    stem="${base%.pyc}"
    if [ "${dir##*/}" = "__pycache__" ]; then
        # Step up out of __pycache__. A leading-slash root ("/__pycache__") collapses
        # to the empty string, which the format string below turns back into "/foo.py"
        # — correct, and one branch fewer than special-casing it.
        case "$dir" in */*) dir="${dir%/*}" ;; *) dir="." ;; esac
        stem="${stem%%.*}"
    fi
    printf '%s/%s.py' "$dir" "$stem"
}

# ── pfv_pyc_orphan_class ─────────────────────────────────────────────────────
# Say whether an orphaned .pyc can actually EXECUTE, or is merely dead weight.
#
# MEASURED on CPython 3.13, not assumed (2026-08-18). Compile a module, delete the
# .py, and `import` it:
#   pkg/__pycache__/mod.cpython-313.pyc    ->  ModuleNotFoundError.  INERT.
#   pkg/mod.pyc  (sibling, no __pycache__) ->  imports and runs.     LIVE.
# PEP 3147 is explicit that a __pycache__ entry is only ever consulted ALONGSIDE its
# source; sourceless import requires the legacy sibling layout. So the two orphan
# shapes are not the same finding and must not carry the same tier — blocking a
# deploy on bytecode that provably cannot run is a guard that fires where nothing
# can hurt you, and a reader who triages one of those learns to skip the tier.
#
# The __pycache__ form is still worth reporting, for a different reason: it is code
# that no grep, no diff and no review can see, so the tree lies about what it holds.
# That is a WARN-shaped defect, not a BLOCK-shaped one.
#
# Requires:
#   - $1 is a path ending in .pyc
# Ensures:
#   - prints SOURCELESS for a sibling .pyc — Python WILL import it
#   - prints DEAD for a .pyc inside a __pycache__ directory — Python will not
#   - returns 2 and prints nothing for a path that is not a .pyc
pfv_pyc_orphan_class() {
    local pyc="$1"
    case "$pyc" in *.pyc) ;; *) return 2 ;; esac
    local dir
    case "$pyc" in */*) dir="${pyc%/*}" ;; *) dir="." ;; esac
    if [ "${dir##*/}" = "__pycache__" ]; then printf 'DEAD'; else printf 'SOURCELESS'; fi
    return 0
}

# ── pfv_scan_orphan_pyc ──────────────────────────────────────────────────────
# Find every .pyc under a tree whose source .py is absent, classified by whether
# it can execute.
#
# ORPHANED BYTECODE HIDES FROM EVERY REVIEW. Whether or not it runs, it is a file
# the source tree does not account for: it appears in no grep, no diff, no code
# review. The SOURCELESS shape additionally still imports, which makes it the only
# class of running code that git can neither see nor remove.
#
# Requires:
#   - $1 is a path
# Ensures:
#   - prints one orphan per line as: <SOURCELESS|DEAD><TAB><path>, unsorted
#   - returns 0 and prints NOTHING when the tree is clean
#   - returns 1 when one or more orphans exist — an exit code, not a count, so the
#     caller cannot mistake "clean" for "did not look". The CALLER decides tiers by
#     class; this function does not editorialise
#   - returns 2 and prints nothing when $1 is not a directory. NOT 0: a scan that
#     could not look must never report the same thing as a scan that found nothing,
#     which is the alarm-gated-on-the-healthy-value defect this file keeps naming
#   - prunes .git, .venv, venv, node_modules, site-packages and .claude worktree
#     copies. Third-party wheels may legitimately ship .pyc without .py, and a
#     worktree is a second checkout whose bytecode no deploy serves; reporting
#     either would bury the real finding in noise
#   - reads the filesystem but nothing else — no ssh, no docker, no network
pfv_scan_orphan_pyc() {
    local root="$1"
    [ -d "$root" ] || return 2
    local found=0 pyc src cls
    while IFS= read -r pyc; do
        src="$( pfv_pyc_expected_source "$pyc" )"
        [ -e "$src" ] && continue
        cls="$( pfv_pyc_orphan_class "$pyc" )"
        printf '%s\t%s\n' "$cls" "$pyc"
        found=1
    done < <( find "$root" \
                  \( -name .git -o -name .venv -o -name venv -o -name node_modules \
                     -o -name site-packages -o -name worktrees \) -prune \
                  -o -name '*.pyc' -print 2>/dev/null )
    [ "$found" -eq 0 ] || return 1
    return 0
}

# ── pfv_deployed_ref_status ──────────────────────────────────────────────────
# Classify the VM's `.deployed-ref` provenance stamp against the tree's real HEAD.
#
# Requires:
#   - $1 = the stamp file's first line, verbatim ("" when the file is absent or empty).
#          Its shape is "<40-hex sha> <utc ts> <axis>" — written by lupin-vm.sh
#          do_push_bundle. (deploy-cloud-test.sh also wrote it until it was retired
#          2026-08-26, row 0d175dac.)
#   - $2 = the full 40-hex sha the working tree is actually at (git rev-parse HEAD).
# Ensures:
#   - echoes exactly one of: ABSENT · MALFORMED · STALE · MATCH, and returns
#     0 for MATCH, 1 for STALE, 2 for ABSENT, 3 for MALFORMED
#   - reads FIELD 1 ONLY, the way every other consumer does (dctl_sanitize_sha, the
#     e2e helper). The timestamp and axis fields are narration; the sha is the claim.
#   - MALFORMED is split out from STALE deliberately. "the file says something that
#     is not a sha" and "the file says a DIFFERENT sha" are different failures with
#     different causes — a truncated write versus a move that never re-stamped — and
#     collapsing them sends the reader to the wrong one.
#   - comparison is full-length exact, never a prefix. A prefix compare would call a
#     stamp correct on the strength of 7 shared characters.
#   - pure: no git, no filesystem, no network. Both facts are passed IN so the
#     classification can be unit-tested without a VM.
pfv_deployed_ref_status() {
    local line="$1" head_sha="$2"
    local stamped
    stamped="$( printf '%s' "$line" | awk '{print $1}' )"
    [ -n "$stamped" ] || { echo "ABSENT"; return 2; }
    # 40 lowercase hex and nothing else. `git rev-parse HEAD` never returns anything
    # shorter, so a short sha here means the file was written by something other than
    # the deploy path and its claim cannot be checked.
    case "$stamped" in
        *[!0-9a-f]* )                      echo "MALFORMED"; return 3 ;;
    esac
    [ "${#stamped}" -eq 40 ] || { echo "MALFORMED"; return 3; }
    [ "$stamped" = "$head_sha" ] && { echo "MATCH"; return 0; }
    echo "STALE"; return 1
}

# ── pfv_dist_present ─────────────────────────────────────────────────────────
# List the bundles that hold a manifest.json under a dist folder.
#
# Requires:
#   - $1 = the dist folder; $2 = space-separated bundle names to look for
# Ensures:
#   - echoes the names whose <dist>/<name>/manifest.json is a regular file, space-separated, in the order given
#   - a folder with no manifest.json is NOT present: an empty folder serves nothing
pfv_dist_present() {
    local dist="$1" name out=""
    for name in $2; do
        [ -f "$dist/$name/manifest.json" ] && out="$out $name"
    done
    echo "${out# }"
}

# ── pfv_dist_status ──────────────────────────────────────────────────────────
# Classify the built esbuild bundles on the VM checkout (bug 527fec6e).
#
# The compose file bind-mounts the VM checkout's ./src over the image's, so the bundles baked into the image
# are hidden and static/dist/ (gitignored) must be on the checkout. A page whose bundle is absent still loads;
# its script 404s and the feature it carries (the doc viewer's podcast button) silently never appears.
#
# Requires:
#   - $1 = space-separated bundle names that are required
#   - $2 = space-separated names of the bundle folders on the checkout that hold a manifest.json ("" for none)
# Ensures:
#   - echoes OK and returns 0 when every required name is present and the stamp agrees with HEAD
#   - otherwise echoes MISSING: followed by the absent names, in the order required, and returns 1
#   - when nothing is missing but the bundles are not known to match the source, echoes STALE: with the reason and returns 1
#   - pure: all facts are passed in, so the classification is tested without a VM
#
# Present is not fresh (row 8d67e474, 16 Nov 2026): the VM held a bundle built before d819f7446 while its source had
# that commit, every file was present, and a test failed 3 of 3. push-dist writes dist/.dist-stamp holding the commit
# the bundles were judged FRESH at (check_bundle_freshness.py, which needs esbuild and so cannot run on the VM host).
#   - $3 = the first line of dist/.dist-stamp ("" when the file is absent)
#   - $4 = the checkout's HEAD sha ("" when unreadable)
pfv_dist_status() {
    local required="$1" present=" $2 " stamp="$3" head="$4" name missing=""
    for name in $required; do
        case "$present" in *" $name "*) ;; *) missing="$missing $name" ;; esac
    done
    [ -n "$missing" ] && { echo "MISSING:${missing}"; return 1; }
    [ -z "$stamp" ] && { echo "STALE: no .dist-stamp, so nothing says the bundles match the source"; return 1; }
    [ -z "$head" ] && { echo "STALE: HEAD unreadable, so the stamp cannot be compared"; return 1; }
    [ "$stamp" != "$head" ] && { echo "STALE: bundles were judged fresh at ${stamp:0:8} but the checkout is at ${head:0:8}"; return 1; }
    echo "OK"; return 0
}

# ── pfv_environ_lookup ───────────────────────────────────────────────────────
# Read ONE variable out of a container's real process environment.
#
# WHY THIS EXISTS RATHER THAN `docker exec printenv`. env-contract.tsv's own
# JWT_SECRET_KEY row states the rule: "read /proc/1/environ, not `docker exec
# printenv` — printenv derives a fresh environment from container config and
# misses an entrypoint that sources an env file over the top." A value that IS
# in the running process then reads as UNSET, and C6 blocks a deploy over a
# variable that is actually present. C6 was using the very call the contract it
# reads warns against.
#
# INPUT IS NEWLINE-SEPARATED, NOT NUL-SEPARATED, ON PURPOSE. /proc/1/environ is
# NUL-separated, but bash command substitution SILENTLY DROPS NUL bytes — the
# whole environ would arrive as one run-together line with no separators and
# nothing would ever match. The caller converts inside the container
# (`sh -c "tr '\0' '\n' < /proc/1/environ"`) so this function receives lines.
#
# Requires:
#   - $1 = variable name; stdin = newline-separated NAME=value entries
# Ensures:
#   - prints the value and returns 0 when the name is present, EVEN IF the value
#     is empty — set-but-empty and unset are different failures with different
#     remedies, and collapsing them is what `sh -c 'printf %s "$VAR"'` does wrong
#   - returns 1, printing nothing, when the name is absent
#   - FIRST match wins, which is what getenv() in the container would return
#   - never prints the value of anything it was not asked for: a preflight is run
#     when someone is confused, i.e. when they are most likely to paste its output
#   - CAVEAT: a value containing a literal newline splits across lines here and its
#     tail is lost. printenv had the same shape of limitation; no Lupin contract var
#     is multi-line.
pfv_environ_lookup() {
    local name="$1" line
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            "$name="*) printf '%s' "${line#*=}"; return 0 ;;
        esac
    done
    return 1
}

# ── pfv_env_file_supplies ────────────────────────────────────────────────────
# Does the HOST env file supply a usable value for this variable?
#
# WHY (row e7048496 — the unpassable bootstrap trap). An environment variable can
# only enter a container at CREATE. So on a VM whose container predates a newly-
# REQUIRED var, C6's PRE arm blocks because the running container lacks it, and the
# only thing that can put it there is the `up -d --force-recreate` that PRE just
# blocked. Measured live 2026-08-24 on lupin-host-test: appending JWT_SECRET_KEY to
# cloud-gpu.env did NOT clear it — the running container still predated the value —
# and only LUPIN_SKIP_PREFLIGHT=1 got through, disabling all 50 other assertions to
# clear one false blocker. A gate that must always be skipped is not a gate.
#
# The distinction that fixes it is already knowable at the point of the check: is
# the value sitting in the env file the imminent recreate will read? This answers
# exactly that and nothing more. It does NOT decide the tier — preflight-vm.sh does,
# because the same answer means different things in PRE and POST.
#
# Requires:
#   - $1 = path to the env file compose is invoked with, $2 = variable name
# Ensures:
#   - returns 0 when the file assigns the name a NON-EMPTY value
#   - returns 1 when it assigns it an EMPTY value. Not a pass: `${VAR:?}` aborts on
#     empty exactly as it does on unset, so an empty entry will NOT satisfy the
#     recreate and must not read as one
#   - returns 2 when the file does not assign it at all
#   - returns 3 when the file is missing or unreadable — cannot tell, never a pass
#   - a COMMENTED-OUT assignment does not count. cloud-gpu.env:31 carries exactly
#     that shape for CLAUDE_CODE_OAUTH_TOKEN, so treating `#NAME=...` as supply
#     would manufacture a false exemption on a real file in this repo
#   - LAST assignment wins, which is how both compose's env-file reader and a shell
#     resolve a repeated name
#   - accepts an optional `export ` prefix so a shell-style host env file parses too
#   - strips ONE layer of matching quotes around the value
#   - NEVER prints the value — several of these rows are SECRET-shaped. The return
#     code carries the whole answer
pfv_env_file_supplies() {
    local file="$1" name="$2" line value="" found=false
    [ -n "$file" ] && [ -r "$file" ] || return 3
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line#"${line%%[![:space:]]*}"}"          # strip leading whitespace
        case "$line" in ""|\#*) continue ;; esac
        line="${line#export }"
        line="${line#"${line%%[![:space:]]*}"}"
        case "$line" in "$name="*) ;; *) continue ;; esac
        value="${line#*=}"
        found=true
    done < "$file"
    [ "$found" = true ] || return 2
    # `?*` here would require a character BETWEEN the quotes and let `KEY=""` through
    # as a two-character non-empty value — a quoted-empty entry reading as supply, which
    # is precisely the false exemption this function exists to prevent. `*` matches the
    # empty middle; a lone unbalanced quote still cannot match (it has no closing half).
    case "$value" in
        \"*\") value="${value#\"}"; value="${value%\"}" ;;
        \'*\') value="${value#\'}"; value="${value%\'}" ;;
    esac
    [ -n "$value" ] || return 1
    return 0
}

# ── pfv_heartbeat_settings_status ────────────────────────────────────────────
# Row 31344c5f (2026-09-30). The Stop-hook poke is OFF unless settings.json carries a
# `heartbeat` block: the loader's default is enabled=False (heartbeat_settings.py),
# so a VM with no block drops every poke silently — measured on lupin-host-test.
#
# Requires:
#   - $1 = path to the CC user's settings.json
#   - python3 on PATH
# Ensures:
#   - prints OK and returns 0 when heartbeat.enabled, heartbeat.owed_source_from_store
#     and task_store.enabled are all literally true
#   - otherwise prints the missing/false keys, comma-separated, and returns 1
#   - prints UNREADABLE (return 2) for a missing file, UNPARSEABLE (return 3) for bad JSON
pfv_heartbeat_settings_status() {
    local file="$1"
    [ -r "$file" ] || { printf 'UNREADABLE'; return 2; }
    python3 - "$file" <<'PY'
import sys, json
try:
    d = json.load( open( sys.argv[1] ) )
except Exception:
    print( "UNPARSEABLE", end="" ); raise SystemExit( 3 )
hb = d.get( "heartbeat" ) if isinstance( d, dict ) else None
ts = d.get( "task_store" ) if isinstance( d, dict ) else None
hb = hb if isinstance( hb, dict ) else {}
ts = ts if isinstance( ts, dict ) else {}
want = [
    ( "heartbeat.enabled",                hb.get( "enabled" ) ),
    ( "heartbeat.owed_source_from_store", hb.get( "owed_source_from_store" ) ),
    ( "task_store.enabled",               ts.get( "enabled" ) ),
]
bad = [ k for k, v in want if v is not True ]
if bad:
    print( ",".join( bad ), end="" ); raise SystemExit( 1 )
print( "OK", end="" )
PY
}

# ── pfv_cc_hooks_status ──────────────────────────────────────────────────────
# Does a Claude Code settings file hold every hook the repo's template carries?
#
# Row 264a6318: the VM held all 8 hook event types and still lacked the template's SessionStart hook
# that installs the context tick, so nobody was told when a session passed its budget. Counting event
# types was not enough. Shared by preflight D8 and install-voice's post-install readback, so the two
# cannot disagree about what "installed" means.
#
# Requires:
#   - $1 is the settings.json path, $2 the hooks template path, $3 the directory holding merge_cc_hooks.py
# Ensures:
#   - prints OK and returns 0 when all 8 event types are present and every template hook command is
#     present under its event (compared by merge_cc_hooks.normalise_command, so the interpreter
#     spelling is no difference)
#   - prints the missing event types, comma-separated, and returns 1 when any type is missing
#   - prints ABSENT:<event> <script>, ... and returns 1 when a template hook command is missing
#   - prints UNREADABLE and returns 2 when the settings file cannot be read
#   - prints ERR and returns 3 when it is not parseable JSON
#   - prints NOTEMPLATE and returns 4 when the template or the helper cannot be read: never a pass
pfv_cc_hooks_status() {
    local settings="$1" template="$2" libdir="$3"
    [ -r "$settings" ] || { printf 'UNREADABLE'; return 2; }
    python3 - "$settings" "$template" "$libdir" <<'PY'
import sys, json, os
want = {"SessionStart","SessionEnd","UserPromptSubmit","PreToolUse","PostToolUse","Stop","Notification","PermissionRequest"}
try:
    hooks = json.load( open( sys.argv[1] ) ).get( "hooks", {} ) or {}
except Exception:
    print( "ERR", end="" ); raise SystemExit( 3 )
types = ",".join( sorted( want - set( hooks ) ) )
if types:
    print( types, end="" ); raise SystemExit( 1 )
try:
    sys.path.insert( 0, sys.argv[3] )
    from merge_cc_hooks import commands_by_event, normalise_command
    template = json.load( open( sys.argv[2] ) )[ "hooks" ]
except Exception:
    print( "NOTEMPLATE", end="" ); raise SystemExit( 4 )
def script_of( command ):
    # The first word naming a .py file, by its base name; the whole command when there is none.
    words = [ w.strip( '"' ) for w in command.split() ]
    return next( ( os.path.basename( w ) for w in words if w.endswith( ".py" ) ), command )
live   = { event: { normalise_command( c ) for c in cmds } for event, cmds in commands_by_event( hooks ).items() }
absent = [ f"{event} {script_of( c )}" for event, cmds in sorted( commands_by_event( template ).items() )
           for c in cmds if normalise_command( c ) not in live.get( event, set() ) ]
if absent:
    print( "ABSENT:" + ", ".join( absent ), end="" ); raise SystemExit( 1 )
print( "OK", end="" )
PY
}

# ── pfv_flow_ratio_status ────────────────────────────────────────────────────
# The test host's closed-vs-new ratio gate values, as RULED 2026-09-30 ~19:58 EDT (row 08691779,
# Mr. Radio's call, Rick delegated it): window 24h, allow_below 2.0. A near-empty store needs the
# headroom. They live here, once, so the check and its tests read one pair.
PFV_FLOW_RATIO_WINDOW_HOURS=24
PFV_FLOW_RATIO_ALLOW_BELOW=2.0

# Requires:
#   - $1 = the text of flow-ratio-settings.json
#   - python3 on PATH
# Ensures:
#   - prints OK and returns 0 only when window_hours == 24 and allow_below == 2.0 (numbers, never
#     booleans or strings)
#   - otherwise prints what it found ("window_hours=120, allow_below=1.1"; an absent key reads
#     as "absent") and returns 1
#   - prints UNPARSEABLE (return 3) for text that is not a JSON object
pfv_flow_ratio_status() {
    python3 - "$1" "$PFV_FLOW_RATIO_WINDOW_HOURS" "$PFV_FLOW_RATIO_ALLOW_BELOW" <<'PY'
import sys, json
try:
    d = json.loads( sys.argv[1] )
except Exception:
    d = None
if not isinstance( d, dict ):
    print( "UNPARSEABLE", end="" ); raise SystemExit( 3 )
want = { "window_hours": float( sys.argv[2] ), "allow_below": float( sys.argv[3] ) }
def num( v ):
    return float( v ) if isinstance( v, ( int, float ) ) and not isinstance( v, bool ) else None
found = { k: d.get( k, "absent" ) for k in want }
if all( num( found[ k ] ) == want[ k ] for k in want ):
    print( "OK", end="" ); raise SystemExit( 0 )
print( ", ".join( f"{k}={found[ k ]}" for k in want ), end="" ); raise SystemExit( 1 )
PY
}

# ── pfv_roster_project_key ───────────────────────────────────────────────────
# Requires: $1 = a repo directory name (e.g. weil-nda-drafting-suite)
# Ensures:  prints the roster key suffix: upper-case, every non-alphanumeric run -> _
#           (WEIL_NDA_DRAFTING_SUITE), matching fleet-roster.env.template's spelling
pfv_roster_project_key() {
    printf '%s' "$1" | tr '[:lower:]' '[:upper:]' | sed -E 's/[^A-Z0-9]+/_/g'
}

# ── pfv_roster_declares ──────────────────────────────────────────────────────
# Requires: $1 = fleet-roster.env path, $2 = key suffix, or "" to ask "any manager line?"
# Ensures:
#   - returns 0 when an uncommented COSA_VOICE_MANAGERS__<suffix>= line has a non-empty value
#     (with $2 empty: when ANY COSA_VOICE_MANAGERS__* line does)
#   - returns 1 when none does; 3 when the file is missing/unreadable
pfv_roster_declares() {
    local file="$1" key="$2" pat
    [ -r "$file" ] || return 3
    if [ -n "$key" ]; then pat="^[[:space:]]*(export[[:space:]]+)?COSA_VOICE_MANAGERS__${key}=[\"']?[^\"'[:space:]]"
    else                   pat="^[[:space:]]*(export[[:space:]]+)?COSA_VOICE_MANAGERS__[A-Z0-9_]+=[\"']?[^\"'[:space:]]"
    fi
    grep -Eq "$pat" "$file"
}

# ── pfv_cc_project_dirname ───────────────────────────────────────────────────
# Requires: $1 = an absolute host path
# Ensures:  prints the directory name Claude Code uses under ~/.claude/projects for a
#           session run in that path (every non-alphanumeric char -> '-'). Lets the
#           preflight DERIVE "projects actually worked on this VM" from live state.
pfv_cc_project_dirname() {
    printf '%s' "$1" | sed -E 's/[^A-Za-z0-9]/-/g'
}

# ── pfv_mcp_registration_env ──────────────────────────────────
# Read one environment variable out of every registration of an MCP server in one file.
#
# The cosa-voice server reads the worker-model setting through LUPIN_CONFIG_MGR_CLI_ARGS.
# A registration without it spawns every worker on the user's default model, and nothing
# reports it (row c9252819). The container's own copy of that variable is a different
# surface and is checked elsewhere.
#
# One file can register a server more than once: ~/.claude.json holds the user-scope
# entry at the top level and a local-scope entry under projects.<path>, and a project's
# .mcp.json has the same top-level shape. Every entry found is reported, because a session
# started in a project directory may run the local one.
#
# Requires:
#   - $1 = path to a Claude Code config (~/.claude.json or a project .mcp.json)
#   - $2 = MCP server name, $3 = environment variable name
#   - $4 = optional name for the file's top-level entry, default "user". A project
#     .mcp.json has the same shape and its top-level entry is project scope
# Ensures:
#   - returns 0 when every registration of the server carries the variable as a usable
#     string, and prints one line per registration: scope, a tab, the value, unchanged.
#     Scope is the top-level name or "local:<path>". The caller judges each value
#   - returns 1 and prints one scope per line for each registration where the variable
#     is absent, empty, not a string, or holds whitespace other than single spaces
#     between words. The settings reader splits the value on single spaces only, so a
#     tab or a doubled space gives it a word it cannot use; such a line ends with
#     " (value has whitespace other than single spaces)"
#   - returns 2 when the file does not exist or registers the server nowhere
#   - returns 3 when the file is not a JSON object, or a registration is not an object
#   - returns 4 when the file exists and cannot be read, or the reader itself fails
#     (the cause goes to stderr). Only 2 means "nothing to check"
pfv_mcp_registration_env() {
    local file="$1" server="$2" name="$3" top="${4:-user}"
    [ -e "$file" ] || return 2
    [ -r "$file" ] || return 4
    python3 - "$file" "$server" "$name" "$top" <<'PFV_PY'
import json, sys
path, server, name, top = sys.argv[ 1 ], sys.argv[ 2 ], sys.argv[ 3 ], sys.argv[ 4 ]
try:
    try:
        with open( path, encoding="utf-8" ) as f: doc = json.load( f )
    except OSError:
        sys.exit( 4 )
    except ValueError:
        sys.exit( 3 )
    if not isinstance( doc, dict ): sys.exit( 3 )
    found   = []
    servers = doc.get( "mcpServers" )
    if isinstance( servers, dict ) and server in servers:
        found.append( ( top, servers[ server ] ) )
    projects = doc.get( "projects" )
    if isinstance( projects, dict ):
        for project in sorted( projects ):
            settings = projects[ project ]
            local    = settings.get( "mcpServers" ) if isinstance( settings, dict ) else None
            if isinstance( local, dict ) and server in local:
                found.append( ( "local:" + project, local[ server ] ) )
    if not found: sys.exit( 2 )
    lacking, carried = [], []
    for scope, entry in found:
        if not isinstance( entry, dict ): sys.exit( 3 )
        env   = entry.get( "env" )
        value = env.get( name ) if isinstance( env, dict ) else None
        if not isinstance( value, str ) or not value.strip(): lacking.append( scope )
        elif value != " ".join( value.split() ): lacking.append( scope + " (value has whitespace other than single spaces)" )
        else: carried.append( scope + "\t" + value )
    if lacking:
        sys.stdout.write( "\n".join( lacking ) )
        sys.exit( 1 )
    sys.stdout.write( "\n".join( carried ) )
except Exception as e:
    sys.stderr.write( "pfv_mcp_registration_env: reader failed: %r\n" % ( e, ) )
    sys.exit( 4 )
PFV_PY
}

# ── pfv_config_mgr_args_resolve ───────────────────────────────
# Does a LUPIN_CONFIG_MGR_CLI_ARGS value name two settings files and a block that exist?
#
# A value that is present but names nothing fails the same way as an absent one: the
# server cannot build its settings reader, and a spawned worker gets no model. The reader
# needs all three words: it reads config_path and splainer_path, and looks the block up.
#
# Requires:
#   - $1 = the value (space-separated key=value words)
#   - $2 = the repo root that a path starting /src/ is joined to
# Ensures:
#   - returns 0 when config_path and splainer_path each name a readable file under the
#     root and the config file has a section header for config_block_id ("+" in the id
#     stands for a space). A header is matched as a whole line that starts in the first
#     column, ignoring trailing spaces, tabs and a carriage return. The settings reader
#     reads an indented line as the continuation of the option above it, not as a
#     header, so an indented header does not count. It would also accept text after
#     the closing bracket; this check does not, and so refuses a file that reader
#     takes. The character list is spelled out because the VM's awk may not know
#     [[:space:]]
#   - returns 1 and prints the reason otherwise
pfv_config_mgr_args_resolve() {
    local value="$1" root="$2" word config_path="" splainer_path="" block=""
    local -a words
    read -r -a words <<< "$value"
    for word in "${words[@]}"; do
        case "$word" in
            config_path=*)     config_path="${word#config_path=}" ;;
            splainer_path=*)   splainer_path="${word#splainer_path=}" ;;
            config_block_id=*) block="${word#config_block_id=}" ;;
        esac
    done
    [ -n "$config_path" ]   || { printf 'no config_path= in the value'; return 1; }
    [ -n "$splainer_path" ] || { printf 'no splainer_path= in the value'; return 1; }
    [ -n "$block" ]         || { printf 'no config_block_id= in the value'; return 1; }
    [ -f "$root$config_path" ] && [ -r "$root$config_path" ] \
        || { printf 'config_path %s is not a readable file under %s' "$config_path" "$root"; return 1; }
    [ -f "$root$splainer_path" ] && [ -r "$root$splainer_path" ] \
        || { printf 'splainer_path %s is not a readable file under %s' "$splainer_path" "$root"; return 1; }
    PFV_HEADER="[${block//+/ }]" awk '
        { sub( /[ \t\r]+$/, "" ); if ( $0 == ENVIRON[ "PFV_HEADER" ] ) found = 1 }
        END { exit !found }' "$root$config_path" \
        || { printf 'no [%s] block in %s' "${block//+/ }" "$config_path"; return 1; }
}

# ── pfv_git_hook_status ─────────────────────────────────────────────────────
# Say whether one git hook is a link to the script the repo ships for it.
#   pfv_git_hook_status <hooks_dir> <hook_name> <script_path> [<checkout_root>]
# Prints one word and returns: MATCH 0 · NO_SCRIPT 2 (the checkout has no such script, so it
# predates the hook) · ABSENT 3 · NOT_LINK 4 (a file someone copied; it goes stale on the next
# update) · WRONG_TARGET 5 (prints the word, a tab, and where the link lands) · DANGLING 6 (a link
# whose target does not exist, or loops; prints the word, a tab, and where it points) · OUTSIDE 7
# (a link to a different file that lies outside the checkout; prints the word, a tab, where it lands;
# only when checkout_root is given) · NOT_EXECUTABLE 8 (the right link, but the script has no
# executable bit, so git skips the hook with a warning).
# The hook is compared by where it lands, so a relative and an absolute link both pass.
pfv_git_hook_status() {
    local hooks_dir="$1" hook="$2" script="$3" root="${4:-}"
    local path="$hooks_dir/$hook" lands wants
    [ -f "$script" ] || { echo "NO_SCRIPT"; return 2; }
    if [ ! -e "$path" ] && [ ! -L "$path" ]; then echo "ABSENT"; return 3; fi
    [ -L "$path" ] || { echo "NOT_LINK"; return 4; }
    if [ ! -e "$path" ]; then
        printf 'DANGLING\t%s\n' "$( readlink -m "$path" 2>/dev/null || readlink "$path" )"; return 6
    fi
    lands="$( readlink -f "$path" 2>/dev/null || printf '' )"
    wants="$( readlink -f "$script" )"
    if [ "$lands" = "$wants" ]; then
        [ -x "$wants" ] || { echo "NOT_EXECUTABLE"; return 8; }
        echo "MATCH"; return 0
    fi
    if [ -n "$root" ]; then
        case "$lands/" in
            "$( readlink -f "$root" )"/*) ;;
            *) printf 'OUTSIDE\t%s\n' "$lands"; return 7 ;;
        esac
    fi
    printf 'WRONG_TARGET\t%s\n' "${lands:-nowhere}"; return 5
}

# ── pfv_compose_service ─────────────────────────────────────────────────────
# Name the compose SERVICE whose container_name is the given container.
#   pfv_compose_service <compose_file> <container_name>
# Prints the service name and returns 0; prints nothing and returns 1 when no service
# sets that container_name (or the file cannot be read). `docker compose ... up` wants the
# service name, not the container name, so a remedy line must never print the container.
pfv_compose_service() {
    local file="$1" container="$2" found
    [ -r "$file" ] || return 1
    found="$( awk -v want="$container" '
        /^services:/                          { in_services = 1; next }
        in_services && /^[^ #]/               { in_services = 0 }
        in_services && /^  [A-Za-z0-9_.-]+:[ ]*(#.*)?$/ { service = $1; sub(/:$/, "", service); next }
        in_services && /^    container_name:/ {
            value = $2; gsub(/["\047]/, "", value)
            if ( value == want ) { print service; exit }
        }' "$file" )"
    [ -n "$found" ] || return 1
    printf '%s\n' "$found"
}

# ── pfv_compose_container_block ─────────────────────────────────────────────
# Name the INI block the compose file gives a container.
#   pfv_compose_container_block <compose_file> <container_name>
# Finds the service through pfv_compose_service, then reads the config_block_id token of the
# LUPIN_CONFIG_MGR_CLI_ARGS line inside that service. Plain awk, because the VM host has no
# PyYAML for preflight to lean on. Both environment forms compose accepts are read:
# `KEY: "value"` and `- KEY=value`.
#
# Ensures:
#   - prints the block id with no newline and returns 0
#   - returns 1 and prints nothing when the file cannot be read or no service has that container_name
#   - returns 2 and prints nothing when the service sets no LUPIN_CONFIG_MGR_CLI_ARGS, sets it twice,
#     or sets it with no config_block_id token
pfv_compose_container_block() {
    local file="$1" container="$2" service lines
    service="$( pfv_compose_service "$file" "$container" )" || return 1
    lines="$( awk -v want="$service" '
        /^services:/                                   { in_services = 1; next }
        in_services && /^[^ #]/                        { in_services = 0 }
        in_services && /^  [A-Za-z0-9_.-]+:[ ]*(#.*)?$/ { s = $1; sub( /:$/, "", s ); here = ( s == want ); next }
        in_services && here && /^[ \t]*-?[ \t]*LUPIN_CONFIG_MGR_CLI_ARGS[ \t]*[:=]/ { print }' "$file" )"
    [ "$( printf '%s' "$lines" | grep -c . )" -eq 1 ] || return 2
    lines="${lines#*LUPIN_CONFIG_MGR_CLI_ARGS}"
    lines="${lines#*[:=]}"
    lines="$( printf '%s' "$lines" | tr -d "\"'" )"
    pfv_config_block_id "$lines" || return 2
}

# ── pfv_test_login_env_status ────────────────────────────────────────────────
# Does the VM's env file supply the test role's password?
#
# The VM has no secrets directory. The test role's password reaches the container as
# LUPIN_TEST_DB_PASSWORD, from the Secret Manager secret lupin-db-test-password, through the
# env file. An empty or absent value is plain mode: tests that create databases then run as
# DB_USER. This cannot say whether the secret exists in Secret Manager: the VM has no gcloud
# call here, so the env file is the only witness.
#
# Requires:  $1 = path to the env file
# Ensures:
#   - prints SUPPLIED and returns 0 when the file holds a non-empty LUPIN_TEST_DB_PASSWORD
#   - prints PLAIN and returns 1 when the key is absent or empty
#   - prints UNREADABLE and returns 3 when the file cannot be read
#   - never prints the value
pfv_test_login_env_status() {
    local rc=0
    pfv_env_file_supplies "$1" LUPIN_TEST_DB_PASSWORD || rc=$?
    case "$rc" in
        0) printf 'SUPPLIED'; return 0 ;;
        1|2) printf 'PLAIN'; return 1 ;;
        *) printf 'UNREADABLE'; return 3 ;;
    esac
}

# ── pfv_jev_key_status ───────────────────────────────────────────────────────
# Does a new interactive shell on this host get the Jev key? (row a65a6de3)
# cctmx hands a seat the key only when its launching shell holds JEV_API_TOASTER. `lupin-vm.sh
# push-jev-key` writes `export JEV_API_TOASTER='<key>'` to an owner-only file and adds the line
# PFV_JEV_SOURCE_LINE to ~/.bashrc. This checks both halves without sourcing anything.
#
# Requires:  $1 = path to the key file, $2 = path to the ~/.bashrc to check
# Ensures:
#   - prints OK and returns 0 when the file is mode 600, holds a non-empty export line, and $2 sources it
#   - prints MISSING (1), MODE:<octal> (2), EMPTY (3) or UNSOURCED (4) for the first half that fails
#   - never prints the value
PFV_JEV_SOURCE_LINE='[ -r ~/.lupin/jev.env ] && . ~/.lupin/jev.env'
pfv_jev_key_status() {
    local file="$1" rc_file="$2" mode
    [ -f "$file" ] || { printf 'MISSING'; return 1; }
    mode="$( stat -c '%a' "$file" )"
    [ "$mode" = "600" ] || { printf 'MODE:%s' "$mode"; return 2; }
    grep -qE "^export JEV_API_TOASTER='[^']+'$" "$file" || { printf 'EMPTY'; return 3; }
    grep -qxF "$PFV_JEV_SOURCE_LINE" "$rc_file" 2>/dev/null || { printf 'UNSOURCED'; return 4; }
    printf 'OK'
}

# ── pfv_cron_status ──────────────────────────────────────────────────────────
# Is the reuse-vector-refresh-lupin cron line in the crontab text? (row c22e5ec1)
# `lupin-vm.sh install-refresh-cron vm` is a separate by-hand step and nothing said whether it had run.
# cron_generate writes `<schedule> <entry script> vector-refresh-lupin cron >> <log> 2>&1 # reuse-vector-refresh-lupin`;
# the predicate is a line that is not a comment, runs `vector-refresh-lupin cron`, and ends in that tag.
#
# Requires:
#   - $1 is the output of `crontab -l` (empty when there is no crontab)
# Ensures:
#   - prints PRESENT and returns 0 when such a line exists
#   - prints ABSENT and returns 1 otherwise, including for empty text and for a commented-out line
pfv_cron_status() {
    if grep -Eq '^[[:space:]]*[^#[:space:]].* vector-refresh-lupin cron .*# reuse-vector-refresh-lupin[[:space:]]*$' <<< "${1:-}"; then
        printf 'PRESENT'; return 0
    fi
    printf 'ABSENT'; return 1
}

# ── pfv_cron_python_status ───────────────────────────────────────────────────
# Which interpreter does cron-job.sh run a job with, and is there one at all? (row 264a6318)
# Every cron job goes through cron-job.sh, which uses the first candidate venv that can import what job_run needs.
# On the test VM the checkout's .venv is the arbiter venv, which lacks requests, so the context tick crashed on
# every run until the script learned to skip it. This asks the script itself (`--which-python`) rather than
# restating its rule, and runs it the way cron does: without LUPIN_ROOT or PYTHONPATH.
#
# Requires:
#   - $1 is the path of a cron-job.sh
# Ensures:
#   - prints OK:<interpreter> and returns 0 when the script names an interpreter
#   - prints NONE:<the script's last stderr line> and returns 1 when no candidate qualifies
#   - prints OLD and returns 2 when the file is unreadable or predates --which-python, so nothing was asked
pfv_cron_python_status() {
    local script="${1:-}" out rc
    if [ ! -r "$script" ] || ! grep -Fq -- '--which-python' "$script"; then printf 'OLD'; return 2; fi
    out="$( env -u LUPIN_ROOT -u PYTHONPATH bash "$script" --which-python 2>&1 )"; rc=$?
    if [ "$rc" -eq 0 ]; then printf 'OK:%s' "$( tail -n 1 <<< "$out" )"; return 0; fi
    printf 'NONE:%s' "$( tail -n 1 <<< "$out" )"; return 1
}

# ── pfv_job_health ───────────────────────────────────────────────────────────
# Is one cron job running and clean on this host? (row f2ba07b9) A job that stops says nothing, so somebody has to
# ask. The verdict is lupin_mcp.job_check's, which is the jobs page's own; this only carries it to the preflight.
#
# Requires:
#   - $1 is an interpreter that can run cron jobs, $2 the checkout, $3 a job name in its registry
# Ensures:
#   - prints one "<state>: <why>" line, and reads only: the job is not run
#   - returns 0 for healthy and 1 for silent, failing or behind
#   - returns 2 and prints "unknown: ..." for anything else, a crash or a code that does not match its word included
pfv_job_health() {
    local out rc
    out="$( LUPIN_ROOT="$2" PYTHONPATH="$2/src" PYTHONDONTWRITEBYTECODE=1 "$1" -m lupin_mcp.job_check --job "$3" 2>/dev/null )"; rc=$?
    out="$( tail -n 1 <<< "$out" )"
    case "$rc:$out" in
        "0:healthy: "*) printf '%s' "$out"; return 0 ;;
        "1:silent: "*|"1:failing: "*|"1:behind: "*) printf '%s' "$out"; return 1 ;;
        "2:unknown: "*) printf '%s' "$out"; return 2 ;;
    esac
    printf 'unknown: the check did not answer (exit %s)' "$rc"; return 2
}

# ── pfv_overlay_present ──────────────────────────────────────────────────────
# Does the test-server overlay exist on this host? Its checks run only when it does.
#
# Requires:
#   - $1 is the output of `docker ps -a --format '{{.Names}}'`, one name per line
#   - $2 is the overlay's app container name
# Ensures:
#   - returns 0 when a line equals $2 exactly (a longer name that merely contains it does not count), else 1
pfv_overlay_present() {
    grep -Fxq -- "$2" <<< "${1:-}"
}

# ── pfv_kernel_check_verdict ─────────────────────────────────────────────────
# Read the Lupin kernel's settings checker by its exit code AND its own words (row a863ee87). Python exits 1 on a
# crash too, so the code alone cannot tell a named fault from a broken checker.
#
# Requires:
#   - $1 is the checker's exit code; $2 is its output
# Ensures:
#   - prints CLEAN and returns 0 for exit 0 whose last count line reads "0 faults" and that lists nothing as suspended
#   - prints SUSPENDED and returns 4 for the same with at least one line starting "suspended:". The kernel can suspend its
#     check: it then exits 0 and counts 0 faults whatever the files hold, and marks each finding so (row 8ecf09da)
#   - prints FAULT and returns 1 for exit 1 whose last count line reads "N faults" with N above 0 and whose output
#     has at least one line starting "fault"
#   - prints UNCHECKED and returns 3 for anything else: a traceback, no count line, or a count that disagrees with
#     the exit code
pfv_kernel_check_verdict() {
    local rc="$1" out="${2:-}" n
    n="$( printf '%s\n' "$out" | sed -n 's/^\([0-9][0-9]*\) faults\{0,1\} in .*/\1/p' | tail -n 1 )"
    if [ "$rc" = "0" ] && [ "$n" = "0" ]; then
        if grep -q '^suspended:' <<< "$out"; then printf 'SUSPENDED'; return 4; fi
        printf 'CLEAN'; return 0
    fi
    if [ "$rc" = "1" ] && [ -n "$n" ] && [ "$(( 10#$n ))" -gt 0 ] && grep -q '^fault' <<< "$out"; then
        printf 'FAULT'; return 1
    fi
    printf 'UNCHECKED'; return 3
}

# ── pfv_login_pair_fingerprint ───────────────────────────────────────────────
# Fingerprint the login pair a shell file exports, without printing, exporting or passing on either value.
#
# Requires:
#   - $1 is a path; $2 is a variable prefix, so the file's `export <prefix>_EMAIL=` and `export <prefix>_PASSWORD=`
#     lines are read
# Ensures:
#   - prints "<email fingerprint> <password fingerprint>", each the first 12 characters of a sha256, and returns 0
#     when both lines are there and neither value is empty
#   - the last line of each wins, as it does when the file is sourced
#   - the two lines are evaluated in a subshell with an empty environment, and the values reach sha256sum on a pipe,
#     never on a command line
#   - returns 1 printing nothing when the file is unreadable or either value is missing or empty
pfv_login_pair_fingerprint() {
    local file="$1" prefix="$2"
    [ -r "$file" ] || return 1
    {
        grep -E "^[[:space:]]*export[[:space:]]+${prefix}_EMAIL=" "$file" 2>/dev/null | tail -1
        grep -E "^[[:space:]]*export[[:space:]]+${prefix}_PASSWORD=" "$file" 2>/dev/null | tail -1
    } | env -i PATH="$PATH" PFV_PREFIX="$prefix" bash -c '
        eval "$( cat )" >/dev/null 2>&1
        em="${PFV_PREFIX}_EMAIL"; pw="${PFV_PREFIX}_PASSWORD"
        [ -n "${!em:-}" ] && [ -n "${!pw:-}" ] || exit 1
        printf "%s %s" "$( printf %s "${!em}" | sha256sum | cut -c1-12 )" "$( printf %s "${!pw}" | sha256sum | cut -c1-12 )"
    '
}

# ── pfv_login_pair_match ─────────────────────────────────────────────────────
# Compare two pairs pfv_login_pair_fingerprint printed.
#
# Requires:
#   - $1 and $2 are "<email fingerprint> <password fingerprint>"
# Ensures:
#   - prints SAME, EMAIL, PASSWORD or BOTH (what differs) and returns 0 only for SAME
pfv_login_pair_match() {
    local a_em="${1%% *}" a_pw="${1#* }" b_em="${2%% *}" b_pw="${2#* }"
    if [ "$a_em" = "$b_em" ] && [ "$a_pw" = "$b_pw" ]; then printf 'SAME'; return 0; fi
    if [ "$a_em" != "$b_em" ] && [ "$a_pw" != "$b_pw" ]; then printf 'BOTH'; return 1; fi
    [ "$a_em" != "$b_em" ] && printf 'EMAIL' || printf 'PASSWORD'
    return 1
}

# ── pfv_test_login_email ─────────────────────────────────────────────────────
# The tester login's address, read from the compose secret file push-test-server-secrets writes.
#
# Requires:
#   - $1 is a path; the file holds `export LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL='<address>'`
# Ensures:
#   - prints the address and returns 0 when it is there and has only letters, digits and . _ % + @ -
#     (it is placed in a SQL string, so any other character is refused)
#   - returns 1 printing nothing when the file is unreadable, the line is missing, or the address has another character
#   - never prints the password line
pfv_test_login_email() {
    local email
    email="$( sed -n "s/^export LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL='\(.*\)'\$/\1/p" "$1" 2>/dev/null | head -1 )"
    case "$email" in
        ""|*[!A-Za-z0-9._%+@-]*) return 1 ;;
    esac
    printf '%s' "$email"
}

# ── pfv_count_status ─────────────────────────────────────────────────────────
# Read a `select count(*)` answer.
#
# Requires:
#   - $1 is the text psql -tA printed
# Ensures:
#   - prints PRESENT and returns 0 for a whole number of 1 or more
#   - prints ABSENT and returns 1 for 0
#   - prints UNKNOWN and returns 3 for anything else (empty, an error), so a failed query is never read as absent
pfv_count_status() {
    local n
    n="$( printf '%s' "${1:-}" | tr -d '[:space:]' )"
    case "$n" in
        ""|*[!0-9]*) printf 'UNKNOWN'; return 3 ;;
    esac
    if [ "$(( 10#$n ))" -ge 1 ]; then printf 'PRESENT'; return 0; fi
    printf 'ABSENT'; return 1
}

# ── pfv_iap_rule_covering ────────────────────────────────────────────────────
# Find the firewall rule that lets the IAP range reach a TCP port.
#
# Requires:
#   - $1 is a port number
#   - $2 is the text of `gcloud compute firewall-rules list` printed with
#     --format="value(name,direction,disabled,sourceRanges.list(separator=';'),allowed[].map().firewall_rule().list(separator=';'))"
#     (one rule per line, tab-separated; the allowed list is comma-separated, as gcloud prints it)
# Ensures:
#   - prints the first matching rule name and returns 0
#   - a rule matches when it is INGRESS, not disabled, lists 35.235.240.0/20 or 0.0.0.0/0, and allows
#     the port as tcp, all, tcp:PORT or a tcp:LOW-HIGH range holding it
#   - prints nothing and returns 1 when no rule matches
pfv_iap_rule_covering() {
    local port="$1" rules="$2" name direction disabled ranges allowed entry spec low high
    while IFS='|' read -r name direction disabled ranges allowed; do
        [ "$direction" = "INGRESS" ] || continue
        [ "$disabled" = "True" ] && continue
        case ";$ranges;" in
            *";35.235.240.0/20;"*|*";0.0.0.0/0;"*) ;;
            *) continue ;;
        esac
        for entry in ${allowed//,/ }; do
            case "$entry" in
                all|tcp) printf '%s' "$name"; return 0 ;;
                tcp:*)
                    spec="${entry#tcp:}"; low="${spec%-*}"; high="${spec#*-}"
                    if [[ "$low" =~ ^[0-9]+$ && "$high" =~ ^[0-9]+$ ]] \
                        && [ "$port" -ge "$low" ] && [ "$port" -le "$high" ]; then
                        printf '%s' "$name"; return 0
                    fi ;;
            esac
        done
    done <<< "$( printf '%s' "$rules" | tr '\t' '|' )"
    return 1
}

# ── pfv_iap_port_states ──────────────────────────────────────────────────────
# Say, for every declared VM port, whether an IAP rule covers it.
#
# Requires:
#   - $1 is a readable path to src/conf/vm-iap-ports.tsv
#   - $2 is the rule listing described at pfv_iap_rule_covering (it may be empty)
# Ensures:
#   - prints one line per declared port: port|tier|PRESENT|rule-name or port|tier|ABSENT|
#   - returns 0 when every block-tier port is present, 1 when one is absent
#   - returns 2 (printing nothing) when the file is unreadable
#   - returns 3 when a row has no numeric port or a tier other than block or warn; it names the row on stderr
pfv_iap_port_states() {
    local file="$1" rules="$2" row port tier rule rc=0 rows
    rows="$( pfv_parse_manifest "$file" )" || return 2
    while IFS= read -r row; do
        [ -n "$row" ] || continue
        port="$( pfv_row_field "$row" 1 3 )" || { printf 'bad row in %s: %s\n' "$file" "$row" >&2; return 3; }
        tier="$( pfv_row_field "$row" 2 3 )"
        [[ "$port" =~ ^[0-9]+$ ]] || { printf 'bad port in %s: %s\n' "$file" "$row" >&2; return 3; }
        case "$tier" in block|warn) ;; *) printf 'bad tier in %s: %s\n' "$file" "$row" >&2; return 3 ;; esac
        if rule="$( pfv_iap_rule_covering "$port" "$rules" )"; then
            printf '%s|%s|PRESENT|%s\n' "$port" "$tier" "$rule"
        else
            printf '%s|%s|ABSENT|\n' "$port" "$tier"
            [ "$tier" = "block" ] && rc=1
        fi
    done <<< "$rows"
    return $rc
}

# ── pfv_pinned_version ───────────────────────────────────────────────────────
# Print the exact version a pyproject.toml pins for one package.
#
# Requires:
#   - $1 = path to a pyproject.toml, $2 = a package name of letters, digits and dashes
# Ensures:
#   - returns 0 and prints the version when exactly one line is `"<name>==<version>"`
#   - returns 1 and prints nothing when the file is unreadable or has no such line, or more than one
pfv_pinned_version() {
    local file="$1" name="$2" found
    [ -r "$file" ] || return 1
    found="$( sed -n "s/^[[:space:]]*\"${name}==\([0-9][0-9A-Za-z.+!-]*\)\",\{0,1\}[[:space:]]*\(#.*\)\{0,1\}\$/\1/p" "$file" )"
    [ -n "$found" ] && [ "$( printf '%s\n' "$found" | wc -l )" -eq 1 ] || return 1
    printf '%s' "$found"
}

# ── pfv_drift_is_switch_flips ────────────────────────────────────────────────
# Say whether a checkout's drift is only the server's recorded panel switch flips. A deploy writes those
# flips back, so without this every deploy that keeps one fails its own post check (row c2eb0a11).
#
# Requires:
#   - $1 = the checkout, $2 = its porcelain lines with untracked ones removed, $3 = the app container
# Ensures:
#   - returns 0 only when $2 is the one configuration file, unstaged, and the server in $3 says its
#     recorded flips account for every difference from HEAD
#   - returns 1 when HEAD cannot be read or the server cannot be asked, so the caller reports the drift
pfv_drift_is_switch_flips() {
    local repo="$1" dirty="$2" container="$3" ini="src/conf/lupin-app.ini" committed
    [ "$dirty" = " M $ini" ] || return 1
    committed="$( sudo -n git -c "safe.directory=$repo" -C "$repo" show "HEAD:$ini" 2>/dev/null && printf x )" || return 1
    printf '%s' "${committed%x}" | docker exec -i -w /var/lupin -e PYTHONPATH=/var/lupin/src "$container" \
        python -m cosa.rest.cron_job_switches explains-drift >/dev/null 2>&1 || return 1
}

# ── pfv_node_status ──────────────────────────────────────────────────────────
# Can this host run the Node tools a cron job needs from the checkout? (row 65cf5aec, item 8)
# The test VM had no Node at all, and Ubuntu 22.04's own package is Node 12, so the builder's duplicate check failed daily.
#
# Requires:
#   - $1 = the checkout whose node_modules the jobs run from
# Ensures:
#   - prints MISSING and returns 1 when node or npm is not on PATH
#   - prints OLD:<version> and returns 2 when node's major version is below 20, which the lock file's packages need
#   - prints UNFILLED:<version> and returns 3 when the checkout holds no runnable node_modules/.bin/jscpd
#   - prints OK:<version> and returns 0 otherwise
pfv_node_status() {
    local version major
    command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 || { printf 'MISSING'; return 1; }
    version="$( node --version 2>/dev/null )"
    major="${version#v}"; major="${major%%.*}"
    case "$major" in ''|*[!0-9]*) major=0 ;; esac
    [ "$major" -ge 20 ] || { printf 'OLD:%s' "$version"; return 2; }
    [ -x "$1/node_modules/.bin/jscpd" ] || { printf 'UNFILLED:%s' "$version"; return 3; }
    printf 'OK:%s' "$version"
}

# ── pfv_node_install_command ─────────────────────────────────────────────────
# The one line a person runs on a host with no usable Node: NodeSource's signed apt repository, then the package.
#
# Ensures:
#   - prints the command and returns 0
pfv_node_install_command() {
    printf '%s' 'curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | sudo gpg --dearmor --yes -o /usr/share/keyrings/nodesource.gpg && echo "deb [signed-by=/usr/share/keyrings/nodesource.gpg] https://deb.nodesource.com/node_22.x nodistro main" | sudo tee /etc/apt/sources.list.d/nodesource.list && sudo apt-get update && sudo apt-get install -y nodejs'
}

# ── pfv_vertex_status ────────────────────────────────────────────────────────
# Does a container hold what Claude Code needs to reach Vertex? (row 65cf5aec, item 9)
# The VM's test server has no browser login, so there is no expiry to read. This makes no model call: it proves
# configuration and a credentials source, not a working call. It prints setting names only, never a value or a path.
#
# Requires:
#   - $1 = a container name
# Ensures:
#   - prints MISSING:<names> and returns 1 when CLAUDE_CODE_USE_VERTEX is not 1, or CLOUD_ML_REGION or
#     ANTHROPIC_VERTEX_PROJECT_ID is empty
#   - with GOOGLE_APPLICATION_CREDENTIALS set: OK:... and 0 when that file is readable, else UNREADABLE and 2
#   - without it: OK:... and 0 when the metadata server names a service account, else NOCRED and 3
#   - prints UNKNOWN and returns 4 when the container cannot be asked
pfv_vertex_status() {
    local script answer
    script='missing=""
[ "${CLAUDE_CODE_USE_VERTEX:-}" = "1" ] || missing="$missing CLAUDE_CODE_USE_VERTEX"
[ -n "${CLOUD_ML_REGION:-}" ] || missing="$missing CLOUD_ML_REGION"
[ -n "${ANTHROPIC_VERTEX_PROJECT_ID:-}" ] || missing="$missing ANTHROPIC_VERTEX_PROJECT_ID"
if [ -n "$missing" ]; then printf "MISSING:%s" "${missing# }"; exit 0; fi
if [ -n "${GOOGLE_APPLICATION_CREDENTIALS:-}" ]; then
    if [ -r "$GOOGLE_APPLICATION_CREDENTIALS" ]; then printf "OK:the file GOOGLE_APPLICATION_CREDENTIALS names"; else printf UNREADABLE; fi
    exit 0
fi
if python3 -c "import urllib.request as u; u.urlopen( u.Request( \"http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/email\", headers={ \"Metadata-Flavor\": \"Google\" } ), timeout=3 )" >/dev/null 2>&1
then printf "OK:the metadata server"; else printf NOCRED; fi'
    answer="$( docker exec "$1" sh -c "$script" 2>/dev/null )" || answer=""
    case "$answer" in
        OK:*)       printf '%s' "$answer"; return 0 ;;
        MISSING:*)  printf '%s' "$answer"; return 1 ;;
        UNREADABLE) printf '%s' "$answer"; return 2 ;;
        NOCRED)     printf '%s' "$answer"; return 3 ;;
    esac
    printf 'UNKNOWN'; return 4
}

# ── pfv_missing_cron_lines ───────────────────────────────────────────────────
# Ask which switched-on jobs have no crontab line (row 65cf5aec, item 4). Reads only.
#
# Requires:
#   - $1 = a python that can import the checkout; $2 = the checkout; $3 = "" or --other-repos
# Ensures:
#   - prints cron_generate --missing's own line and returns 0 none, 1 missing, 2 unknown
#   - anything else, a traceback included, is unknown with the exit code and none of its text
pfv_missing_cron_lines() {
    local out rc
    out="$( LUPIN_ROOT="$2" PYTHONPATH="$2/src" PYTHONDONTWRITEBYTECODE=1 "$1" -m lupin_mcp.cron_generate --root "$2" --missing ${3:+"$3"} 2>/dev/null )"; rc=$?
    out="$( tail -n 1 <<< "$out" )"
    case "$rc:$out" in
        "0:none")        printf '%s' "$out"; return 0 ;;
        "1:missing: "*)  printf '%s' "$out"; return 1 ;;
        "2:unknown: "*)  printf '%s' "$out"; return 2 ;;
    esac
    printf 'unknown: the check did not answer (exit %s)' "$rc"; return 2
}

# ── pfv_unlisted_cron_lines ──────────────────────────────────────────────────
# Ask which crontab lines name a job the registry does not list (row 935b652a). Reads only.
# Such a line runs on time and does nothing but log "no job <name> in the registry".
#
# Requires:
#   - $1 = a python that can import the checkout; $2 = the checkout
# Ensures:
#   - prints cron_generate --unlisted's own line and returns 0 none, 1 unlisted, 2 unknown
#   - anything else, a traceback included, is unknown with the exit code and none of its text
pfv_unlisted_cron_lines() {
    local out rc
    out="$( LUPIN_ROOT="$2" PYTHONPATH="$2/src" PYTHONDONTWRITEBYTECODE=1 "$1" -m lupin_mcp.cron_generate --root "$2" --unlisted 2>/dev/null )"; rc=$?
    out="$( tail -n 1 <<< "$out" )"
    case "$rc:$out" in
        "0:none")        printf '%s' "$out"; return 0 ;;
        "1:unlisted: "*) printf '%s' "$out"; return 1 ;;
        "2:unknown: "*)  printf '%s' "$out"; return 2 ;;
    esac
    printf 'unknown: the check did not answer (exit %s)' "$rc"; return 2
}
