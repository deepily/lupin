#!/usr/bin/env python3
"""
The one rule for a retrieved case that carries no answer.

The forecaster applies it to its similar past decisions before it counts them.
"""


def is_blank_case( record ):
    """
    True when a retrieved case carries no usable answer and must cast no vote.

    A shadow row (the proxy's own unconfirmed guess) and a deferred row are stored
    with an empty decision_value. Counting one casts a "" verdict in CBR and a "no"
    vote in the yes/no reader.

    Requires:
        - record is a dict that may carry "ratification_state" and "decision_value"

    Ensures:
        - True when ratification_state is "shadow" (any case) or decision_value is
          missing, None or whitespace only
        - False otherwise
    """
    state = ( record.get( "ratification_state" ) or "" ).strip().lower()
    if state == "shadow": return True
    return not ( record.get( "decision_value" ) or "" ).strip()
