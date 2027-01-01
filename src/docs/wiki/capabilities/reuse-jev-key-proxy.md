---
capability: reuse-jev-key-proxy
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  scripts.lib.reuse_key_proxy.CallCap@79ae0ad4b6, scripts.lib.reuse_key_proxy.answer_headers@d3d832c43f, scripts.lib.reuse_key_proxy.forward_jev@f1d2dff4b7,
  scripts.lib.reuse_key_proxy.jev_handler_for@aa4b44b0ed, scripts.lib.reuse_key_proxy.main_jev@c566bfd6a2, scripts.lib.reuse_key_proxy.pinned_body@8530f112e7,
  scripts.lib.reuse_key_proxy.read_key@2c9d12b5ea
]
---
# The Jev key proxy

A second mode of `src/scripts/lib/reuse_key_proxy.py`, for the reuse tools' judging call. A seat reaches Jev through it and never holds the key. It is not yet installed on any VM. The model-server mode is on [[reuse-run-harness-seat-account]].

- `main_jev` listens on 127.0.0.1 only. It forwards `POST /v1/systemone` with a Bearer key, and only for the pinned model.
- `read_key` returns the key in a file, or an empty text and a message when it is absent, unreadable or empty.
- `CallCap` stops the calls at a limit, 5000 by default, counted since the service started. A body over 1 MiB is refused.
- Judging-call answers go through the same `write_answer` as the model-server mode.
- `retry-after` and the request-id headers come back. The key is replaced in anything the server repeats.

## Set up
- Write the MCP file with `LUPIN_JEV_URL=http://127.0.0.1:17998/v1/systemone` set.
- An admin puts the key at `/etc/reuse-proxy/jev-key`, alone on one line.
- `reuse-seat-install.sh` then installs `reuse-jev-proxy.service`. With no key there it refuses and installs nothing. With no address in the MCP file it skips this part.

## Limits and undo
- No firewall rule guards the port, so any account on the VM can spend through it, up to the cap.
- Undo: `systemctl disable --now reuse-jev-proxy`, delete the unit and the key file, and restore `seat-mcp.json.previous`.
