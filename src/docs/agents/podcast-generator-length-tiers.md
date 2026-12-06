# Podcast Generator: length tiers

Every podcast has a `length`: `short`, `medium` (the default) or `long`. The same word works on the
podcast job, the research-to-podcast job, the submit command, `request_job`'s podcast options, the doc-viewer
start door and the podcast CLI (`--length`).

## The tiers

The bands are counted spoken words at 150 words a minute. Our code counts them
(`cosa.agents.podcast_generator.length`); the model's `estimated_duration_minutes` is ignored.
Pause tags such as `<break time="1.0s"/>` and bare punctuation are not words.

| length | minutes | words | target words | dialogue turns asked for |
|---|---|---|---|---|
| short | 4 to 6 | 600 to 900 | 750 | 6 to 16 |
| medium | 9 to 11 | 1,350 to 1,650 | 1,500 | 14 to 30 |
| long | 15 to 30 | 2,250 to 4,500 | source words / 4, kept inside the band | 24 to 70 |

## What happens to a script

1. The script prompt states the target, the word ceiling and the turn cap.
2. A script over the word ceiling gets one revise pass, before anyone reviews it.
3. Still over, or the revise call failed: the job fails and names the counts. The script is saved and the error gives its path.
   Nothing is trimmed silently and no audio is bought.
4. A script under the word floor is kept, with a warning.
5. A script a person revises at review goes through the same check.
6. Only words can fail a job. The turn cap is in the prompt, and a script over it only logs a warning.
7. After stitching, the completion card shows the tier, the band, the counted words and turns, and the
   measured audio length. The job keeps the same line in `artifacts[ "length" ]`.

## Not checked

- Translated scripts. The bands are English words; the card still shows the measured audio.
- The CLI's `--generate-audio`, which renders a saved script a person picked.
- The CLI's `--edit-script`, which revises a saved script and makes no audio.

## Choosing the default

A request beats the script type's INI key, which beats `podcast length`.

| INI key | ships as |
|---|---|
| `podcast length` | `medium` |
| `podcast status report length` | `short` (it is a five minute report) |
| `podcast explainer length` | `medium` |

A length replaces the old per-type duration and exchange-count keys, which are gone.
An unknown length is refused, naming the three valid ones.
