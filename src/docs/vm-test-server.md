# The VM's destructive-test server (lupin-rest-test on :8000)

`lupin-host-test` runs `docker-compose.cloud-gpu.yml`, which has one app service on :7999. The overlay `docker-compose.vm-test-overlay.yml` adds a second app, `lupin-rest-test` on :8000, and its own database, `lupin-pgvector-test` (pgvector pg16, a local container). `lupin-vm.sh deploy` and `svc` name the base file only, so they never touch the overlay. Only `lupin-vm.sh test-server ...` names both.

## What differs from the dev host's test server
| | dev host | VM |
|---|---|---|
| compose file | `docker-compose.yml` | overlay on `docker-compose.cloud-gpu.yml` |
| model server | local GPU container | Cloud Run (`LUPIN_MODEL_SERVER_URL`); no GPU |
| database | `lupin-postgres` | `lupin-pgvector-test`; `LUPIN_CLOUD_BACKED` stays unset so the app uses `DB_HOST` |
| image | local candidate tag | `LUPIN_TEST_IMAGE`, else the `LUPIN_IMAGE` that `lupin-rest` runs |
| `group_add` | 1002 | `LUPIN_BRIDGE_GID`, the host user's gid |
| `node_modules` | `./node_modules` bind | named volume `node-modules-test`, filled once by `lupin-vm.sh test-server node-modules` (`npm ci --ignore-scripts`, then `esbuild --version` from the volume) |
| not mounted | | dm-corpus, reuse-review, lora, worktrees, five of seven external scopes |

## Secrets
Files under `/etc/lupin/secrets` (root, host gid, 0440), written by `lupin-vm.sh push-test-server-secrets`. The app and test role passwords and the tester login come from Secret Manager over ssh stdin. The pgvector admin and `lupin_host` passwords are generated on the VM once. No value is in git, a command line or a log.

## Reaching VM :8000
- `lupin-vm.sh test-server idle` runs `venue_idle --port 8000` on the VM; the exit code (0 idle, 1 busy, 2 unknown) comes back through ssh. No firewall rule needed.
- `lupin-vm.sh test-server refresh` (or `refresh-test-server.sh --vm`) restarts the container and polls `/health` on the VM. It waits up to 180 seconds, because the app takes about a minute to start.
- From this host (`submit-test-suite.py`, a browser): run `lupin-vm.sh firewall ensure` once for the IAP rule. Then `lupin-vm.sh tunnel 18000 8000`, then `submit-test-suite.py --base-url http://127.0.0.1:18000 ...`. Local 8000 belongs to this host's own test server, hence 18000.

## Server update (one command)
`lupin-vm.sh deploy` is the update. In order, it:

1. checks Secret Manager (a warning, never a stop);
2. runs the pre preflight and syncs the code;
3. restarts :7999, where the app migrates the database to head at startup, and the arbiter. A promotion passes `--restart-not-before`, and the restart waits for that second;
4. recreates `lupin-rest-test` (never a plain restart, which keeps the old mounts and env) and waits for `/health`, only when the overlay containers exist;
5. brings the tool venv `~/.venv-lupin-mcp` to the `claude-agent-sdk` pin (`lib/sync-host-sdk-pin.sh`);
6. runs `npm ci` in the VM checkout, as its owner (`lib/sync-host-node-modules.sh`);
7. runs the post preflight.

Both installs only warn on failure; the preflight still stops on a wrong SDK.

`push-bundle --checkout` alone moves code and restarts nothing, so it leaves schema drift behind.

## Daily promotion
The registry job `test-promotion` runs `deploy` once a day at 19:00 New York time, the last promotion window, with an after-boot catch-up. It takes the tip of the branch the main checkout has out. The host bounce watcher also promotes a new code tip at the promotion windows. They are 10:00, 13:00, 16:00 and 19:00, the INI key `test promotion windows`. A tip that lands between windows waits for the next one. It reads the sha the VM runs and defers when `:8000` there is busy. It smokes with the post preflight and rolls back to the earlier sha on a failure. A failed step's full output is kept in `io/jobs/test-promotion/failures/` on the host that ran the job. It starts a suspended VM with `vm-start` and puts it back with `vm-suspend`. Its switch `cron job test-promotion enabled` ships false. The wiki page `daily-test-promotion` has the steps. `python -m lupin_mcp.daily_test_promotion --check` prints the plan without touching the VM.

The post preflight also reports the `reuse-vector-refresh-lupin` cron line in the ssh user's crontab. When the overlay exists it adds four more checks: `/health` on :8000, schema at head, `db_roles --check`, and a tester login in `lupin_db_test`. An absent overlay prints a `[SKIP]` line and never fails.

## Checks that print a line instead of acting
A Claude seat is refused a crontab install and Secret Manager writes, so these only detect and print the line a person runs:

| check | where it runs | missing means | line a person runs |
|---|---|---|---|
| `lupin-vm.sh secrets-check` (also the first step of `deploy`) | dev box | a secret a verb reads has no enabled version | `gcloud secrets create <name> --project=<project> --data-file=-` (value on stdin) |
| refresh cron (post preflight) | VM | the vector index is never refreshed | `lupin-vm.sh install-refresh-cron vm` |
| Node (preflight) | VM host | duplicate check cannot run | the printed apt line |
| overlay checks (post preflight) | VM | see the bring-up order below | the remedy printed under each line |

`secrets-check` derives the secret names from the script's own `gcloud secrets` calls. A verb that starts reading a new secret is covered without editing a list. It prints names, never values.

## Known gap: two external repos are not on the VM

`claude-plans` and `skills-distillation` are not mounted on the VM, so four doc-viewer e2e tests fail there. It is an environment gap, not a code defect, and it needs no code change.

| Repo | Why absent | Where `docker-compose.cloud-gpu.yml` says so | Tests that fail on the VM |
|---|---|---|---|
| `claude-plans` | "absent from this VM" | lines 203-206 (anchor: `The OTHER eight scopes in the INI`) | `test_doc_viewer_multi_repo`: `test_claude_plans_root_lists_plans`, `test_external_scope_entry_href_carries_scope`; a third test in that file skips |
| `skills-distillation` | measured absent from `/mnt/lupin-data/google/` over IAP | lines 217-221 (anchor: `skills-distillation is NOT on this VM`) | `test_doc_viewer_scope_discovery`: `test_late_registered_scope_renders`, `test_routes_to_docs_endpoint_not_the_legacy_io_fallback` |

Read the anchor text, not the line numbers. If the anchor matches zero or two places in the compose file, the numbers have moved, so re-find them. The first e2e_b run on the VM after the login-wait fix showed these four reds. Its progress line read `F.Fs...` for the multi-repo file and `F.F.` for the scope-discovery file. Restore the mounts and the compose comment together if either repo is cloned to `/mnt/lupin-data/`.

## Bring-up order (a person runs these; nothing here starts by itself)
1. `lupin-vm.sh firewall ensure` (a person runs it; it creates every IAP rule in `src/conf/vm-iap-ports.tsv` that is missing)
2. `lupin-vm.sh deploy` (the overlay and init SQL must be on the VM checkout)
3. `lupin-vm.sh push-test-server-secrets`
4. `lupin-vm.sh test-server prep`
5. `lupin-vm.sh test-server up-db` (the pgvector container alone; `roles` needs it running)
6. `lupin-vm.sh test-server roles` (dry run), then `... roles --apply`
7. `lupin-vm.sh test-server up`, then `lupin-vm.sh test-server roles --grants-only` and `... roles --check` once the app has created its tables
8. Once per VM, before the first e2e or typescript run, run `lupin-vm.sh test-server node-modules`. Its last line is the `esbuild --version` run from the volume. Then run `lupin-vm.sh test-server seed-companions --check`, which counts the six companions in the :7999 database and prints no value, and then `... seed-companions`. The seed runs `export_test_companions.py` inside `lupin-rest-cloud-gpu`, which already holds the :7999 credentials. It pipes the SQL into the pgvector container, so that password never enters `lupin-rest-test`. The overlay sets `LUPIN_TEST_SEED_FROM_DEV=0` because `lupin_db_dev` is empty here. A companion the :7999 database lacks (`admin@lupin.deepily.ai`, `claude.code@deepily.ai`, `mock.job.tester@lupin.deepily.ai`) gets a disabled placeholder row, so the teardown's count of six protected companions holds. A later `create_test_mock_user.py` run over the placeholder turns it into a working login. A missing primary admin still refuses the seed. Run `seed-companions` again after a companion password changes.
9. `lupin-vm.sh test-server idle`, then `lupin-vm.sh firewall check` and the tunnel above

The startup companion copy from `lupin_db_dev` is off here (`LUPIN_TEST_SEED_FROM_DEV=0`); the `seed-companions` verb in the bring-up list is what gives :8000 its companion logins. The tester login for `submit-test-suite.py` is still created separately with `create_test_mock_user.py` inside `lupin-rest-test`. That script now marks the account protected. Without the mark, the first e2e cleanup deleted the login and every later login answered 401, then 429.

## IAP firewall ports
The ports that need an IAP rule are listed in `src/conf/vm-iap-ports.tsv`: port, tier and purpose. Tier `block` means a missing rule fails the check. Tier `warn` means it only warns. 7999 is `block`.

- `lupin-vm.sh firewall check` is read-only. It marks each port ok, warn or fail and prints the ensure line as the remedy. It exits 1 when a `block` port has no rule.
- `lupin-vm.sh firewall ensure` creates each missing rule and says `created` or `present` per port. A second run creates nothing. A person runs it, because auto mode refuses a seat's firewall change.
- `lupin-vm.sh deploy` runs the check before the VM preflight (a miss stops the deploy) and after the restart (a miss is reported). `lupin-vm.sh preflight` runs it first. `LUPIN_SKIP_PREFLIGHT=1` skips it in `deploy`.
- The check runs on the dev box, because the VM has no gcloud credentials. The VPC and the SSH rule belong to the terraforming-vms repo.
