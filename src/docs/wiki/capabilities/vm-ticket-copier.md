---
capability: vm-ticket-copier
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.vm_ticket_copier.CopierError@1932e1756c
  - lupin_mcp.vm_ticket_copier.data_dir@27dfb4b561
  - lupin_mcp.vm_ticket_copier.read_settings@d7559dcb56
  - lupin_mcp.vm_ticket_copier.parse_projects@20ffb0bd1d
  - lupin_mcp.vm_ticket_copier.read_all_projects@200d5587ec
  - lupin_mcp.vm_ticket_copier.origin_ref_for@d96dc31116
  - lupin_mcp.vm_ticket_copier.is_copyable@e7265cc966
  - lupin_mcp.vm_ticket_copier.to_create@a347a1a275
  - lupin_mcp.vm_ticket_copier.fetch_vm_rows@7dfabf18e7
  - lupin_mcp.vm_ticket_copier.copy_rows@116c57802d
  - lupin_mcp.vm_ticket_copier.find_closes@a0c9af6cbd
  - lupin_mcp.vm_ticket_copier.close_reason@7f2221af5c
  - lupin_mcp.vm_ticket_copier.close_rows@783a4ef5a2
  - lupin_mcp.vm_ticket_copier.run@65b845b405
  - lupin_mcp.vm_ticket_copier.preview@363e334f1d
  - lupin_mcp.vm_ticket_copier.main@fe9f23c238
---
# VM ticket copier
`lupin_mcp.vm_ticket_copier` copies open tickets from the test VM's task store into the dev store, once each, and closes the partner when one side closes. It reads the VM through an IAP tunnel with the VM's own key ([[vm-access-and-dm-daily-check]]). The dev store's create door for these copies is [[rest-services-vm-ticket-copier-door]].
- `read_settings` reads the switch, filer, projects, port and key file fresh. `parse_projects` reads the comma list of projects, and an empty list means lupin, per Rick's ruling of 7 Dec 2026. `data_dir` names the state and lock folder under the fleet data root.
- `fetch_vm_rows` pages every VM row of a project changed since its cursor, held, parked and closed rows included. `read_all_projects` reads every project before anything is written, so a failed read copies nothing.
- `is_copyable` keeps an open row that is not itself a copy. `origin_ref_for` names it `vm:<uuid>`, and the dev store refuses a second copy with 409.
- `to_create` keeps the title, project, class, priority (P0 included) and urgency, and leaves owner and manager empty. The copy files as `<filer> (vm-propagator)` and lands not_approved, so Rick still approves it.
- `copy_rows` counts each answer as copied (201), already (409) or refused, and prints a line for each copy and refusal. `CopierError` is a VM or store it cannot reach or use.
- `find_closes` pairs each VM original with the dev row whose `origin_ref` names it, when either side is closed. `close_rows` closes the open side the same way, once, and records it in `closes.json`.
- A VM original is closed with a `dev_row` receipt, and a dev copy with a `vm_row` receipt. `close_reason` quotes the receipts and reason that closed the partner.
- `run` copies, then closes back. A project's cursor moves only when none of its rows was refused, so a refused row is read again.
- `preview` is `--dry-run`: it lists what a run would copy and close and writes nothing. `main` exits 0 clean, 1 unreachable, 2 rows refused, 3 switched off and 4 locked.
