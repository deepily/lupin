---
capability: demo-builder-brief-and-card
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_builder.brief.Item@006ce39a88
  - cosa.agents.demo_builder.brief.Understanding@8216bc8bb0
  - cosa.agents.demo_builder.brief.build_system_prompt@80e1c9659a
  - cosa.agents.demo_builder.brief.build_user_message@4b59bbf958
  - cosa.agents.demo_builder.brief.carry_kept@ab6f9f6a94
  - cosa.agents.demo_builder.brief.read_understanding@c7e8249f25
  - cosa.agents.demo_builder.brief.understand@b23d741d7f
  - cosa.agents.demo_builder.card.Answers@64f12ab828
  - cosa.agents.demo_builder.card.build_card@993361e27e
  - cosa.agents.demo_builder.card.length_label@3c49a13bd3
  - cosa.agents.demo_builder.card.length_seconds@17d4889a58
  - cosa.agents.demo_builder.card.read_answers@06151895a4
  - cosa.agents.demo_builder.client.DemoBuilderClient@9df9c3dc56
  - cosa.agents.demo_builder.config.DemoBuilderConfig@bfdd2846ef
  - cosa.agents.demo_builder.config.load_config@16bb130999
---
# Demo builder: the brief, the card and the settings
The first half of [[demo-builder]]. It covers the model call, the clarification card and the settings.

## The model call
- `understand( client, brief, config, previous, kept, added )` asks the model once what the brief means.
- `build_system_prompt` and `build_user_message` make its prompts. The user message carries the brief, the last reply, what they kept and what they wrote in.
- `read_understanding` turns the JSON reply into an `Understanding`. It holds facets and extras, each an `Item`: a short name and a line saying what the video would show.
- `carry_kept` puts back what they kept and the new reply left out.
- `DemoBuilderClient` is the bounded Claude Code client for these calls.

## The card
- `build_card` builds the one clarification card.
- `read_answers` reads the answers into an `Answers`. Its `added_something` is true when they wrote something in or asked for other ideas.
- `length_label` gives the card's name for a length target. `length_seconds` reads a length picked from the card or written in by hand.

## The settings
- `load_config` reads the `demo builder` INI keys into a `DemoBuilderConfig`.
- Its `audience_list` and `length_list` are the audiences and the length targets the card offers.
