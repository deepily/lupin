# Voice routing, a later step

Only when Rick asks, and only after the end-to-end run in section 7 of the skill has passed:

1. Add the command to `_SPEAKABLE_AGENTIC`, and to `_USER_INITIABLE_AGENTIC` if a person may also pick it from the list.
2. Add its description to `_AGENTIC_DESCRIPTIONS`, and its name to `CARD_LABELS`. Add the command to `_SERVED_ORDER` as well, or rebuilding the router prompt raises `ValueError`.
3. Remove its entry from `INITIAL_DETECTION_EXEMPTIONS`. If it takes a file, see how the podcast contract turns a spoken description into a path, under `special_handlers`.
4. Rebuild the router prompt with `PYTHONPATH=src python -m cosa.rest.v2.router_prompt_generator`. Never edit that file by hand. The command can be spoken from this point.
5. Add its example phrases to `src/conf/training/agent-router-agentic-commands.json`. Training on them is a separate step, and Rick starts it.
