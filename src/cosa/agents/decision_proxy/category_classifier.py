#!/usr/bin/env python3
"""
Abstract category classifier interface for the Decision Proxy.

Concrete implementations live in domain layers (e.g., swe_team/proxy/
engineering_classifier.py). This module defines the abstract interface
that all classifiers must implement.

Dependency Rule:
    This module never imports from notification_proxy or swe_team.
"""

import re
from abc import ABC, abstractmethod
from typing import Tuple


SUFFIXES       = ( "s", "es", "d", "ed", "ing", "er", "ers", "ize", "ized", "izes", "izing" )
E_SUFFIXES     = ( "ing", "er", "ers" )
DOUBLE_SUFFIXES = ( "ed", "ing", "er", "ers" )
SHORT_KEYWORD  = 3


def keyword_pattern( keyword ):
    """
    Build the pattern that finds a keyword as a whole word, with its common endings.

    A raw substring test let "pip" match inside "pipeline" and "test" inside "latest".
    Plain whole-word matching then missed "deployer", "containerized" and "truncated".

    Requires:
        - keyword is a non-empty lower-case string

    Ensures:
        - A keyword made only of letters also matches with a common ending such as s, ed, ing, er or ized
        - A keyword ending in "e" also matches with the "e" dropped before ing, er or ers
        - A keyword of four letters or more also matches with its last letter doubled before ed, ing, er or ers
        - A keyword of three letters or fewer takes only a plural "s", so "pip" never matches "pipes"
        - A keyword with a space or punctuation ( "rm -rf", "requirements.txt" ) matches only as written
        - No match may start or end inside a longer word
    """
    forms = [ re.escape( keyword ) ]
    if keyword.isalpha():
        if len( keyword ) <= SHORT_KEYWORD:
            forms.append( re.escape( keyword ) + "s" )
        else:
            forms += [ re.escape( keyword ) + suffix for suffix in SUFFIXES ]
            if keyword.endswith( "e" ): forms += [ re.escape( keyword[ :-1 ] ) + suffix for suffix in E_SUFFIXES ]
            forms += [ re.escape( keyword ) + keyword[ -1 ] + suffix for suffix in DOUBLE_SUFFIXES ]
    return r"(?<!\w)(?:" + "|".join( forms ) + r")(?!\w)"


def keyword_in_text( keyword, text ):
    """
    Test whether a keyword occurs in text as a whole word or phrase, endings allowed.

    Requires:
        - keyword is a non-empty lower-case string
        - text is a lower-case string

    Ensures:
        - Returns True when keyword_pattern finds a match in text
    """
    return re.search( keyword_pattern( keyword ), text ) is not None


class CategoryClassifier( ABC ):
    """
    Abstract interface for classifying decisions into categories.

    Domain-specific subclasses implement the classification logic
    using sender ID patterns, keyword analysis, and/or LLM inference.

    Requires:
        - Subclass implements classify() and get_categories()

    Ensures:
        - classify() returns ( category_name, confidence ) tuple
        - get_categories() returns dict of all registered categories
    """

    @abstractmethod
    def classify( self, question, sender_id="", context=None ):
        """
        Classify a decision question into a category.

        Requires:
            - question is a non-empty string
            - sender_id is a string (may be empty)

        Ensures:
            - Returns ( category_name, confidence ) tuple
            - category_name is a string from the domain's category set
            - confidence is a float between 0.0 and 1.0
            - Returns ( "general", low_confidence ) if no category matches

        Args:
            question: The decision question text
            sender_id: Sender ID of the requesting agent
            context: Optional additional context dict

        Returns:
            Tuple of ( category_name, confidence )
        """
        ...

    @abstractmethod
    def get_categories( self ):
        """
        Return all registered categories with their metadata.

        Ensures:
            - Returns dict mapping category_name → category_metadata
            - Each category has at least: keywords, cap_level, description

        Returns:
            Dict of category definitions
        """
        ...
