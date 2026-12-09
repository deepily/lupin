---
capability: rest-services-vm-ticket-copier-door
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.task_store_rules.is_vm_propagation@61114b76cc
  - cosa.rest.task_store_rules.is_vm_propagator_close@c3201c1007
  - cosa.rest.task_store_rules.is_vm_copy_close@956b17d545
  - cosa.rest.task_approval_settings.get_vm_propagator_close_enabled@a1fcae80ef
  - cosa.rest.task_approval_settings.get_vm_copy_close_enabled@5d7c55676f
---
# Ticket copier exemptions

The three places where the task store treats the test-VM ticket copier differently. Both match on the tool name `(vm-propagator)` that the caller declares, and check that claim no further.

## Copying a row to dev
- `is_vm_propagation( created_by, origin_ref, status )` is true for an `origin_ref` of `vm:<id>`, that creator suffix and status `not_approved`.
- Such a create keeps the source priority, P0 included. It skips the priority firewall and the ratio gate, and each use is logged.
- One copy exists per source row: a repeat `origin_ref` is refused 409, and a unique index backs that.

## Closing the original on the VM
- `is_vm_propagator_close` is true for a `done`, `dropped` or `wont_fix` transition on a row with no `origin_ref`.
- The actor needs the suffix, and the receipts need a `dev_row` UUID.
- The reason must open with the fixed "Closed on dev" sentence for that row and status, then the dev receipts. Only `dropped` and `wont_fix` may say `none`.
- Such a close skips the approval gates, from any open status.
- `get_vm_propagator_close_enabled` reads `task store vm propagator close enabled`. It is true only in the test VM's config block, and anything unreadable is false.

## Closing the dev copy when the VM closed first
- Rick ruled on 8 Dec 2026 that a ticket closed on the VM first closes its dev copy. `is_vm_copy_close` is the mirror of `is_vm_propagator_close`, for the dev store.
- It is true for a `done`, `dropped` or `wont_fix` transition by an actor with the suffix. The receipts name a `vm_row` UUID, and the target's `origin_ref` must be `vm:<that UUID>`.
- The reason must open with "Closed on the VM: row <id> is <status>. VM receipts: ", then the VM receipts. Only `dropped` and `wont_fix` may say `none`.
- `get_vm_copy_close_enabled` reads `task store vm copy close enabled`. It is true only in dev's config block, has no stored override, and anything unreadable is false. So each host accepts only its own direction.

## Don't
- Don't treat the tool-name suffix as authentication. It is a string the caller types.
- Don't send a `dev_row` or `vm_row` receipt on any other transition. The router refuses it.
