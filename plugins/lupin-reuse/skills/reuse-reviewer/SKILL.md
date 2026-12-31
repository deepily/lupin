---
name: reuse-reviewer
description: Review a diff for code reuse. For every new definition, fetch its similar existing symbols, read the shortlisted capability pages and source, and rule DUPLICATE, EXTEND <symbol> or DISTINCT <why>, each citing a receipt id. Use in code review of any diff that adds a function, method or class, or when asked "does this already exist?".
---

# Reuse reviewer

Advisory until the key `reuse review gating` in `src/conf/lupin-app.ini` is flipped to `true`. While it is `false`
this skill reports and never rejects. Rick ruled that enforcement switches on once the checker pieces are built and
tested; Cheech flips the key and notes the date. After the flip a blocking finding rejects the diff.
Plan: `src/rnd/v0.2.2/2026.09.30-wiki-and-jev-for-code-reuse-review/2026.09.30-reuse-review-implementation-plan.md`, section 8.

## What to do

1. **List the new definitions.** Index the base and the head, then diff them. `--all` includes
   `_private` functions and nested helpers, which the public index skips and where unplanned
   helpers usually live.

   ```bash
   python -m cosa.repo.symindex build --root <tree> --out <dir>      # once per side; note the generation path it prints
   python -m cosa.repo.symindex diff <OLD_GEN> <NEW_GEN> --all > diff.json
   ```

   The new definitions are `added` in `diff.json`. If it holds `algorithm_changed`, rebuild
   both sides with one tool version and diff again. A diff that edits the indexer itself
   (`src/cosa/repo/symindex/`, including `ts_extract.js`) always lands here. Use the head
   tree's tool for both sides. Run `build --root <base tree>` from the head checkout, with
   `LUPIN_ROOT` and `PYTHONPATH` pointing at the head tree. Also treat a `changed` entry whose
   body grew a new nested helper as a new definition.

   **The index does not see every file.** A definition in a file outside the index roots is
   never in `added`. In the Lupin tree the script roots are the web tree under
   `lupin_app/static/js`. So `src/cosa/repo/symindex/ts_extract.js` and `src/scripts/*.mjs`
   are not indexed. List those from `git diff <base> <head> -- <file>` by hand. Search the
   tree for a twin with a fixed-string search. Rule with the token `unindexed`, as the
   **Rule** step below describes.

2. **Ask the index, one definition at a time.** Call `fetch_similar( entry, language )` with the symbol
   id exactly as `diff.json` lists it. Pass `language` too: `py`, `ts` or `dart`, the definition's own. The call refuses without it (`LANGUAGE_REQUIRED`). Use `all` only for a deliberate look across languages. Keep the `receipt_id` it returns. Pair it with the symbol you asked about, never with the position of the reply. Parallel calls do not come back in the order they were sent. Run 3 of the W-F crew run matched three receipts to the wrong symbols this way, and the gate answered `WRONG_RECEIPT`. `UNKNOWN_ENTRY` means
   the id is in no definition of the head index, so copy it again from `diff.json`. `_private`
   and nested ids are looked up like public ones.

   An error whose name starts with `EXCLUDED_` means the tool may not send that definition.
   `EXCLUDED_SENSITIVE_CONTENT` is a signature or first docstring line that holds an address,
   path or token. `EXCLUDED_PREFIX` is an id under an excluded prefix. There is no receipt, so
   read the definition and its neighbours yourself and write `excluded` as the receipt token
   in the ruling line.

3. **Read the capability pages** the shortlist points to (`read_capability( names )`). The
   page says the capability's canonical entry point and its "don't" rules.

4. **Read source** for shortlisted candidates, for every `same_body` row, and for any call that returned an `uncertain`
   cause. `same_body` lists Python definitions whose body matches the new one once names and docstrings are ignored. The
   model never sees bodies, so such a twin can be missing from the shortlist. `null` means nothing was compared. Rule on source, never on a shortlist line alone, and leave the rest of the tree unread.

   **Search the tree for every new definition, whatever you mean to rule.** The shortlist only covers the index. Call
   `record_search( receipt_id )` with the receipt from the `fetch_similar` call. It makes no model call. It
   searches the working tree for three to six terms and returns the five nearest definitions and a
   `search_id`. Add terms of your own with `extra_terms`. With no receipt, pass `entry` and `language`
   instead. Read the source of each candidate it names. The search matches words, so its candidates are
   usually not the shortlist. Write one line for every candidate on the receipt's shortlist **and** one
   for every candidate the search names, in the review document. The merge gate
   (`src/lupin_mcp/reuse_outcome.py`, `missing_searched_refusals`) refuses a shortlisted candidate with
   no line, and a line whose candidate is in neither list:

   ```text
   SEARCHED <symbol id> :: <search id> :: <candidate id> :: SAME_JOB | RELATED | UNRELATED :: <why>
   ```

   `SAME_JOB` means the candidate already does the work, so the ruling is `DUPLICATE` or `EXTEND`.
   When the search returns no candidate, write one line that says so, with the reason:

   ```text
   SEARCHED <symbol id> :: <search id> :: none :: <why>
   ```

   Then close each lookup with the outcome line from `planning-is-prompting` `workflow/plan-review.md` section 4.
   It ties the receipt and the search to what the diff did:

   ```text
   REUSE-OUTCOME <receipt id> :: <search id> :: REUSED <symbol> | EXTENDED <symbol> | WROTE_NEW <difference> :: <plan path>#<step>
   ```

   `REUSED` goes with a `DUPLICATE` ruling, `EXTENDED` with `EXTEND`, `WROTE_NEW` with `DISTINCT`. `WROTE_NEW` takes
   any text without ` :: `. A definition the tool refused has `excluded` in the receipt position; code outside the
   index has `unindexed` in both id positions. The reader challenges that line. A receipt with no outcome line is a
   lookup nobody acted on.

   The implementer writes the line when the code lands. You write it from the diff for any definition that has none.
   In the plan slot put the plan path and step that called for the definition. When the diff has no plan, put the
   task row id and `#diff`: `<task row id>#diff`. The section's pattern accepts any token like `<text>#<text>` with no spaces.
   It names no plan-less form, so this is the skill's own convention.

   **What the gates enforce today.** `src/lupin_mcp/reuse_exit_gate.py` requires the search only for a
   `DISTINCT` ruling. It does not yet require one for `DUPLICATE` or `EXTEND`, and it does not read
   `REUSE-OUTCOME` lines. The review gate reads findings by kind (see "Report or reject" below).
   The checker for `REUSE-OUTCOME` lines (track B) turns a missing or refused line into a `no_outcome_line`
   or `refused_outcome_line` finding. Until the checker is merged, write those findings yourself.
   The search and the outcome line are required of you for every new definition.

5. **Rule**, one line per new definition, in the review document, in this exact shape:

   ```text
   RULING <symbol id> :: DUPLICATE | EXTEND <symbol> | DISTINCT <why> :: reuse-receipt: <receipt id>
   ```

   A `DISTINCT` ruling also cites its search, as the last part of the line:

   ```text
   RULING <symbol id> :: DISTINCT <why> :: reuse-receipt: <receipt id> :: search: <search id>
   ```

   For a definition the tool refused to send, the receipt token is `excluded` and the search is keyed on `entry`.

   One ruling line per symbol, and the symbol id has no spaces or commas. The gate's pattern
   reads `\S+` for the id and `[0-9A-Za-z_-]+` for the receipt. The gate refuses a line that
   opens with `RULING` and does not match, and it names the line.
   **The pairing rule (Rick adopted P4, 24 Nov 2026, about 5:36 pm Eastern).** The ruling, as written in
   `src/docs/post-games/v0.2.4/2026.11.24-cheech-principle-learner-crew-post-game.md` section 4: "the reuse pairing rule goes into the reuse-reviewer skill and the common brief."
   The gate pairs a line to its definition by the **full symbol id**, as `diff.json` or the index lists it
   (`cosa.agents.prediction_engine.full_answer._named_probabilities`, not `_named_probabilities` and not the helper's prose name).
   The receipt rule depends on the line type, because the two gates read different calls.
   A `RULING` line needs a receipt from a successful `fetch_similar` call for that same symbol.
   `src/lupin_mcp/reuse_exit_gate.py` keeps only `fetch_similar` calls that carry a receipt id and no error.
   A `check_exists` receipt on a `RULING` line finds no receipt for its symbol and is `NO_CALL`.
   Another symbol's receipt is `WRONG_RECEIPT`.
   A `REUSE-OUTCOME` line takes a receipt from either `fetch_similar` or `check_exists`, and the receipt must be in the call log.
   `src/lupin_mcp/reuse_outcome.py` does not check that it is about this definition, so the writer does.
   Successful means the tool answered with a `receipt_id` and no error. A failed call has no receipt to cite.
   Three seats met this separately and repaired it in eight commits:
   10e15367f, 0b09b8ce6, 8b7482cce, 90b1cb4f1, 80444badd, 481f88f23, 78aa1ca9c and ea8e9e183.

   For a file outside the index write `<file>#<name>` as the id and `unindexed` as the receipt
   token. The same form serves a nested helper (`<file>#<outer>.<locals>.<name>`) that the index
   does not hold. Such a ruling needs no `SEARCHED` line, because no search can name it.
   The gate only checks ids that are `added`, so it neither accepts nor rejects the ruling itself.
   The reader has to challenge it. Never put free text in the receipt position.

   - `DUPLICATE`: an existing symbol already does this. The diff should call it.
   - `EXTEND <symbol>`: the new code belongs inside that symbol, or should wrap it.
   - `DISTINCT <why>`: you read the candidates' source and name the difference in one clause.

   An assertion without a receipt is challenged. The exit-gate script
   (`src/lupin_mcp/reuse_exit_gate.py`) accepts a ruling only when its receipt is one of the
   receipts logged for that symbol's `fetch_similar` calls. It accepts a `DISTINCT` ruling only when
   the search it cites was logged for that symbol. Every candidate of that search needs a `SEARCHED` line, and none may be `SAME_JOB`.

6. **Run plan 1's linters** on the changed `.py` files and collect their findings:

   ```bash
   python -m cosa.repo.doc_lint.docstring_lint --strict --json <changed .py files>
   ```

   The eight rules are in `src/docs/docstring-standard.md`; cite a rule by its number in a finding.
   Changed markdown pages get the same treatment:

   ```bash
   python -m cosa.repo.doc_lint.md_lint --strict --json <changed .md files>
   ```

   The commit hook already blocks a mechanical finding on a staged line.
   These runs catch what a `--no-verify` commit or a hook-less clone let through. If the diff touches swept Python, also run
   `python -m cosa.repo.doc_lint.doc_metrics dashboard check --base 456422492f308a60dafa36325102229947c44147`
   and report any row it says rose. You own the check the hook cannot make: whether a rewrite lost a claim.

   `cosa.repo.doc_lint.prose_judge` makes a model call, so it runs here and not in a commit hook.
   It has no one-call entry point: the module offers `items_from_source`, `changed_items`,
   `parse_findings` and `locate_line`, and the model call itself goes through `harness_runner`
   and `model_transport`. If you cannot assemble that call, write "prose_judge: not run" and the
   reason in the review document; never leave it out silently.

7. **Report or reject.** Save the findings as a JSON list. **Every finding carries a `kind`.**
   Then ask the flag. When it is true, these kinds block the diff:

   - `no_receipt`: a new definition has no `fetch_similar` or `check_exists` receipt.
   - `no_search_id`: a new definition has no `record_search` id.
   - `no_outcome_line`: a new definition has no `REUSE-OUTCOME` line.
   - `refused_outcome_line`: the checker refused a `REUSE-OUTCOME` line; put its reason in `detail`.
   - `ignored_ruling`: the diff does not follow a `DUPLICATE` or `EXTEND` ruling. No program can tell this, so you name it.

   A linter finding is advisory. Paste the record as the linter printed it, or give it the kind `docstring_lint`.
   The linter's keys are `path`, `line`, `rule` and `message`.
   A finding with no kind blocks when the flag is true, and so does an unknown kind.
   A finding about a definition names it in `symbol`; put the reason in `detail`. For example:

   ```json
   [
     { "kind": "no_outcome_line", "symbol": "lupin_mcp.example.new_helper", "detail": "receipt 0123456789abcdef has no outcome line" },
     { "kind": "ignored_ruling", "symbol": "lupin_mcp.example.other_helper", "detail": "ruled EXTEND lupin_mcp.example.helper; the diff adds a copy" },
     { "path": "src/lupin_mcp/example.py", "line": 12, "rule": "summary-length", "message": "summary is 99 characters, limit 90" }
   ]
   ```

   ```bash
   python -m lupin_mcp.reuse_review_gate --findings findings.json
   ```

   It prints JSON with `mode`, `reject`, `count`, `blocking` and `findings`. **Read the `reject` field, not `mode`.**
   The `mode` only says how the flag read. It is `report-only` for false and `reject` for true. The `reject` field is true only
   when the flag is true and a blocking finding is left. With the flag true, an empty list and a list of linter findings
   only both print the mode `reject` with `reject` false. Both exit 0. With the flag false, list the findings in the review
   and reject nothing. Exit code 1 means reject. An empty list `[]` is valid input, with `count` 0.

   **Exit code 3 means the gate could not check.** The key is absent, doubled, unreadable or not `true` or `false`.
   The output says `could-not-check`. Treat exit 3 as not passed: the diff does not go through, before and after the flip alike.
   Tell the manager, who fixes the key. Exit 3 is neither a pass nor a refusal of the diff's content.

## The three vocabularies

One table maps the labels in use, so a receipt cited in a plan's prior-art table needs no translation.

| `check_exists` verdict | `plan-review.md` section 4 prior-art label | Reuse-reviewer ruling |
| --- | --- | --- |
| `REUSE` | `reuse-as-is` | `DUPLICATE` |
| `EXTEND` | `extend-existing` | `EXTEND <symbol>` |
| `UNCERTAIN_READ_SOURCE` | none yet: read the source first | the reviewer rules only after reading the candidates |

`check_exists` no longer returns `NEW` (Rick's ruling of 24 October). A sweep that found nothing is `UNCERTAIN_READ_SOURCE` with the cause `NO_MATCH`: it still names the nearest entries, which you read. `DISTINCT` is only a ruling the reviewer makes after reading those entries; the checker never says `DISTINCT` itself.

## Rules

- Jev builds shortlists and you rule. Every `DUPLICATE` or `DISTINCT` ruling comes from reading source.
- An `uncertain` cause obliges you to read the candidates. The causes are `LOW_CONFIDENCE`,
  `CALL_FAILED`, `KEY_UNREADABLE`, `DEPENDENCY_MISSING`, `NOT_LUPIN_TREE`, `INDEX_STALE` and `NO_MATCH`.
  Treat it as unknown. `NO_MATCH` does not rule `DISTINCT`; read the nearest entries first.
- A reuse miss is a symbol that should have been on the shortlist and was not.
- A receipt for a nested definition (a helper inside a function) has `need_text` in its id. So its id is not the one the plan's id definition gives. A `_private` definition has no such field, because the snapshot holds it.
- The index sha comes from `search_sha`, so it moves when a private definition's signature, pin or docstring changes, as well as a public one.
- Cite the id from the call you made on the final head. An id from an earlier edit still replays, but it describes the older text.
- Report a miss to the manager as a task-store row with the receipt id and the symbol.
- The counter-reviewer replays your receipts with `replay( receipt_id )`.
- The counter-reviewer also reads the source of any candidate you dismissed.

## Counter-reviewer brief

This brief is for the second reviewer. The first reviewer's rulings are claims. You re-run the evidence behind each one and read what the first reviewer set aside. You do not rewrite the rulings. You report where a ruling does not hold.

The plan names this role as an optional counter-reviewer, or as a second reviewer instance given this brief. Spawn it for every review that cites receipts, `EXTEND` rulings included.

### Inputs

- The review document with its `RULING` lines.
- The head tree the review was written against.
- Nothing from the first reviewer's notes. Read the rulings, not the reasoning around them.

### Procedure

1. **Replay every cited receipt.** For each ruling call `replay( receipt_id )` once. A ruling whose receipt token is `excluded` has nothing to replay. Read the definition yourself and go to the `COUNTER` line with `NOTHING_TO_REPLAY`. Read `frozen` and `head` beside `stored`.
   - `frozen` is a re-run against the inputs the receipt recorded. It tests the receipt, not the model.
   - `head` is a re-run against the current tree and index. It tests whether the code or the model still agrees.
   - A difference in `frozen` means the receipt is damaged or was altered. Flag the ruling and stop on that row.
   - A difference in `head` means the answer moved. Note which shortlist entries appeared or left.
   - A named error (`RECEIPT_MISSING`, `RECEIPT_CORRUPT`, `RECEIPT_ID_MISMATCH`, `SNAPSHOT_MISSING`, `SNAPSHOT_CORRUPT`, `CACHE_MISSING`, `CACHE_CORRUPT`) is a finding. It is not a verdict.

2. **Read the dismissed candidates.** Take each symbol on a receipt's `shortlist` or `nearest` that the ruling does not name. Read its source and its capability page. For a `DISTINCT` ruling, check the stated reason against what the candidate does. For a `DUPLICATE` ruling, check that the named symbol is the best of the shortlist.

3. **Look for what the receipt missed.** Search the tree for the operation the new definition performs. This takes one or two fixed-string searches, not a survey. A twin that is in neither the shortlist nor `nearest` is a miss.

4. **Write one line per ruling** in the counter-review document:

   ```text
   COUNTER <symbol id> :: HOLDS | CHALLENGED <why> | UNVERIFIED <cause> | NOTHING_TO_REPLAY :: reuse-receipt: <id>
   ```

   - `HOLDS`: the replay agrees and no dismissed candidate does the job.
   - `CHALLENGED <why>`: a dismissed candidate, or a head difference, changes the ruling. Name the symbol.
   - `UNVERIFIED <cause>`: a named replay error or an unreadable source stopped the check. Give the error name.
   - `NOTHING_TO_REPLAY`: the ruling cites `excluded`, so the tool sent nothing and there is no receipt. It is not a failed check.

5. **Log each miss.** A symbol the receipt should have listed is a miss. Report it to the manager as a task-store row with the receipt id and the symbol. The librarian repairs the wiki from that row.

### Limits

- Replay at `head` makes a model call. Replay the receipts of definitions in dispute first, and the rest after.
- A `HOLDS` line is a statement about the receipt and the candidates you read. It is not a statement about the tree you did not read.
- The counter-reviewer cites its own receipt only for a call it makes. A ruling it challenges keeps the first reviewer's receipt id.
