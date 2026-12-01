---
capability: persona-name-hold
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - lupin_cli.claude_code.hooks.lib.persona_name_hold.write_name_holds@be8a9d3a6e
  - lupin_cli.claude_code.hooks.lib.persona_name_hold.held_name_keys@56976ee3ce
  - lupin_cli.claude_code.hooks.lib.persona_name_hold.release_name_hold@c6111f1aed
---
# Persona name hold

A reap holds the name of each re-spun persona, so another spawn cannot draw it before the successor asks. The reap path is in [[respin-credit-and-reap-branch-check]]; the allocator is in [[rest-services-voice-persona-chains]].

## What it does
- `write_name_holds( folder, personas, manager_session_id )` writes one `name-hold-<slug>.json` per name beside the session bridges. It returns the slugs written and skips a name with no letters or digits.
- `held_name_keys( folder )` returns the canonical keys of the names held now.
- `release_name_hold( folder, persona )` removes a hold and returns whether one was removed. The allocator calls it when somebody asks for that name.

## Invariants
- A hold lasts 900 seconds.
- An expired, unreadable, future-dated or non-numeric hold is ignored.

## Don't
- Don't expect a hold to keep a name from a request that names it. Another manager asking for the held name by name still gets it.
