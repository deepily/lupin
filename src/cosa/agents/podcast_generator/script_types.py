#!/usr/bin/env python3
"""
Script-type profiles for the podcast generator.

Each type is a frozen profile: prompts, default length, analysis kind and review default.
Precedence for any value is request, then profile, then INI.
"""

from dataclasses import dataclass
from typing import Optional

from .config import PodcastConfig
from .length import MEDIUM, SHORT, get_tier, validate_length
from .prompts.explainer import EXPLAINER_OUTLINE_SYSTEM_PROMPT, EXPLAINER_SYSTEM_PROMPT
from .prompts.script_generation import CONTENT_ANALYSIS_SYSTEM_PROMPT, SCRIPT_GENERATION_SYSTEM_PROMPT
from .prompts.status_report import STATUS_DIGEST_SYSTEM_PROMPT, STATUS_REPORT_SYSTEM_PROMPT

RESEARCH_CRITICAL = "research_critical"
STATUS_REPORT     = "status_report"
EXPLAINER         = "explainer"
DEFAULT_TYPE      = RESEARCH_CRITICAL

REVIEW_ASK      = "ask"
REVIEW_ONE_SHOT = "one_shot"
REVIEW_MODES    = ( REVIEW_ASK, REVIEW_ONE_SHOT )

ANALYSIS_RESEARCH = "research"
ANALYSIS_DIGEST   = "status_digest"
ANALYSIS_OUTLINE  = "explainer_outline"

# Fallbacks used when the INI key is absent; they match lupin-app.ini. A status report is
# sold as five minutes, so it is short; every other type takes the default length.
STATUS_DEFAULT_LENGTH      = SHORT
STATUS_DEFAULT_AUDIENCE    = "general"
EXPLAINER_DEFAULT_LENGTH   = MEDIUM
EXPLAINER_DEFAULT_AUDIENCE = "general"


@dataclass( frozen=True )
class ScriptTypeProfile:
    """
    One script type: what it writes, how it analyses and whether it stops for review.

    The ini_* fields name the INI keys that hold the type's own values. None means the
    type uses the generic podcast keys that PodcastConfig.from_config already read.
    The default_* fields are what a type with its own keys gets when a key is absent.
    """

    name                   : str
    review_default         : str
    analysis_kind          : str
    system_prompt          : str
    analysis_system_prompt : str
    ini_length_key         : Optional[ str ] = None
    ini_audience_key       : Optional[ str ] = None
    default_length         : Optional[ str ] = None
    default_audience       : Optional[ str ] = None


PROFILES = {
    RESEARCH_CRITICAL : ScriptTypeProfile(
        name                   = RESEARCH_CRITICAL,
        review_default         = REVIEW_ASK,
        analysis_kind          = ANALYSIS_RESEARCH,
        system_prompt          = SCRIPT_GENERATION_SYSTEM_PROMPT,
        analysis_system_prompt = CONTENT_ANALYSIS_SYSTEM_PROMPT,
    ),
    STATUS_REPORT : ScriptTypeProfile(
        name                   = STATUS_REPORT,
        review_default         = REVIEW_ONE_SHOT,
        analysis_kind          = ANALYSIS_DIGEST,
        system_prompt          = STATUS_REPORT_SYSTEM_PROMPT,
        analysis_system_prompt = STATUS_DIGEST_SYSTEM_PROMPT,
        ini_length_key         = "podcast status report length",
        ini_audience_key       = "podcast status report audience",
        default_length         = STATUS_DEFAULT_LENGTH,
        default_audience       = STATUS_DEFAULT_AUDIENCE,
    ),
    EXPLAINER : ScriptTypeProfile(
        name                   = EXPLAINER,
        review_default         = REVIEW_ASK,
        analysis_kind          = ANALYSIS_OUTLINE,
        system_prompt          = EXPLAINER_SYSTEM_PROMPT,
        analysis_system_prompt = EXPLAINER_OUTLINE_SYSTEM_PROMPT,
        ini_length_key         = "podcast explainer length",
        ini_audience_key       = "podcast explainer audience",
        default_length         = EXPLAINER_DEFAULT_LENGTH,
        default_audience       = EXPLAINER_DEFAULT_AUDIENCE,
    ),
}


def get_profile( script_type: Optional[ str ] ) -> ScriptTypeProfile:
    """
    Look up a profile by name, refusing an unknown name.

    Requires:
        - script_type is a profile name, or None for the default type

    Raises:
        - ValueError naming the unknown type and the valid ones
    """
    name = DEFAULT_TYPE if script_type is None else script_type
    if name not in PROFILES:
        raise ValueError( f"Unknown script_type {script_type!r}; valid types: {', '.join( PROFILES )}" )
    return PROFILES[ name ]


def validate_review( review: Optional[ str ] ) -> Optional[ str ]:
    """
    Return review unchanged when it is None or a known mode.

    Raises:
        - ValueError naming the unknown mode and the valid ones
    """
    if review is not None and review not in REVIEW_MODES:
        raise ValueError( f"Unknown review {review!r}; valid modes: {', '.join( REVIEW_MODES )}" )
    return review


def effective_review( config: PodcastConfig ) -> str:
    """
    Return the review mode a config runs with: its own, else its profile's default.

    Raises:
        - ValueError when config.script_type or config.review is unknown
    """
    review = validate_review( config.review )
    return review if review is not None else get_profile( config.script_type ).review_default


def apply_script_type(
    config,
    config_mgr,
    script_type      : Optional[ str ] = None,
    review           : Optional[ str ] = None,
    audience         : Optional[ str ] = None,
    audience_context : Optional[ str ] = None,
    length           : Optional[ str ] = None,
) -> PodcastConfig:
    """
    Apply a script type and a request's choices onto a config built from the INI.

    Requires:
        - config is a PodcastConfig that PodcastConfig.from_config built from config_mgr

    Ensures:
        - request values beat profile values, and profile values beat the INI
        - config is changed in place and returned, with the resolved script_type, a concrete review mode and a known length

    Raises:
        - ValueError when script_type, review or length is unknown, including a length the INI holds
    """
    profile = get_profile( script_type )
    review  = validate_review( review )
    validate_length( length )

    def _read( key, default, rtype ):
        return config_mgr.get( key, default=str( default ), silent=True, return_type=rtype )

    if profile.ini_length_key is not None:
        config.length   = _read( profile.ini_length_key,   profile.default_length,   "string" )
        config.audience = _read( profile.ini_audience_key, profile.default_audience, "string" )

    if audience:         config.audience         = audience
    if audience_context: config.audience_context = audience_context
    if length:           config.length           = length
    get_tier( config.length )

    config.script_type = profile.name
    config.review      = review if review is not None else profile.review_default
    return config


def resolve_podcast_config(
    config_mgr,
    script_type      : Optional[ str ] = None,
    review           : Optional[ str ] = None,
    audience         : Optional[ str ] = None,
    audience_context : Optional[ str ] = None,
    debug            : bool = False,
    length           : Optional[ str ] = None,
) -> PodcastConfig:
    """
    Build a PodcastConfig from the INI, then apply the script type and the request.

    Requires:
        - config_mgr is a ConfigurationManager

    Ensures:
        - returns what apply_script_type returns for a config from PodcastConfig.from_config

    Raises:
        - ValueError when script_type, review or length is unknown
    """
    get_profile( script_type )
    validate_review( review )
    validate_length( length )
    return apply_script_type( PodcastConfig.from_config( config_mgr, debug=debug ), config_mgr,
                              script_type=script_type, review=review, audience=audience, audience_context=audience_context, length=length )
