---
capability: vm-access-and-dm-daily-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.vm_access.VmAccessError@1c0735947f
  - lupin_mcp.vm_access.vm_env@57e54d0b63
  - lupin_mcp.vm_access.vm_key@a5170ec039
  - lupin_mcp.vm_access.parse_vm_state@1c531ba1c4
  - lupin_mcp.vm_access.vm_state@e3b25df34a
  - lupin_mcp.vm_access.port_open@43c9b95932
  - lupin_mcp.vm_access.open_tunnel@561cd261c4
  - lupin_mcp.vm_dm_daily_check.read_vm_stopped@5fc8c988de
  - lupin_mcp.vm_dm_daily_check.send_probe@e6f06c098d
  - lupin_mcp.vm_dm_daily_check.has_final_answer@15006d3df0
  - lupin_mcp.vm_dm_daily_check.judge_entry@2dd6d0ed34
  - lupin_mcp.vm_dm_daily_check.send_alert@68dce84b38
  - lupin_mcp.vm_dm_daily_check.main@653d747d06
---
# Test VM access and the daily DM check
Two modules of `lupin_mcp` for tools on the dev host that reach the test VM. Every call goes through `src/scripts/lupin-vm.sh`.

## Reaching the VM
- `lupin_mcp.vm_access` is used by the [[vm-ticket-copier]], the [[vm-dm-relay]], [[workbench-sync]], the daily check below and the [[daily-test-promotion]]. A failure raises `VmAccessError`, which each tool reports in its own words.
- `vm_env` names the script and copies the environment with `LUPIN_GCP_PROJECT_ID`. That comes from the environment, else from `src/scripts/cloud-run.env`, because cron runs no login shell.
- `vm_key` reads the VM's own API key from its key file over IAP. Only the marked output line is read. The key stays in memory, and a refusal quotes stderr only, so the key cannot reach a log.
- `vm_state` asks GCE for the instance state through `vm-status`, and `parse_vm_state` reads the last word, such as `RUNNING`. Either returns None when the state cannot be read; an expired gcloud login is one cause.
- `open_tunnel` holds an IAP tunnel from a local port to the VM's `:7999` for a block, and yields once `port_open` sees it accept. The tunnel runs in its own process group, and the whole group is stopped when the block ends.

## The daily DM check
- `lupin_mcp.vm_dm_daily_check` proves once a day that a DM from dev reaches the VM and its answer comes back. It addresses a seat that does not exist on the VM, so no seat is disturbed.
- `send_probe` posts the DM to the dev server. The relay carries it, the VM refuses it, and the relay records the refusal on dev. `has_final_answer` is True once the relay's ledger entry holds a refusal or a stored row.
- `judge_entry` returns None for the expected refusal, else one sentence naming the stage that failed.
- `read_vm_stopped` is True only for a stopped or suspended instance; a state it cannot read is False, so doubt never hides a failure.
- `send_alert` notifies Rick of a failure. `main` exits 0 on a pass, 2 when the alert arrived, 3 when it did not, and 4 when the VM is off.
