"""
Write one stable JSON text for a value, so equal values hash equally.

The reuse tools and the answer sheet both hash or compare JSON text, and use this one writer.
"""

import json


def canonical_json( value ):
    """
    Return the canonical JSON text of a value.

    Requires:
        - value is made of dicts, lists, strings, numbers, booleans and None

    Ensures:
        - keys are sorted and no optional whitespace is written
        - non-ASCII characters are kept as they are
    """
    return json.dumps( value, sort_keys=True, separators=( ",", ":" ), ensure_ascii=False )
