"""An engine that is off embeds nothing when an answer arrives."""
from unittest.mock import MagicMock

from cosa.agents.prediction_engine.prediction_engine import PredictionEngine


def engine_with( enabled ):
    """Return a bare engine whose store and provider are fakes."""
    engine                         = object.__new__( PredictionEngine )
    engine.enabled                 = enabled
    engine._get_embedding_store    = MagicMock()
    engine._get_embedding_provider = MagicMock()
    return engine


def store( engine ):
    """Store one answered yes or no question."""
    result = MagicMock( metadata={ "original_message" : "Deploy now?" }, category="general" )
    engine._store_decision( "n1", result, "yes", "yes_no", { "user_id" : "u1" }, "human" )


def test_an_engine_that_is_off_neither_embeds_nor_opens_the_store():
    engine = engine_with( False )
    store( engine )
    assert engine._get_embedding_store.call_count == 0 and engine._get_embedding_provider.call_count == 0


def test_an_engine_that_is_on_embeds_the_question():
    engine = engine_with( True )
    store( engine )
    engine._get_embedding_provider.return_value.generate_embedding.assert_called_once_with( "Deploy now?", content_type="prose" )
