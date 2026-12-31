---
capability: process-explainer-code-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.process_explainer.code_check.read_code_sources@dd00cf3dc6, cosa.agents.process_explainer.code_check.read_commit@5d37668f9e,
  cosa.agents.process_explainer.code_check.read_repo_index@a709c43da3, cosa.agents.process_explainer.code_check.check_code@f24f153a1c,
  cosa.agents.process_explainer.code_check.read_clean@915ae729d3,
  cosa.agents.process_explainer.scenes.read_sources@aab507d2a8
]
---
# Process explainer: the code check
An architecture drawing says where each box and arrow comes from. A `code` source is `<repo>:<dotted name>`, such as `unified-headless-wrapper:uhw_kernel.gate.decide`. This check looks each one up in that repo's symbol index ([[symbol-index]]), and the scene file's own reader, [[process-explainer]], has already checked its shape. Index ids are compared in that same form, also for the lupin tree, whose ids carry no repo prefix.

- `code_check.check_code( data, repos, approved=None, config=None )` checks every `code` source of a scene file that passed `scenes.check_scenes`. `repos` is the same map of `ScopeConfig` the reader takes. `approved` maps a code name to the pin approved for it. It writes nothing.
- It returns a dict. `refused` holds one sentence for each name the index lacks, and says whether an element or an arrow holds it. `changed` holds each name whose pin differs from the approved one, with both pins. `pins` holds the pin of every name found, and `unpinned` the names found with no approved pin.
- `verdict` is `refused` when a name is made up, else `could not check`, else `reported` when a function changed, else `passed`.
- `scenes.read_sources( data )` lists the `source` of every element and arrow. This check and [[process-explainer-settings-check]] both walk it.
- A pin hashes a function's code without its comments and docstrings. A comment added changes nothing, and a new signature changes the pin.
- A repo the server does not serve, a missing folder, or failing index settings give `could not check` once for that repo. It is never a pass.
- When the index could not parse a file, a missing name is `could not check` too, because it may be in that file.
- `commits` holds the commit each repo was read at, or `None` when the folder is not a checkout. `clean` says whether that checkout held no uncommitted change, because the index reads the working tree and the commit is `HEAD`. Both are `None` when git fails or takes over ten seconds.
- The index is built from the repo's own `index` keys in `lupin-app.ini`, which `unified-headless-wrapper` now has. Each repo is read once per call, so a call costs one index build per repo.
- The code is read from the working branch checkout. On 21 December 2026 that was commit `a5f01c8`, and the four names in the kernel map fixture were all found.
- Port 8000 cannot see `unified-headless-wrapper` until its folder mapping is added, so a check run there says `could not check`.
