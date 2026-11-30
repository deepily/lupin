---
capability: podcast-length-tiers
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.agents.podcast_generator.length.LengthTier@0193e11e01
  - cosa.agents.podcast_generator.length.count_spoken_words@ddfc3bb057
  - cosa.agents.podcast_generator.length.get_tier@9c454a53b4
  - cosa.agents.podcast_generator.length.length_card_line@912fb35b04
  - cosa.agents.podcast_generator.length.length_cut_feedback@259b05c2fe
  - cosa.agents.podcast_generator.length.length_prompt_block@afc846bb87
  - cosa.agents.podcast_generator.length.validate_length@be92d81b15
---
# Podcast length tiers

A podcast is `short`, `medium` (the default) or `long`. The tiers are in `podcast_generator/length.py`. The run that holds a script to its tier is [[podcast-generation]]. The bands and the full behaviour are in `src/docs/agents/podcast-generator-length-tiers.md`.

## What it does
- A `LengthTier` is a band of spoken words and a range of dialogue turns. `describe` gives the band in minutes and words.
- `target_words( source_words )` is the middle of the band. For `long` it is the source words divided by 4, kept inside the band.
- `is_over( words )` is true above the word ceiling. Turns never count.
- `get_tier( None )` is `medium`, and an unknown name raises `ValueError`. `validate_length` accepts `None` or a tier name.
- `count_spoken_words` counts neither pause tags nor tokens with no letter or digit. Its text must already have the prosody markers stripped.
- `length_prompt_block` tells the model the target, the ceiling and the turn cap. `length_cut_feedback` asks for one cut of a script that is over.
- `length_card_line` puts the band beside the words, turns and measured audio, and marks a script under the floor.

## Don't
- Don't read the model's own duration estimate. Only counted words can fail a job.
