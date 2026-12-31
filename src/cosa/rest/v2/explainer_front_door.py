"""The two cards the front door puts up for an explainer request: which kind, and what about."""

import json

from cosa.rest.v2 import explainer_phrases
from lupin_cli.notifications.notification_models import NotificationRequest

CARD_TIMEOUT_SECONDS = 60
SENDER_ID            = "ask.flow@lupin.deepily.ai"
KIND_HEADER          = "kind"
KIND_DESCRIPTIONS    = {
    explainer_phrases.KIND_VIDEO   : "A short animated video, drafted with you by a Claude session",
    explainer_phrases.KIND_PODCAST : "Two hosts explain how it works, from a document",
    explainer_phrases.KIND_NEITHER : "Start nothing",
}


class ExplainerCards:
    """
    Ask one person the two explainer questions on cards, and wait for the answers.

    Requires:
        - confirmer sends a NotificationRequest and returns the response, as notify_user_sync does
        - user_email is the person who spoke

    Ensures:
        - an answer is returned only when the person responded; silence, a timeout and a broken card give None
    """

    def __init__( self, confirmer, user_email ):
        """Keep the sender and the person asked."""
        self.confirmer  = confirmer
        self.user_email = user_email

    def _answer( self, message, response_type, **options ):
        """The person's answer to one card, or None when they did not give one."""
        try:
            response = self.confirmer( NotificationRequest(
                message         = message,
                response_type   = response_type,
                priority        = "high",
                timeout_seconds = CARD_TIMEOUT_SECONDS,
                target_user     = self.user_email,
                sender_id       = SENDER_ID,
                **options
            ) )
        except Exception as error:
            print( f"[v2] explainer card failed, nothing starts: {error}" )
            return None
        if response.status != "responded" or not response.response_value: return None
        return response.response_value.strip()

    def choose( self, question, options ):
        """
        Ask the person to pick one option.

        Ensures:
            - returns the picked label, read from a bare label or from an answers object
            - returns None when there is no answer
        """
        card = { "questions": [ {
            "question"     : question,
            "header"       : KIND_HEADER,
            "multi_select" : False,
            "options"      : [ { "label": label, "description": KIND_DESCRIPTIONS[ label ] } for label in options ]
        } ] }
        answer = self._answer( question, "multiple_choice", response_options=card )
        if answer is None or not answer.startswith( "{" ): return answer
        try:
            return json.loads( answer ).get( "answers", {} ).get( KIND_HEADER )
        except ( json.JSONDecodeError, AttributeError ):
            return None

    def ask_topic( self, question ):
        """
        Ask the person what the video should explain.

        Ensures:
            - returns their words, or None when there is no answer
        """
        return self._answer( question, "open_ended" )
