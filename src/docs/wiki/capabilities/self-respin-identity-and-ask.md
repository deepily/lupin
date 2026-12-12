---
capability: self-respin-identity-and-ask
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.self_respin_core.SelfRespinResult@af66a547a7
  - lupin_mcp.self_respin_core.self_respin_from_bridge@f41846f86e
  - lupin_mcp.self_respin_core.resolve_identity_from_cc_meta@17132a9060
  - lupin_mcp.self_respin_core.resolve_own_identity@ed095de777
  - lupin_mcp.self_respin_core.lookup_persona_record@49baefea4e
  - lupin_mcp.self_respin_core.parse_own_pressure@2b3464799c
  - lupin_mcp.self_respin_core.confirmation_text@6cb74cb84a
  - lupin_mcp.self_respin_core.confirmation_kwargs@71ad707c49
  - lupin_mcp.self_respin_core.gate_proceed@4f1b137bf0
  - lupin_mcp.self_respin_core.last_call_verdict@152c264efe
  - lupin_mcp.respin_model.manager_respin_model@63b5e9a8fa
  - lupin_mcp.respin_model.running_model@662d0fb1b7
---
# Self re-spin: identity, pressure and the ask
`self_respin` lets a seat at its context ceiling clear its own pane and wake as the same seat ([[mcp-session-spawn-and-reap]]). This page covers who is asking and whether to go. The engine is in `self_respin_core.py`.
- `SelfRespinResult` is the outcome. Its `status` is `scheduled`, `declined` or `aborted`, and `warnings` never change it. It also carries `manager_model` and `running_model`, for reporting only.
- `self_respin_from_bridge` resolves the seat's own identity and context pressure, then runs the verb. The id comes from the bridge, never from the caller. Its `models_fn` supplies the two models of a run that reaches the verb.
- `manager_respin_model` is the spawn model a manager seat would get: the `manager` setting, then `default`. A worker seat gets None.
- `running_model` is the model of the seat's latest assistant turn in its transcript. Neither function raises, and neither changes a seat's model.
- `resolve_identity_from_cc_meta` returns the session id and persona, with the stable id first. `resolve_own_identity` falls back to a default when the bridge call raises.
- `lookup_persona_record` finds a seat in the pressure roster, ignoring capitalisation. An exact key wins.
- `parse_own_pressure` returns the status and percent of window for one persona from the pressure section.
- `confirmation_text` is the spoken ask, in the third person, so the listener knows which seat is asking.
- `confirmation_kwargs` holds every argument of that ask, so tests can pin them. It defaults to yes, so an absent human does not strand a seat.
- `gate_proceed` turns the answer into proceed or abort. A real no aborts, and a defaulted answer proceeds.
- `last_call_verdict` returns skip, proceed or unknown, and never raises. Marker and clear steps are on [[self-respin-memento-and-clear]].
