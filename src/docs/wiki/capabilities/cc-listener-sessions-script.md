---
capability: cc-listener-sessions-script
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.cc_listener_sessions.read_logins@6c3f273a51
  - scripts.cc_listener_sessions.print_sessions@23b816cb90
---
# Listener sessions script

`src/scripts/cc_listener_sessions.py <credentials file>` prints the server's WebSocket sessions for `check-cc-listener-status.sh`. The session list shows a plain account only its own sessions. Each project's listeners sign in with that project's service account. So the script signs in with every account in the file. See [[cc-listener-and-ask]] for the listener it reports on.

## What it does
- `read_logins( credentials_file )` returns `{ section name: { email, password } }` for the sections that hold both. An account several sections name is returned once, under the first. A malformed file ends the script with line numbers only, because a line can hold a password.
- `print_sessions( logins )` signs in once with each account and reads `/api/websocket-sessions`. It prints each session once, with `connected`. Ids that start `cc-listener-` get a `<< LISTENER` tag. An account that cannot sign in is named by its section and the type of problem. The others still print. A last line gives the totals.
- It prints section names, never an address or a password.
