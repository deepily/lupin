---
capability: agent-stale-server-advice
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.shared.stale_server.describe_failure@d457c35833
---
# Stale server advice

A server loads a module once. A job may import a helper late, inside a function. After a merge, that code can ask an old module for a name it lacks. Python then reports only "cannot import name".

## What it does
- `describe_failure( error )` puts an exception in words a person can act on. Take a failed import of a name that the file on disk does define. The loaded module is older than the file, so it returns the advice to restart the server. Every other exception gives `str( error )`, and so does an unreadable file.
- The advice comes first, because the spoken alert is cut after 100 characters.
- It raises nothing of its own.
- `AgenticJobBase` stores it as the job's `error` on failure ([[agentic-job-contract]]), and the demo builder job uses it when a link cannot be written ([[demo-builder]]).
