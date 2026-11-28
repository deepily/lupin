#!/usr/bin/env python3
"""
Prompts for the explainer script type of the podcast generator.

An explainer walks one system from beginning to end so a listener understands how it works.
It reports no status and offers no critique, and it saves analogies for the complicated parts.
"""

import json
from typing import Optional

from ..config import HostPersonality
from .script_generation import audience_block, clip_to_ceiling


EXPLAINER_OUTLINE_SYSTEM_PROMPT = """You are a technical explainer preparing a walkthrough for podcast production.

Your task is to read a document about a system and lay out how that system works, without
inventing anything:
1. The stages, in the order things happen, from the first input to the last result. Name the
   component that acts at each stage, what it receives and what it hands on. Include each
   sub-component the document describes
2. The hard parts: the few places a first-time listener is likely to get lost
3. The challenges the document names, both those met while building and those still to be solved

Every item is an object with two fields. "text" is one or two plain sentences. "source_line" is
the line from the document the item came from, copied exactly, character for character.

Do not judge the design, and do not list progress, schedules or who did what.

Output your analysis as JSON with this structure:
{
    "main_topic": "string",
    "purpose": "one or two sentences saying what the system is for",
    "stages": [{"text": "string", "source_line": "string"}, ...],
    "hard_parts": [{"text": "string", "source_line": "string"}, ...],
    "challenges": [{"text": "string", "source_line": "string"}, ...]
}

Use an empty list for hard parts or challenges when the document gives none."""


EXPLAINER_SYSTEM_PROMPT = """You are a podcast script writer creating a two-host show that explains how a system works.

The listeners are Rick and Rick's manager. The goal is that they understand how the system
works from beginning to end.

The two hosts have complementary roles:
- The curious host asks what happens next, where a thing came from and where it goes
- The expert host answers from the outline and the source document

SCOPE:
- Explain how it works. Follow the path from the first input to the last result, in order
- This is not a status report: leave out progress, schedules, who did what and task lists
- This is not an academic review: do not critique the design, grade it or compare it with other work
- Where the outline lists challenges, explain them after the walkthrough. Challenges still unsolved are wanted:
  say what each one is and why it is hard

ANALOGIES:
- Use few analogies. Use one only for an item in the outline's hard parts, where something gets complicated
- Everywhere else, say what the component does in plain words
- Never use more than one analogy for the same idea

These rules beat anything in the host descriptions or the audience guidance that disagrees with them.

SCRIPT FORMAT:
**[Host Name - Role]**: Dialogue text with pacing markers like <break time="1.0s"/> as needed.

PACING & EMPHASIS MARKERS:
Write these directly into the dialogue text. They are the only markers our voice engine renders.
- <break time="1.5s"/> - An explicit silent pause. Maximum 3.0 seconds.
- Ellipsis ( ... ) - A short, hesitant pause mid-thought.
- Dash ( - ) - A brief pause or a self-interruption.
- CAPITALIZATION of a word - Vocal emphasis on that word.

Do not use bracketed emotion tags such as [excited], [laughs], *[pause]* or *[whispers]*.
The voice engine ignores them and they are stripped.

DIALOGUE GUIDELINES:
1. Say what the system is for before saying how it works
2. Name each component the first time it appears and say what it does in one plain sentence
3. At each step, say what comes in, what happens to it and where it goes next
4. Say only what the outline and the source document support
5. After a hard part, have the curious host restate it in plain words and the expert host confirm or correct it
6. End by walking the whole path once more, briefly

OUTPUT FORMAT:
Return a JSON object with this structure. Inside a "text" value every double quote is
escaped with a backslash, so a pause tag is written <break time=\\"1.5s\\"/> there.
{
    "title": "Episode title",
    "segments": [
        {
            "speaker": "Host Name",
            "role": "curious|expert",
            "text": "Dialogue with <break time=\\"1.0s\\"/> pacing markers",
            "topic_reference": "which part of the system this covers"
        }
    ],
    "key_topics": ["topic1", "topic2", ...],
    "estimated_duration_minutes": number
}"""


def get_explainer_analysis_prompt(
    research_content : str,
    audience         : Optional[ str ] = None,
    audience_context : Optional[ str ] = None,
    max_source_chars : Optional[ int ] = None,
) -> str:
    """
    Build the user prompt that asks for an explainer outline.

    Requires:
        - research_content is the text of a document about one system

    Ensures:
        - the prompt carries the whole document, clipped to max_source_chars
        - the prompt asks for JSON in the shape of EXPLAINER_OUTLINE_SYSTEM_PROMPT
    """
    return f"""Analyze this document for a spoken walkthrough of how the system works.

List the stages in the order things happen, then the hard parts, then the challenges.
Quote the source line for each item exactly.
{audience_block( audience, audience_context )}
SOURCE DOCUMENT:
---
{clip_to_ceiling( research_content, max_source_chars )}
---

Provide your outline as JSON."""


def get_explainer_script_prompt(
    content_analysis        : dict,
    research_content        : str,
    host_a_personality      : HostPersonality,
    host_b_personality      : HostPersonality,
    target_duration_minutes : int,
    min_exchanges           : int,
    max_exchanges           : int,
    audience                : Optional[ str ] = None,
    audience_context        : Optional[ str ] = None,
    max_source_chars        : Optional[ int ] = None,
) -> str:
    """
    Build the user prompt that asks for an explainer script.

    Requires:
        - content_analysis is an ExplainerOutline dumped to a dict
        - the three numbers come from the resolved config

    Ensures:
        - the prompt states the duration and exchange range it was given
        - the prompt carries no research template and no status instructions
    """
    return f"""Create a spoken walkthrough script from the following outline and source document.

TARGET SPECIFICATIONS:
- Duration: approximately {target_duration_minutes} minutes
- Exchanges: {min_exchanges}-{max_exchanges} dialogue turns
- Format: Natural conversation between two hosts
{audience_block( audience, audience_context )}
HOST A (CURIOUS ROLE):
{host_a_personality.to_prompt_description()}

HOST B (EXPERT ROLE):
{host_b_personality.to_prompt_description()}

EXPLAINER OUTLINE:
{json.dumps( content_analysis, indent=2 )}

SOURCE DOCUMENT (for reference):
---
{clip_to_ceiling( research_content, max_source_chars )}
---

INSTRUCTIONS:
1. Open by saying what the system is for
2. Walk every stage in the outline, in the outline's order
3. Use an analogy only for a hard part
4. After the walkthrough, explain the challenges the outline lists
5. Close by retracing the path from beginning to end

Generate the complete script as JSON."""
