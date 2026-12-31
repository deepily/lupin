---
capability: principle-extractor-job
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.principle_learner.enqueue_after_answer.enqueue_after_answer@ab3b706698
  - cosa.agents.principle_learner.enqueue_after_answer.is_enabled@b49876fbb2
  - cosa.agents.principle_learner.enqueue_after_answer.register_job@09d7d1cfa0
  - cosa.agents.principle_learner.extractor_job.PrincipleExtractorJob@dfefdd0305
  - cosa.agents.principle_learner.extractor_job.default_embed@e98982141d
  - cosa.agents.principle_learner.extractor_job.default_session@42b97853f4
  - cosa.agents.principle_learner.extractor_job.encoder_version@226928f982
  - cosa.agents.principle_learner.extractor_rules.owners_own_answer@4814156a64
  - cosa.agents.principle_learner.extractor_rules.repeated_prompt_family@88ee84771e
---
# Principle extractor job

A queued job that turns one human answer into evidence. It sends the owner nothing: no notification, no progress card, no voice line. Prompt and rules are in [[principle-extractor-prompt-and-rules]], the tables in [[rest-preference-principle-tables]].

## What it does
- `enqueue_after_answer( queue, notification_id, owner_id, owner_email, response_options, ... )` is called once per answered ask by the answer door. It returns `queued`, `reason` and `job_id`.
- `is_enabled` reads the enable key on each call, so a flip needs no restart. A missing key raises `MissingConfigKeyError`. When disabled, nothing is queued or touched.
- When enabled it queues one extractor job now and one review-card sweep after the extractor ends. The sweep is the only job that may send a card ([[principle-review-card-sweep]]).
- A waiting thread queues the sweep once the extractor reaches a terminal state, failed or not. After `give_up_after` seconds it queues the sweep anyway, because the sweep reads only the database.
- `register_job( queue, job, show )` gives the job a user-scoped id when `show` is true, so the owner's queue listing can find it. Otherwise it leaves the job out.
- `PrincipleExtractorJob` has the fixed session id `principle-extractor`. A skipped answer, one not attributed to its owner or with nothing to read, writes nothing and calls no model.
- The run reads the version tags and writes under `current_extractor_version`. The tags pick the system prompt and the rule checks ([[principle-extractor-prompt-and-rules]]). With the `unread` tag on, an unread yes/no text becomes one entry instead of a skip.
- With `principle learner decision stage enabled` on, each checked field keeps the decision stage the model gave, when it is one of the two stages. With `principle learner meaning record input enabled` on, each entry is marked `final` or `draft` by where its text came from. An entry read from the final answer also gets its structure from the newest meaning record of schema version 1 or 2. Both versions hold the fields it reads, and version 2 adds the relation. The summary then carries `answer_read`, the map of field key to `final` or `draft`.
- `do_all` runs the extraction and returns the summary the queue stores. It raises what the work raises, after marking the job failed. `last_question_asked` shows `[Principle extractor]` and the notification id.
- `encoder_version()` names the embedding model and the text recipe, as `<model name>:<recipe>`, built by `principle_retrieval.encoder_version_of`. The extractor reads the draft with `revealed_draft`. `default_embed` embeds a text with the configured provider.
- The provider must make 768-dimension vectors. Another width fails loudly when a principle is stored.
- `default_session` opens a database session that commits on success and rolls back on error.
- `extractor_rules.owners_own_answer( row, actorless_ui )` is True when the answering user is the recipient and the source is the screen. The extractor and the review cards both gate on it. The extractor passes the switch `principle learner actorless ui answers enabled`.
- With that switch on, a screen answer that names no user also counts as the owner's, unless its message is a repeated prompt. Nor does a cancelled answer count. With it off, an answer with no user is False. A timeout default, a proxy answer and another account's answer are False either way.
- `repeated_prompt_family( message )` names the family of prompt a machine repeats word for word. Its families are the stop hook's "anything else" and a re-spin at the context ceiling. They also include a promotion out of the holding area and a job's confirm or review step. It returns the first family with a pattern found in the message, ignoring case, else None.
