# Adding code health to a repository

How to put a repository under Lupin's code-health tools: the duplicate check, reuse review, wiki librarian, search vectors, shadow audit and doc lint. One command does it. It is the same command that onboarded lupin-mobile and the kernel repos in v0.2.5.

> **Delivery note.** This file is committed to Lupin at `src/docs/code-health-onboarding.md`. It is also copied by hand to the test VM at the same path. If you are watching for it on the VM, watch for exactly that name and path.

## The script

`src/lupin_mcp/code_health_onboard.py`. Its docstring is the authority; this page is the short version.

## Before you start

- Run it from Lupin's **main checkout**, not a worktree. It writes Lupin's settings files.
- The repository has a git checkout on the host. By default the script looks for it at `<projects>/<name>`; pass `--checkout <path>` otherwise.
- `DEEPILY_DATA_DIR` is set, and the folder that holds the data root exists. The script refuses otherwise.
- A person or a manager runs it. It never installs cron lines; it prints them for you.

## The command

```bash
python -m lupin_mcp.code_health_onboard <name> \
    --owner <persona> --manager <persona> \
    --jev-token-limit <tokens> --ceiling <calls>
```

Run it with `--dry-run` first. It checks every input and writes nothing. It prints every key, value and job switch the real run would write, the registry rows and the mounted folders. With the checkout on this host it also counts what the index would read: definitions, files, and how many of those files are named `test_*`.

A plain run switches no job on and installs no git hook. Ask for either with `--switches on` or `--hooks`.

Read the `note:` lines it prints. They say what the index will read, and what would fail later. A repository with Python only under `src/` needs `--set "index source dirs=..."` and `--set "index module base=src"`.

| Argument | Meaning |
|---|---|
| `<name>` | The repository's name, as it will appear in `external repos` and the doc viewer |
| `--owner` | The persona who owns the rows the code-health jobs file |
| `--manager` | The manager persona who chases those rows |
| `--jev-token-limit` | The repository's token budget for the reuse lookups |
| `--ceiling` | The most judge calls one duplicate-check run may make |
| `--set "<kind>=<value>"` | Any other per-repo setting; repeatable |
| `--checkout <path>` | The repository's checkout on the host |
| `--part all\|settings\|host` | `all` (the default) does everything on one host; see "Two hosts" below |
| `--hooks` | Run the git hook installer. Without it the command is only printed; `--no-hooks` is still accepted and means the same |
| `--switches on\|off` | `off`, the default, writes every new job's switch false |
| `--dry-run` | Check and report, write nothing |

## What it does, in order

1. Writes the settings: the repository in `external repos`, the doc-viewer pair, each per-repo setting, and a switch for each new job. Every job switch starts **off** unless you pass `--switches on`. The shadow-audit switch stays off even then, because the audit spends tokens; its settings copy lupin-mobile's budgets. The wiki-librarian job also stays off when the repository has no capability page.
2. Writes the job registry rows, copied from lupin-mobile's with the names changed. The vector refresh gets a start time no other row uses, between 10:00 and 23:00. The command refuses when none is free. It also adds the repository's `reuse vector set is stale` title to the self-closing titles, so that ticket needs no approval.
3. Adds the compose mounts and the extra search root to both servers. It refuses when those mounts are not under the data folder this host's jobs write.
4. Makes the host data folders, before any container recreate, so Docker does not create them owned by root.
5. Seeds the token ledger and checks it for drift.
6. With `--hooks` only, links the git hooks (`src/code_health/hooks/pre-commit-chain.sh` and `pre-push-chain.sh`). The pre-commit hook blocks commits, so clear the documentation backlog first. If the repository tracks its own hooks folder, the script leaves it alone and prints the chain script that repository's hook should call.
7. Reads everything back through the real readers, then prints what a person runs next.

## After it finishes

The script prints what is left for you to do:

1. Install the cron lines for the new jobs.
2. Recreate both servers so the new mounts take effect: `docker compose up -d --force-recreate <service>`. A plain restart does not pick up mounts.
3. When you are ready to spend tokens on them, switch the jobs on, the shadow audit last.

Then commit Lupin's changed settings files.

## Measure the documentation backlog

```bash
python -m cosa.repo.doc_lint.backlog <checkout>
```

It prints the commit it measured, the docstring and Markdown findings by rule, and the number of functions and classes with no docstring. It writes nothing and calls no model. Test files and `rnd` folders are not counted, and the Markdown count ignores the repository's scope file.

## What the commit hook checks

The pre-commit hook lints the staged Dart, Markdown and Python docstring lines. It also refuses a commit that adds a Python function or class with no docstring. The Python checks follow `index source dirs`, `index test dirs`, `index exclude` and `index exclude files`.

The merge gate's `doclint` reads Dart and Markdown only. For Python at merge time, list the `docstring-presence` gate.

## Taking a repository off

```bash
python -m lupin_mcp.code_health_offboard <name> --dry-run
python -m lupin_mcp.code_health_offboard <name>
```

It removes the keys and job switches from both settings files, the registry rows, the mounts in `docker-compose.yml` and the two git hook links. It removes the stale-set title too, unless another registered repository uses the same title. The doc-viewer entry goes only when the onboarding wrote it. On two hosts, run `--part settings` where Lupin is committed and `--part host --checkout <path>` where the repository is.

It leaves three things to you, and prints each:

- The data folder stays, because it holds the spend ledger and the call log.
- Cron lines stay. The generator forgets a removed job, so delete the tagged lines with `crontab -e`.
- The test VM's compose files are edited by hand.

## Two hosts

When the repository's checkout lives on a different host from the committed Lupin tree, split the run:

1. Where Lupin is committed: add `--part settings --checkout <absolute path on the other host>`. This writes the settings and registry rows only; the checkout need not exist here. Commit and deploy.
2. On the other host, after the deploy: `python -m lupin_mcp.code_health_onboard <name> --part host --checkout <path>`. This makes the data folders, seeds the ledger, runs the final check and, with `--hooks`, links the hooks. It refuses until every setting and row reads back.

### The other host's server mounts

Neither part adds them. `--part settings` edits no compose file, so add them by hand before the deploy. On the test VM the data folder is `/mnt/lupin-data/projects-data` and the builder repository's lines are the pattern to copy.

| File | Server | Add |
|---|---|---|
| `docker-compose.cloud-gpu.yml` | VM `:7999` | the clone at `/var/external-projects/<name>` |
| `docker-compose.cloud-gpu.yml` | VM `:7999` | `<data folder>/<name>/reuse-review`, read-only, at the same path as on the host |
| `docker-compose.cloud-gpu.yml` | VM `:7999` | that path in `LUPIN_REUSE_REVIEW_EXTRA_ROOTS`, separated by a colon |
| `docker-compose.vm-test-overlay.yml` | VM `:8000` | the clone at `/var/external-projects/<name>`, read-write, because a gate adds a worktree in it |
| `docker-compose.vm-test-overlay.yml` | VM `:8000` | `<data folder>/<name>/reuse-review`, read-only, at `/var/projects-data/<name>/reuse-review` |
| both | both | a git `safe.directory` entry for the clone, in the `GIT_CONFIG_*` variables |

Every mount there sets `create_host_path: false`. `--part host` makes the repository's data folder but not `reuse-review` in it, so run `mkdir -p <data folder>/<name>/reuse-review` as the login user first. Then recreate the services; a restart does not read new mounts.

## Moved or deleted Lupin checkouts

The hooks are links into the Lupin checkout that ran the tool. If that checkout moves, git runs no check and prints no error. `src/scripts/hook-link-tick.sh` reports such a dangling link for every repository in the job registry, on a host where the tick is installed.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | Done |
| 1 | Refused before any write; nothing changed |
| 2 | Stopped partway; the output names the steps done and the step that failed |
