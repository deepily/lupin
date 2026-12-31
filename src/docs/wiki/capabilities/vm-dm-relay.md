---
capability: vm-dm-relay
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.vm_dm_relay.RelayError@4fc18f8259
  - lupin_mcp.vm_dm_relay.read_settings@cf0167a4e8
  - lupin_mcp.vm_dm_relay.call_api@80cd8c6b13
  - lupin_mcp.vm_dm_relay.rule_problem@eaa8522391
  - lupin_mcp.vm_dm_relay.list_rows@f011624316
  - lupin_mcp.vm_dm_relay.take_mail@ebefd3c6d8
  - lupin_mcp.vm_dm_relay.find_delivered@5f08cd65ee
  - lupin_mcp.vm_dm_relay.replied_to@159a2906ef
  - lupin_mcp.vm_dm_relay.post_message@2b690f7379
  - lupin_mcp.vm_dm_relay.tell_sender@34dc25bafe
  - lupin_mcp.vm_dm_relay.deliver@c385e2f3c4
  - lupin_mcp.vm_dm_relay.read_seen@c1d7af3fae
  - lupin_mcp.vm_dm_relay.check_receipts@960046b87d
  - lupin_mcp.vm_dm_relay.forget_old@73053ba049
  - lupin_mcp.vm_dm_relay.run_pass@cd86501f0d
  - lupin_mcp.vm_dm_relay.main@f18e304689
---
# Cross-host DM relay
`lupin_mcp.vm_dm_relay` carries DMs addressed to the other host, such as `maria@test-vm`, between the dev server and the test VM. One run is one pass, on the dev host only, through an IAP tunnel ([[vm-access-and-dm-daily-check]]). The VM never holds a dev credential. The server side is [[rest-dm-cross-host-addressing]].
- Each message climbs a ledger in the state file: 1 queued, 2 stored, 3 read, 4 answered. "Delivered" is never claimed. `tell_sender` sends the sender one status DM per rung, to the sender's own session so it cannot enter a mailbox.
- `read_settings` reads the switch, port, key file, seen folder and tag fresh each run. The VM key file is the ticket copier's setting. `call_api` makes one request and keeps the key out of its result; `RelayError` is a read the pass needs that got no answer.
- `rule_problem` asks `GET /api/dm/relay-capability` for the host label and rule version. Nothing is posted to a server without the relay rule, since an older server would hand the address to its name guesser.
- `list_rows` pages a DM listing oldest first by time and message id, so no row is skipped or read twice. `take_mail` turns a mailbox's new rows into ledger entries at rung 1 and moves that mailbox's cursor.
- `deliver` marks an entry attempted and saves before each post. After a crash, `find_delivered` searches the destination for the message's `relay_origin_id` before anything is posted again.
- `post_message` sends a reply through `/api/dm/respond` when `replied_to` finds the message it answers, and anything else through `/api/dm/send`. A seat is always named in the qualified form or by session id.
- `read_seen` greps one VM seat's high-water file for the message ids it was shown. `check_receipts` moves those to rung 3, and tells a waiting sender once when a message stays unread or unanswered. The no-reply note gives the read time in the app timezone.
- `forget_old` drops settled entries after seven days; queued mail is never dropped. `run_pass` refuses a state file it cannot read rather than send both mailboxes again.
- `main` exits 0 clean, 1 when a server is unusable this pass and 2 when a message is refused for good. It exits 3 when switched off, 4 when locked and 5 on an unreadable state file. Exit 6 is a stopped VM, which counts as clean since the job runs every minute.
