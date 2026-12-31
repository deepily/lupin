---
capability: process-explainer-settings-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.process_explainer.settings_check.read_setting_sources@87195e22e0, cosa.agents.process_explainer.settings_check.check_settings@3a38216db5
]
---
# Process explainer: the settings check
A drawing's `status`, such as "built, switched off", rests on a `setting` in its `source`: a settings key and the value the drawing gives it. This check compares each one with Lupin's settings file, `lupin-app.ini`. The reader, [[process-explainer]], has checked only the shape.

- `settings_check.check_settings( data, config=None )` checks every `setting` of a scene file that passed `scenes.check_scenes`. `config` is the `ConfigurationManager` to read, or the process's own when left out. It writes nothing.
- It returns a dict with `verdict`, `checked` and `refused`. `checked` holds each key and value that matched, once. `refused` holds one sentence for each fault, naming the element or arrow that holds it.
- A key the settings file lacks is refused. A value that differs is refused, and the sentence gives both values. Both are compared as text, after blanks are stripped, so a different case differs.
- Every setting is held to the file, whatever its status. A `planned` status is checked like a `built, switched off` one.
- `verdict` is `refused` when anything is refused, and `passed` otherwise. A drawing with no setting passes and reads nothing.
- It checks that a value is the one in the file. It does not know what a value means for a status, so the author picks the setting that makes the status true.
- A change of the setting in the file refuses the drawing the next time it is checked, with no change to the drawing.
