"""
PredictionEngine — singleton prediction engine for notification responses.

Thread-safe singleton that generates predictions for all notification response types.
Implements Slice 0 (foundation) + Slice 1 (yes_no CBR majority vote)
+ Slice 1.5 (qualified yes/no with comment retrieval)
+ Slice 2 (multiple_choice exclusive CBR majority vote)
+ Slice 3 (multiple_choice inclusive CBR majority vote)
+ Slice 4 (open_ended two-tier: exact match retrieval + LLM synthesis)
+ Slice 5 (open_ended_batch two-tier: compound answer retrieval + LLM synthesis).

Architecture:
    - Initialized at FastAPI boot via lifespan()
    - Called by notifications.py before WebSocket push (predict hook)
    - Called by notifications.py on response submission (record hook)
    - Uses EmbeddingProvider singleton for vector generation
    - Uses LanceDB via ProxyDecisionEmbeddings pattern for CBR retrieval
    - Writes outcomes to prediction_log table via PredictionLogRepository
"""

import hashlib
import uuid
import json
import time
from threading import Lock
from typing import Any, Callable, Dict, List, Optional
from datetime import datetime, timezone

import cosa.utils.util as cu

from cosa.agents.prediction_engine.config import (
    DEFAULT_ENABLED,
    DEFAULT_DEBUG,
    DEFAULT_CBR_TOP_K,
    DEFAULT_CBR_SIMILARITY_THRESHOLD,
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_RETRIEVAL_METRIC,
    DEFAULT_CALIBRATION_ENABLED,
    DEFAULT_FAILURE_VISIBILITY_ENABLED,
    DEFAULT_THREE_WAY_ENABLED,
    DEFAULT_RECENCY_HALF_LIFE_DAYS,
    DEFAULT_PER_FIELD_MC_ENABLED,
    DEFAULT_TIMEOUT_DEFAULTS_EXCLUDED_ENABLED,
    VALID_RETRIEVAL_METRICS,
    DEFAULT_YES_NO_NO_MARGIN,
    DEFAULT_LANCEDB_TABLE,
    DEFAULT_EMBEDDING_FALLBACK_PORT,
    DEFAULT_OPEN_ENDED_CBR_TOP_K,
    DEFAULT_OPEN_ENDED_CBR_THRESHOLD,
    OPEN_ENDED_SIMILARITY_THRESHOLD,
    DEFAULT_OPEN_ENDED_LLM_SPEC_KEY,
    DEFAULT_HINT_VOTING_ENABLED,
    DEFAULT_HINT_VOTE_MIN_CONFIDENCE_THRESHOLD,
    DEFAULT_HINT_VOTE_APPROVED_WEIGHT,
    DEFAULT_HINT_VOTE_REJECTED_WEIGHT,
    STRATEGY_CBR_MAJORITY,
    STRATEGY_CBR_RETRIEVAL,
    STRATEGY_LLM_SYNTHESIS,
    STRATEGY_COLD_START,
    STRATEGY_ERROR,
    STRATEGY_TEST_OVERRIDE,
    FORECAST_SOURCE_FOUNDATION,
    PREDICTOR_VERSION,
    DEFAULT_LOOKUP_NEITHER_FORECAST_ENABLED,
    DEFAULT_COMPLETE_ACTION_SCORING_ENABLED,
    DEFAULT_COMPLETE_ACTION_WHOLE_CARD_BATCH_ENABLED,
    DEFAULT_CANDIDATE_RETRY_DEDUPE_ENABLED,
    DEFAULT_CANDIDATE_TEMPLATE_CAP_ENABLED,
    DEFAULT_CANDIDATE_TEMPLATE_CAP,
    CANDIDATE_OVERFETCH_FACTOR,
    DEFAULT_CATEGORY_AS_RANKING,
    DEFAULT_CATEGORY_RANK_BOOST,
    DEFAULT_LEXICAL_CANDIDATES_ENABLED,
    DEFAULT_LEXICAL_CANDIDATES_MODE,
    VALID_LEXICAL_CANDIDATES_MODES,
    LEXICAL_POOL_LIMIT,
    DEFAULT_WHOLE_WORD_CLASSIFIER_ENABLED,
    DEFAULT_HINT_VOTE_JUDGED_FROM_LEDGER_ENABLED,
    DEFAULT_MISSING_CASE_REPAIR_ENABLED,
    RESPONSE_TYPE_YES_NO,
    RESPONSE_TYPE_MULTIPLE_CHOICE,
    RESPONSE_TYPE_OPEN_ENDED,
    RESPONSE_TYPE_OPEN_ENDED_BATCH,
)
from cosa.agents.prediction_engine.blank_case import is_blank_case
from cosa.agents.prediction_engine.prediction_result import PredictionResult
from cosa.agents.prediction_engine import evidence_recorder
from cosa.agents.prediction_engine import failure_visibility
from cosa.agents.prediction_engine.candidate_filter import lexical_candidates, rank_with_category, thin_candidates
from cosa.rest.code_identity import get_code_identity
from cosa.rest.db.vector_errors import QueryVectorRefused
from cosa.repo.symindex.candidates.rank_fusion import fuse
from cosa.agents.prediction_engine.notification_category_classifier import NotificationCategoryClassifier
from cosa.agents.prediction_engine.accuracy_comparators import get_comparator
from cosa.utils.notification_utils import extract_qualifier_comment


REASON_NEITHER_MAJORITY = "neither_majority_abstains_until_phase_8"

# The case store's own source words for the endpoint's answer_source_of labels; anything not listed is stored "unknown"
CASE_STORE_SOURCE_OF = { "human": "human", "default": "timeout_default" }


class PredictionEngine:
    """
    Singleton prediction engine for notification responses.

    Requires:
        - EmbeddingProvider initialized (for vector generation)
        - LanceDB available at configured path (for CBR retrieval)
        - PostgreSQL available (for prediction_log writes)

    Ensures:
        - Thread-safe singleton pattern
        - predict() returns PredictionResult for any notification
        - record_outcome() logs prediction + actual to prediction_log
        - Cold start behavior when insufficient data
    """

    _instance = None
    _lock     = Lock()

    def __new__( cls, *args, **kwargs ):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__( cls )
                    cls._instance._initialized = False
        return cls._instance

    def __init__( self, config_mgr=None, debug=False ):
        """
        Initialize the prediction engine (only runs once due to singleton).

        Requires:
            - config_mgr: ConfigurationManager instance (optional, uses defaults)

        Ensures:
            - Classifier, embedding store, and CBR components initialized
            - Engine ready to accept predict() calls
        """
        if self._initialized:
            return
        self._initialized = True

        self.debug = debug

        # Load config
        if config_mgr:
            self.enabled              = config_mgr.get( "prediction engine enabled", default=str( DEFAULT_ENABLED ), return_type="boolean" )
            self.debug                = config_mgr.get( "prediction engine debug", default=str( DEFAULT_DEBUG ), return_type="boolean" ) or debug
            self.cbr_top_k            = config_mgr.get( "prediction engine cbr top k", default=str( DEFAULT_CBR_TOP_K ), return_type="int" )
            self.similarity_threshold = config_mgr.get( "prediction engine cbr similarity threshold", default=str( DEFAULT_CBR_SIMILARITY_THRESHOLD ), return_type="float" )
            self.confidence_threshold = config_mgr.get( "prediction engine confidence threshold", default=str( DEFAULT_CONFIDENCE_THRESHOLD ), return_type="float" )
            self.yes_no_no_margin     = config_mgr.get( "prediction engine yes no no margin", default=str( DEFAULT_YES_NO_NO_MARGIN ), return_type="float" )
            self.retrieval_metric     = config_mgr.get( "prediction engine retrieval metric", default=DEFAULT_RETRIEVAL_METRIC )
            self.calibration_enabled  = config_mgr.get( "prediction engine calibration enabled", default=str( DEFAULT_CALIBRATION_ENABLED ), return_type="boolean" )
            self.failure_visibility_enabled = config_mgr.get( "prediction engine failure visibility enabled", default=str( DEFAULT_FAILURE_VISIBILITY_ENABLED ), return_type="boolean" )
            self.three_way_enabled          = config_mgr.get( "prediction engine three way enabled", default=str( DEFAULT_THREE_WAY_ENABLED ), return_type="boolean" )
            self.recency_half_life_days     = config_mgr.get( "prediction engine recency half life days", default=str( DEFAULT_RECENCY_HALF_LIFE_DAYS ), return_type="float" )
            self.per_field_mc_enabled = config_mgr.get( "prediction engine per field multiple choice enabled", default=str( DEFAULT_PER_FIELD_MC_ENABLED ), return_type="boolean" )
            self.timeout_defaults_excluded_enabled = config_mgr.get( "prediction engine timeout defaults excluded enabled", default=str( DEFAULT_TIMEOUT_DEFAULTS_EXCLUDED_ENABLED ), return_type="boolean" )
            self.lookup_neither_forecast_enabled = config_mgr.get( "prediction engine lookup neither forecast enabled", default=str( DEFAULT_LOOKUP_NEITHER_FORECAST_ENABLED ), return_type="boolean" )
            self.complete_action_scoring_enabled = config_mgr.get( "prediction engine complete action scoring enabled", default=str( DEFAULT_COMPLETE_ACTION_SCORING_ENABLED ), return_type="boolean" )
            self.complete_action_whole_card_batch_enabled = config_mgr.get( "prediction engine complete action whole card batch enabled", default=str( DEFAULT_COMPLETE_ACTION_WHOLE_CARD_BATCH_ENABLED ), return_type="boolean" )
            self.candidate_retry_dedupe_enabled = config_mgr.get( "prediction engine candidate retry dedupe enabled", default=str( DEFAULT_CANDIDATE_RETRY_DEDUPE_ENABLED ), return_type="boolean" )
            self.candidate_template_cap_enabled = config_mgr.get( "prediction engine candidate template cap enabled", default=str( DEFAULT_CANDIDATE_TEMPLATE_CAP_ENABLED ), return_type="boolean" )
            self.candidate_template_cap         = int( config_mgr.get( "prediction engine candidate template cap", default=str( DEFAULT_CANDIDATE_TEMPLATE_CAP ), return_type="int" ) )
            self.category_as_ranking = config_mgr.get( "prediction engine category as ranking", default=str( DEFAULT_CATEGORY_AS_RANKING ), return_type="boolean" )
            self.category_rank_boost = config_mgr.get( "prediction engine category rank boost", default=str( DEFAULT_CATEGORY_RANK_BOOST ), return_type="float" )
            self.lexical_candidates_enabled = config_mgr.get( "prediction engine lexical candidates enabled", default=str( DEFAULT_LEXICAL_CANDIDATES_ENABLED ), return_type="boolean" )
            self.lexical_candidates_mode    = config_mgr.get( "prediction engine lexical candidates mode", default=DEFAULT_LEXICAL_CANDIDATES_MODE )
            self.whole_word_classifier_enabled = config_mgr.get( "prediction engine whole word classifier enabled", default=str( DEFAULT_WHOLE_WORD_CLASSIFIER_ENABLED ), return_type="boolean" )
            self.hint_vote_judged_from_ledger_enabled = config_mgr.get( "prediction engine hint vote judged from ledger enabled", default=str( DEFAULT_HINT_VOTE_JUDGED_FROM_LEDGER_ENABLED ), return_type="boolean" )
            self.missing_case_repair_enabled          = config_mgr.get( "prediction engine missing case repair enabled", default=str( DEFAULT_MISSING_CASE_REPAIR_ENABLED ), return_type="boolean" )
            self.lancedb_table        = config_mgr.get( "prediction engine lancedb table", default=DEFAULT_LANCEDB_TABLE )
            self._server_port         = config_mgr.get( "prediction engine embedding fallback port", default=str( DEFAULT_EMBEDDING_FALLBACK_PORT ), return_type="int" )
            # Open-ended prediction config
            self.open_ended_cbr_top_k      = config_mgr.get( "prediction engine open ended cbr top k", default=str( DEFAULT_OPEN_ENDED_CBR_TOP_K ), return_type="int" )
            self.open_ended_cbr_threshold  = config_mgr.get( "prediction engine open ended cbr threshold", default=str( DEFAULT_OPEN_ENDED_CBR_THRESHOLD ), return_type="float" )
            self.open_ended_match_threshold = config_mgr.get( "prediction engine open ended match threshold", default=str( OPEN_ENDED_SIMILARITY_THRESHOLD ), return_type="float" )
            self._llm_spec_key             = config_mgr.get( "prediction engine open ended llm spec key", default=DEFAULT_OPEN_ENDED_LLM_SPEC_KEY )
            self._synthesis_prompt_path    = config_mgr.get( "prediction engine open ended prompt template", default="/src/conf/prompts/prediction-engine-open-ended-synthesis.txt" )
            # Thumbs vote weights (human-confirmed training signal)
            self.hint_vote_approved_weight = config_mgr.get( "prediction hint vote approved weight", default=str( DEFAULT_HINT_VOTE_APPROVED_WEIGHT ), return_type="float" )
            self.hint_vote_rejected_weight = config_mgr.get( "prediction hint vote rejected weight", default=str( DEFAULT_HINT_VOTE_REJECTED_WEIGHT ), return_type="float" )
            # Vote-control gate, carried IN the hint payload so the client cannot drift from INI
            self.hint_voting_enabled                = config_mgr.get( "prediction hint voting enabled", default=str( DEFAULT_HINT_VOTING_ENABLED ), return_type="boolean" )
            self.hint_vote_min_confidence_threshold = config_mgr.get( "prediction hint vote min confidence threshold", default=str( DEFAULT_HINT_VOTE_MIN_CONFIDENCE_THRESHOLD ), return_type="float" )
        else:
            self.enabled              = DEFAULT_ENABLED
            self.cbr_top_k            = DEFAULT_CBR_TOP_K
            self.similarity_threshold = DEFAULT_CBR_SIMILARITY_THRESHOLD
            self.confidence_threshold = DEFAULT_CONFIDENCE_THRESHOLD
            self.yes_no_no_margin     = DEFAULT_YES_NO_NO_MARGIN
            self.retrieval_metric     = DEFAULT_RETRIEVAL_METRIC
            self.calibration_enabled  = DEFAULT_CALIBRATION_ENABLED
            self.failure_visibility_enabled = DEFAULT_FAILURE_VISIBILITY_ENABLED
            self.three_way_enabled          = DEFAULT_THREE_WAY_ENABLED
            self.recency_half_life_days     = DEFAULT_RECENCY_HALF_LIFE_DAYS
            self.per_field_mc_enabled = DEFAULT_PER_FIELD_MC_ENABLED
            self.timeout_defaults_excluded_enabled = DEFAULT_TIMEOUT_DEFAULTS_EXCLUDED_ENABLED
            self.lookup_neither_forecast_enabled = DEFAULT_LOOKUP_NEITHER_FORECAST_ENABLED
            self.complete_action_scoring_enabled = DEFAULT_COMPLETE_ACTION_SCORING_ENABLED
            self.complete_action_whole_card_batch_enabled = DEFAULT_COMPLETE_ACTION_WHOLE_CARD_BATCH_ENABLED
            self.candidate_retry_dedupe_enabled = DEFAULT_CANDIDATE_RETRY_DEDUPE_ENABLED
            self.candidate_template_cap_enabled = DEFAULT_CANDIDATE_TEMPLATE_CAP_ENABLED
            self.candidate_template_cap         = DEFAULT_CANDIDATE_TEMPLATE_CAP
            self.category_as_ranking = DEFAULT_CATEGORY_AS_RANKING
            self.category_rank_boost = DEFAULT_CATEGORY_RANK_BOOST
            self.lexical_candidates_enabled = DEFAULT_LEXICAL_CANDIDATES_ENABLED
            self.lexical_candidates_mode    = DEFAULT_LEXICAL_CANDIDATES_MODE
            self.whole_word_classifier_enabled = DEFAULT_WHOLE_WORD_CLASSIFIER_ENABLED
            self.hint_vote_judged_from_ledger_enabled = DEFAULT_HINT_VOTE_JUDGED_FROM_LEDGER_ENABLED
            self.missing_case_repair_enabled          = DEFAULT_MISSING_CASE_REPAIR_ENABLED
            self.lancedb_table        = DEFAULT_LANCEDB_TABLE
            self._server_port         = DEFAULT_EMBEDDING_FALLBACK_PORT
            # Open-ended prediction defaults
            self.open_ended_cbr_top_k     = DEFAULT_OPEN_ENDED_CBR_TOP_K
            self.open_ended_cbr_threshold = DEFAULT_OPEN_ENDED_CBR_THRESHOLD
            self.open_ended_match_threshold = OPEN_ENDED_SIMILARITY_THRESHOLD
            self._llm_spec_key            = DEFAULT_OPEN_ENDED_LLM_SPEC_KEY
            self._synthesis_prompt_path   = "/src/conf/prompts/prediction-engine-open-ended-synthesis.txt"
            self.hint_vote_approved_weight = DEFAULT_HINT_VOTE_APPROVED_WEIGHT
            self.hint_vote_rejected_weight = DEFAULT_HINT_VOTE_REJECTED_WEIGHT
            self.hint_voting_enabled                = DEFAULT_HINT_VOTING_ENABLED
            self.hint_vote_min_confidence_threshold = DEFAULT_HINT_VOTE_MIN_CONFIDENCE_THRESHOLD

        if self.retrieval_metric not in VALID_RETRIEVAL_METRICS:
            raise ValueError( f"prediction engine retrieval metric must be one of {VALID_RETRIEVAL_METRICS}, got {self.retrieval_metric!r}" )

        # Checked here because a predictor catches the error thin_candidates would raise, and every ask would abstain.
        if self.candidate_template_cap < 1:
            raise ValueError( f"prediction engine candidate template cap must be at least 1, got {self.candidate_template_cap!r}" )

        if self.lexical_candidates_mode not in VALID_LEXICAL_CANDIDATES_MODES:
            raise ValueError( f"prediction engine lexical candidates mode must be one of {VALID_LEXICAL_CANDIDATES_MODES}, got {self.lexical_candidates_mode!r}" )
        # The word ranking reads every case through find_similar; only the cosine query scans them all (the index is dot-only).
        if self.lexical_candidates_enabled is True and self.retrieval_metric != "cosine":   # a real bool, as ConfigurationManager types it
            raise ValueError( f"prediction engine lexical candidates need the cosine retrieval metric, got {self.retrieval_metric!r}" )

        # Retained for _get_embedding_store. None is legitimate — the store then
        # resolves its own configuration.
        self._config_mgr = config_mgr

        # Initialize classifier
        self.classifier = NotificationCategoryClassifier( debug=self.debug, whole_word=self.whole_word_classifier_enabled is True )

        # Initialize embedding store (lazy — created on first use)
        self._embedding_store    = None
        self.three_way_case_provider = None
        self._embedding_provider = None
        self._llm_client         = None

        if self.debug: print( f"[PredictionEngine] Initialized (enabled={self.enabled}, table={self.lancedb_table})" )

    def _get_embedding_provider( self ):
        """Lazy-load the embedding provider singleton."""
        if self._embedding_provider is None:
            try:
                from cosa.memory.embedding_provider import get_embedding_provider
                self._embedding_provider = get_embedding_provider( debug=self.debug )
            except Exception as e:
                if self.debug: print( f"[PredictionEngine] Failed to load embedding provider: {e}" )
        return self._embedding_provider

    def _get_embedding_store( self ):
        """Lazy-load the decision embedding store."""
        if self._embedding_store is None:
            try:
                from cosa.agents.prediction_engine.proxy_decision_embeddings import ProxyDecisionEmbeddings

                self._embedding_store = ProxyDecisionEmbeddings(
                    table_name    = self.lancedb_table,
                    embedding_dim = 768,
                    debug         = self.debug
                )
            except Exception as e:
                if self.debug: print( f"[PredictionEngine] Failed to load embedding store: {e}" )
        return self._embedding_store

    def predict( self, notification_dict: Dict[str, Any], query_vector: Optional[list] = None ) -> PredictionResult:
        """
        Generate a prediction and stamp what the forecast row stores about how it was made.

        Requires:
            - notification_dict as _predict_core requires
            - query_vector is None, or the ask's embedding already computed (the replay passes the stored one)

        Ensures:
            - returns the PredictionResult _predict_core returns
            - its metadata gains evidence_ids and evidence_scores (the cases this ask retrieved, in
              retrieval order, two lists of one length) and latency_ms (wall time of the prediction)
            - never raises, as _predict_core never raises
        """
        evidence_recorder.begin()
        started = time.monotonic()
        result  = self._predict_core( notification_dict, query_vector )
        ids, scores = evidence_recorder.collect()
        if result.metadata is None: result.metadata = {}
        result.metadata[ "evidence_ids" ]    = ids
        result.metadata[ "evidence_scores" ] = scores
        result.metadata[ "latency_ms" ]      = round( ( time.monotonic() - started ) * 1000.0, 1 )
        return result

    def _predict_core( self, notification_dict: Dict[str, Any], query_vector: Optional[list] = None ) -> PredictionResult:
        """
        Generate a prediction for a notification response.

        Requires:
            - notification_dict contains: message, response_type, sender_id (optional)
            - query_vector is None, or the ask's embedding; None keeps today's path and embeds the message

        Ensures:
            - Returns PredictionResult (cold_start if insufficient data or disabled)
            - Dispatches to type-specific prediction method
            - Classification always runs (for logging even in cold start)
            - Never raises exceptions (graceful degradation)
        """
        message       = notification_dict.get( "message", "" )
        response_type = notification_dict.get( "response_type", "" )
        sender_id     = notification_dict.get( "sender_id", "" )
        owner_user_id = notification_dict.get( "recipient_id" )

        # Classify the notification
        category, class_confidence = self.classifier.classify( message, sender_id=sender_id )

        if self.debug: print( f"[PredictionEngine] predict() type={response_type}, category={category}, conf={class_confidence:.2f}" )

        # If disabled, return cold start with category info
        if not self.enabled:
            return PredictionResult(
                response_type = response_type,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "engine_disabled" }
            )

        # Generate embedding for the message. An open_ended_batch's notification
        # message is a content-free count preamble ("I have N questions for you.")
        # that collides across unrelated batches (bug cdb5a76f) — embed the
        # per-question content key instead, symmetric with the storage key in
        # _store_decision so retrieval and storage speak the same language.
        if response_type == RESPONSE_TYPE_OPEN_ENDED_BATCH:
            retrieval_text = self._batch_question_key( message, notification_dict.get( "response_options" ) )
        else:
            retrieval_text = message

        embedding = query_vector if query_vector is not None else self._generate_embedding( retrieval_text )

        # Dispatch by response type
        try:
            if response_type == RESPONSE_TYPE_YES_NO:
                if self.lookup_neither_forecast_enabled:
                    return self._predict_yes_no( message, category, embedding, owner_user_id=owner_user_id, ask_context=notification_dict )
                return self._predict_yes_no( message, category, embedding, owner_user_id=owner_user_id )

            elif response_type == RESPONSE_TYPE_MULTIPLE_CHOICE:
                options = notification_dict.get( "response_options" )
                return self._predict_multiple_choice( message, category, embedding, options, owner_user_id=owner_user_id )

            elif response_type == RESPONSE_TYPE_OPEN_ENDED:
                return self._predict_open_ended( message, category, embedding, owner_user_id=owner_user_id )

            elif response_type == RESPONSE_TYPE_OPEN_ENDED_BATCH:
                # Pass the content key as the match text so exact-match compares
                # batch content to batch content, and stamp it so _store_decision
                # keys the stored case on the same content (not the preamble).
                result = self._predict_open_ended_batch( retrieval_text, category, embedding, owner_user_id=owner_user_id )
                if result.metadata is not None:
                    result.metadata[ "batch_question_key" ] = retrieval_text
                return result

            # Unknown response type — cold start
            return PredictionResult(
                response_type = response_type,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": f"unsupported_type_{response_type}" }
            )

        except Exception as e:
            if self.debug: print( f"[PredictionEngine] predict() error: {e}" )
            return PredictionResult(
                response_type = response_type,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "prediction_error", "error": str( e ), "error_class": e.__class__.__name__ }
            )

    @staticmethod
    def _personal_vote_filter( owner_user_id ) -> dict:
        """
        The retrieval filters that make a stored case cast a personal vote.

        Requires:
            - owner_user_id is the recipient's user id as a string, or None when the caller cannot name one

        Ensures:
            - always keeps only cases whose answer_source is "human"
            - always filters on an owner, so another account's answer, a proxy's guess, a timed-out
              default, a hint vote and an unknown case cast no vote
            - fails closed: with no recipient named, the owner is "", which no stored case carries,
              so the caller gets no personal cases rather than everyone's
        """
        return { "answer_source": "human", "owner_user_id": "" if owner_user_id is None else str( owner_user_id ) }

    def _find_candidates( self, store, question: str, limit: int, **query ) -> list:
        """
        Fetch the neighbours that may vote, under whichever candidate switches are on.

        Requires:
            - store has find_similar; question is the ask's text; limit is a positive int
            - query holds find_similar's other arguments, category and threshold among them

        Ensures:
            - with every candidate switch off, returns store.find_similar( limit=limit, **query ) untouched
            - with category as ranking on, the category filters nothing; rank_with_category orders the neighbours
            - with lexical candidates on, cases sharing words with question are ranked from every case the filters allow,
              below the cosine threshold too; "fused" merges that ranking with the cosine one, "lexical" replaces it
            - with either thinning switch on, fetches CANDIDATE_OVERFETCH_FACTOR times the limit and returns at most limit
              pairs after thin_candidates, so a place a thinned copy held goes to the next nearest case

        Raises:
            - whatever find_similar raises
        """
        thinning = self.candidate_retry_dedupe_enabled or self.candidate_template_cap_enabled
        fetch    = limit * CANDIDATE_OVERFETCH_FACTOR if thinning else limit
        found    = store.find_similar( limit=fetch, **query )
        if self.category_as_ranking:
            every = store.find_similar( limit=fetch, **{ **query, "category": None } )
            found = rank_with_category( found, every, query[ "category" ], self.category_rank_boost, fetch )
        if self.lexical_candidates_enabled:
            category = None if self.category_as_ranking else query[ "category" ]
            pool     = store.find_similar( limit=LEXICAL_POOL_LIMIT, **{ **query, "category": category, "threshold": 0.0 } )
            words    = lexical_candidates( pool, question, fetch )
            if self.lexical_candidates_mode == "lexical":
                found = words
            else:
                by_id = { pair[ 1 ][ "id" ]: pair for pair in words + found }
                found = [ by_id[ i ] for i in fuse( [ [ r[ "id" ] for _, r in found ], [ r[ "id" ] for _, r in words ] ] )[ :fetch ] ]
        if not thinning: return found
        return thin_candidates(
            found, limit,
            dedupe       = self.candidate_retry_dedupe_enabled,
            template_cap = self.candidate_template_cap if self.candidate_template_cap_enabled else None )

    def _ratified_weight( self, record ) -> float:
        """
        Vote weight a retrieved CBR case adds to its decision_value, by thumbs up/down state.

        The ratification state is the user's human-confirmed training signal.

        Requires:
            - record is a dict that may carry a "ratification_state" key

        Ensures:
            - "approved" → +hint_vote_approved_weight (human-confirmed up-weight, > 1.0)
            - "rejected" → -hint_vote_rejected_weight (negative vote — engine steers away)
            - anything else (pending / not_required / "" / missing) → +1.0 (ordinary case)
        """
        state = ( record.get( "ratification_state" ) or "" ).lower()
        if state == "approved": return  self.hint_vote_approved_weight
        if state == "rejected": return -self.hint_vote_rejected_weight
        return 1.0

    @staticmethod
    def _bounded_consistency( votes: dict, winner ) -> float:
        """
        Majority-vote consistency in [0,1] that tolerates negative (steer-away) votes.

        The classic `winner_votes / total_votes` breaks once rejected cases cast
        negative votes (total can be small, zero, or negative). Normalizing by the
        positive mass keeps the result bounded and meaningful.

        Requires:
            - votes is a {value: signed_weight} dict, winner is a key in votes

        Ensures:
            - returns winner_tally / sum(positive tallies), clamped to [0,1]
            - returns 0.0 when there is no positive mass (everything steered away)
        """
        positive_mass = sum( v for v in votes.values() if v > 0 )
        if positive_mass <= 0: return 0.0
        return max( 0.0, min( 1.0, votes[ winner ] / positive_mass ) )

    @staticmethod
    def _is_rejected_case( record ) -> bool:
        """
        True when the user thumbs-downed this CBR case (ratification_state="rejected").

        A rejected case must never be the answer in the open-ended retrieval tiers.
        The engine steers away from it, as part of the thumbs-vote training signal.
        """
        return ( record.get( "ratification_state" ) or "" ).lower() == "rejected"

    def _select_retrieval_case( self, similar_cases: list, message: str ) -> tuple:
        """
        Ratification-aware case selection for the open-ended retrieval tiers.

        Requires:
            - similar_cases: list of ( similarity_pct, record ), in the retrieval's rank order
            - message: the current question text

        Ensures:
            - Returns ( candidate_cases, exact_case ):
              - candidate_cases: cases allowed to be an answer (rejected cases filtered
                out — steer-away); [] when the user thumbs-downed every case
              - exact_case: the ( similarity_pct, record ) whose question matches message
                (normalized), approved cases preferred over ordinary ones, highest
                similarity first within each tier; None when no non-rejected exact
                match exists
        """
        candidate_cases = [ ( s, r ) for s, r in similar_cases if not self._is_rejected_case( r ) ]

        exact_case = None
        for similarity_pct, record in candidate_cases:
            if record.get( "question", "" ).strip().lower() == message.strip().lower():
                state = ( record.get( "ratification_state" ) or "" ).lower()
                if state == "approved":
                    return ( candidate_cases, ( similarity_pct, record ) )
                if exact_case is None:
                    exact_case = ( similarity_pct, record )

        return ( candidate_cases, exact_case )

    @staticmethod
    def _batch_question_key( message: str, response_options: Any ) -> str:
        """
        Build a content-bearing CBR key for an open_ended_batch from its per-question texts.

        The message is a content-free count preamble ("I have N questions for you."). Every
        N-question batch collides on it, so one could retrieve an unrelated batch's answers
        at similarity 1.0. Keying on each entry's "header: question" text restores identity.

        Requires:
            - message is the notification message (the fallback key)
            - response_options is the dict passed to predict() (may be None)

        Ensures:
            - Returns "header: question" per entry, joined by " | ", when
              response_options carries a non-empty "questions" list
            - Falls back to message when response_options is missing / malformed /
              empty, or when no entry yields any text
        """
        if not isinstance( response_options, dict ):
            return message
        questions = response_options.get( "questions" )
        if not isinstance( questions, list ) or not questions:
            return message

        parts = []
        for q in questions:
            if not isinstance( q, dict ):
                continue
            header   = str( q.get( "header",   "" ) ).strip()
            question = str( q.get( "question", "" ) ).strip()
            if header and question:
                parts.append( f"{header}: {question}" )
            elif question:
                parts.append( question )
            elif header:
                parts.append( header )

        if not parts:
            return message
        return " | ".join( parts )

    def _predict_yes_no( self, message: str, category: str, embedding: Optional[list],
                         owner_user_id: Optional[str] = None, ask_context: Optional[Dict[str, Any]] = None ) -> PredictionResult:
        """
        Predict yes/no response using CBR majority vote with qualifier retrieval.

        Requires:
            - message: The notification message
            - category: Classified category
            - embedding: Message embedding vector (or None)

        Ensures:
            - Retrieves top-k similar past yes/no responses
            - Prior-weighted vote on "yes"/"no" values: "no" wins only when its tally
              beats the yes tally by at least yes_no_no_margin, otherwise "yes"
            - Confidence = max_similarity * consistency
            - Extracts qualifier from highest-similarity winning-side case
            - Returns cold_start if no similar cases found
            - With the lookup neither switch on, the vote is _predict_yes_no_three_way's and may be a neither;
              ask_context is then the notification dict, read for title and sender_id. With it off, ask_context is never read
        """
        if self.lookup_neither_forecast_enabled:
            return self._predict_yes_no_three_way( message, category, embedding, owner_user_id, {} if ask_context is None else ask_context )

        if embedding is None:
            return PredictionResult(
                response_type = RESPONSE_TYPE_YES_NO,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "no_embedding" }
            )

        store = self._get_embedding_store()
        if store is None:
            return PredictionResult(
                response_type = RESPONSE_TYPE_YES_NO,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "no_embedding_store" }
            )

        # Find similar past notifications (filtered by response_type)
        store_error = None
        try:
            similar_cases = self._find_candidates(
                store,
                message,
                query_embedding = embedding,
                category        = category,
                limit           = self.cbr_top_k,
                threshold       = self.similarity_threshold,
                response_type   = RESPONSE_TYPE_YES_NO,
                **self._personal_vote_filter( owner_user_id ),
                metric          = self.retrieval_metric
            )
        except QueryVectorRefused as refusal:
            return PredictionResult(
                response_type = RESPONSE_TYPE_YES_NO,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": f"query_vector_refused: {refusal.reason}" }
            )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] find_similar error: {e}" )
            store_error   = e.__class__.__name__
            similar_cases = []
        evidence_recorder.note( similar_cases )

        # Blank shadow/deferred rows cast no vote (they would otherwise count as "no")
        similar_cases = [ ( sim, record ) for sim, record in similar_cases if not is_blank_case( record ) ]

        if not similar_cases:
            return PredictionResult(
                response_type      = RESPONSE_TYPE_YES_NO,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = 0,
                metadata           = { "reason": self._empty_retrieval_reason( store_error ) }
            )

        # Majority vote — ratification-aware (thumbs up/down training signal):
        # approved cases up-weight their value, rejected cases cast a NEGATIVE vote
        # against their value so the engine actively steers away. See _ratified_weight().
        votes = {}
        max_similarity = 0.0

        for similarity_pct, record in similar_cases:
            decision_value = record.get( "decision_value", "" )
            # The one stance parser: "neither" votes as "neither", and a value it does not
            # recognise has no stance, so the case casts no vote.
            stance, _ = extract_qualifier_comment( decision_value )
            if stance is None: continue
            votes[ stance ] = votes.get( stance, 0.0 ) + self._ratified_weight( record )
            max_similarity = max( max_similarity, similarity_pct / 100.0 )

        if not votes:
            return PredictionResult(
                response_type      = RESPONSE_TYPE_YES_NO,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = len( similar_cases ),
                metadata           = { "reason": "no_recognised_stance" }
            )

        # Winner = highest (most positive) tally; consistency bounded to [0,1] via
        # positive-mass normalization so negative (steer-away) votes can't break it.
        winner = max( votes, key=votes.get )

        # A "neither" majority is counted in the vote but gives no hint: the hint card and its
        # clients know only yes and no. The engine abstains with a named reason until phase 8
        # (the three-way stance) lifts this; the pinned test in test_prediction_engine_stance_vote.py goes then.
        if winner == "neither":
            return PredictionResult(
                response_type      = RESPONSE_TYPE_YES_NO,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = len( similar_cases ),
                metadata           = { "reason": REASON_NEITHER_MAJORITY, "votes": votes }
            )

        # D14 prior: answers are about 79% yes, and a plain majority said "no" far too
        # often (35% right). "no" must beat "yes" by yes_no_no_margin to stand.
        no_suppressed = False
        if winner == "no" and votes[ "no" ] - votes.get( "yes", 0.0 ) < self.yes_no_no_margin:
            winner        = "yes"
            no_suppressed = True

        consistency = self._bounded_consistency( { **votes, "yes": votes.get( "yes", 0.0 ) }, winner )

        # Confidence is the product of max_similarity and consistency
        confidence = max_similarity * consistency

        # Qualifier retrieval from winning-side cases
        winning_qualifier    = None
        qualifier_similarity = 0.0

        for similarity_pct, record in similar_cases:
            decision_value      = record.get( "decision_value", "" )
            stance, qualifier   = extract_qualifier_comment( decision_value )

            if stance == winner:
                if qualifier and similarity_pct > qualifier_similarity:
                    winning_qualifier    = qualifier
                    qualifier_similarity = similarity_pct

        if self.debug:
            print( f"[PredictionEngine] yes_no: votes={votes}, winner={winner}, conf={confidence:.3f}, qualifier={winning_qualifier}" )

        return PredictionResult(
            response_type       = RESPONSE_TYPE_YES_NO,
            category            = category,
            strategy            = STRATEGY_CBR_MAJORITY,
            predicted_value     = winner,
            confidence          = confidence,
            similar_case_count  = len( similar_cases ),
            predicted_qualifier = winning_qualifier,
            metadata            = {
                "votes"                : votes,
                "max_similarity"       : round( max_similarity, 3 ),
                "qualifier_similarity" : round( qualifier_similarity / 100.0, 3 ) if winning_qualifier else None,
                "no_suppressed_by_prior" : no_suppressed,
            }
        )

    def _predict_yes_no_three_way( self, message: str, category: str, embedding: Optional[list],
                                   owner_user_id: Optional[str], ask_context: Dict[str, Any] ) -> PredictionResult:
        """
        Forecast a yes/no ask through the one three-way vote, so a neither can be forecast.

        Requires:
            - ask_context is a dict that may carry title and sender_id
            - the lookup neither switch is on; _predict_yes_no dispatches here

        Ensures:
            - the vote is three_way_stance.three_way_forecast over the owner's answered cases; this method adds none
            - returns the likeliest of yes, no or neither as predicted_value, its probability as confidence, and the
              three probabilities and neighbour ids in metadata
            - no embedding, no owner, or no neighbour gives cold_start with a named reason
            - with no three_way_case_provider set, the cases are read live from the database as of now
            - with one set, it is called as provider( owner_user_id ) and returns ( asked_at, cases ); the vote uses that
              moment and those cases and the database is not read, so a replay is bounded to what was known at each ask
        """
        from cosa.agents.prediction_engine import three_way_shadow, three_way_stance
        from cosa.rest.db.database import get_db
        if embedding is None:
            return PredictionResult( response_type=RESPONSE_TYPE_YES_NO, category=category, strategy=STRATEGY_COLD_START, metadata={ "reason": "no_embedding" } )
        if owner_user_id is None:
            return PredictionResult( response_type=RESPONSE_TYPE_YES_NO, category=category, strategy=STRATEGY_COLD_START, metadata={ "reason": "no_owner" } )
        asked_at = datetime.now( timezone.utc )
        if self.three_way_case_provider is not None: asked_at, cases = self.three_way_case_provider( owner_user_id )
        ask = { "question_embedding": embedding, "asked_at": asked_at, "owner_user_id": owner_user_id,
                "response_type": RESPONSE_TYPE_YES_NO, "category": category, "title": ask_context.get( "title", "" ),
                "message": message, "sender_id": ask_context.get( "sender_id", "" ) }
        if self.three_way_case_provider is None:
            with get_db() as session:
                cases = three_way_shadow.live_cases( session, owner_user_id )
        forecast = three_way_stance.three_way_forecast( ask, cases, self.recency_half_life_days )
        if not forecast[ "neighbour_ids" ]:
            return PredictionResult( response_type=RESPONSE_TYPE_YES_NO, category=category, strategy=STRATEGY_COLD_START, metadata={ "reason": "no_neighbours" } )
        return PredictionResult(
            response_type       = RESPONSE_TYPE_YES_NO,
            category            = category,
            strategy            = STRATEGY_CBR_MAJORITY,
            predicted_value     = forecast[ "value" ],
            confidence          = forecast[ "confidence" ],
            similar_case_count  = len( forecast[ "neighbour_ids" ] ),
            predicted_qualifier = forecast[ "qualifier" ],
            metadata            = { "probabilities": forecast[ "probabilities" ], "neighbour_ids": forecast[ "neighbour_ids" ], "three_way": True },
        )

    @staticmethod
    def _extract_valid_options( options: Any, normalise: bool = False ) -> Optional[Dict[str, Dict]]:
        """
        Extract valid option labels and multi_select flag from the options structure.

        Requires:
            - options: The options parameter from notifications (the current card's or a
              neighbour's own stored row), or None
            - normalise: True only for the per-field predictor

        Ensures:
            - Returns { header: { "labels": set[str], "multi_select": bool } } if parseable
            - Returns None if options is None or unparseable
            - with normalise True the keys are normalised headers, and each entry also carries
              "header" (as written), "by_label" ( { normalised label: [labels as written] } ) and
              "ambiguous", which is True when two headers normalise alike or two labels of the
              field normalise alike, so no mapping through that field is safe; headers that normalise
              alike each keep an entry, the first under the shared key and the rest under keys that add a
              NUL and a number, all of them ambiguous

        Expected input format:
            {"questions": [{"question": "...", "header": "...", "multi_select": bool,
                            "options": [{"label": "Push", "description": "..."}]}]}
        """
        if options is None:
            return None

        try:
            # Handle string input (JSON)
            if isinstance( options, str ):
                import json
                options = json.loads( options )

            questions = options.get( "questions", [] ) if isinstance( options, dict ) else []
            if not questions:
                return None

            result = {}
            for q in questions:
                header       = q.get( "header", q.get( "question", "" ) )
                multi_select = q.get( "multi_select", q.get( "multiSelect", False ) )
                opt_list     = q.get( "options", [] )
                labels       = { opt[ "label" ] for opt in opt_list if isinstance( opt, dict ) and "label" in opt }

                if header and labels:
                    if not normalise:
                        result[ header ] = { "labels": labels, "multi_select": multi_select }
                        continue
                    by_label = {}
                    for label in labels: by_label.setdefault( PredictionEngine._normalise_text( label ), [] ).append( label )
                    key       = PredictionEngine._normalise_text( header )
                    ambiguous = key in result or any( len( names ) > 1 for names in by_label.values() )
                    entry     = { "labels": labels, "multi_select": multi_select, "header": header, "by_label": by_label, "ambiguous": ambiguous }
                    if key in result:
                        # Both headers stay in the result, so neither goes missing from fields; both are ambiguous
                        result[ key ][ "ambiguous" ] = True
                        key = f"{key}\x00{len( result )}"
                    result[ key ] = entry

            return result if result else None

        except ( TypeError, KeyError, ValueError ):
            return None

    @staticmethod
    def _remap_answers_to_question( answers: dict, valid_options: Dict[str, Dict] ) -> dict:
        """
        Re-key a past case's answers under the new question's own headers.

        A past case answered its own headers, which a new question seldom shares.
        Each new header takes the past answer stored under the same header.
        Failing that, it takes the first unclaimed past answer whose labels it offers.

        Requires:
            - answers: { "Past header": "Label" | ["Label", ...] } from one stored case
            - valid_options: { "New header": { "labels": set[str], ... } } (non-empty)

        Ensures:
            - Every key of the result is a key of valid_options
            - A past header is claimed by at most one new header, exact matches first
            - A new header with no usable past answer is absent from the result
            - A list answer keeps only the labels the new header offers; a string answer
              is kept only if the new header offers it
            - Exact-header answers are kept as stored, so option validation still applies
        """
        remapped = {}
        claimed  = set()

        for header in valid_options:
            if header in answers:
                remapped[ header ] = answers[ header ]
                claimed.add( header )

        for header, option_info in valid_options.items():
            if header in remapped: continue
            for past_header, past_answer in answers.items():
                if past_header in claimed: continue
                if isinstance( past_answer, list ):
                    offered = [ item for item in past_answer if item in option_info[ "labels" ] ]
                    if not offered: continue
                    remapped[ header ] = offered
                else:
                    if past_answer not in option_info[ "labels" ]: continue
                    remapped[ header ] = past_answer
                claimed.add( past_header )
                break

        return remapped

    @staticmethod
    def _normalise_text( text: Any ) -> str:
        """
        Fold a header or an option label to the form used to align fields across cards.

        Requires:
            - text is any value; it is read as its string form

        Ensures:
            - returns the text case-folded, with each run of whitespace as one space and
              leading and trailing spaces, periods, colons, semicolons, exclamation and question marks removed
            - two texts that differ only in those ways return the same string
        """
        return " ".join( str( text ).casefold().split() ).strip( " .:;!?" )

    def _neighbour_options( self, case_ids: list ) -> Dict[str, Optional[Dict[str, Dict]]]:
        """
        Read what each neighbouring case's own card offered, in one query.

        Requires:
            - case_ids are the ids of retrieved cases; a case's id is its notification id

        Ensures:
            - one query for all ids; reads only
            - returns { case id: _extract_valid_options( row.response_options, normalise=True ) }
            - a lookup error is not caught here: it reaches _predict_core, which reports reason prediction_error with the error class
            - a case with no notification row, an id that is not a UUID, or options that do not parse maps to None:
              its options are unknown and it casts no option evidence
        """
        import uuid
        parsed = {}
        for case_id in case_ids:
            try:
                parsed[ uuid.UUID( str( case_id ) ) ] = case_id
            except ( ValueError, AttributeError ):
                continue
        found = { case_id: None for case_id in case_ids }
        if not parsed: return found
        from cosa.rest.db.database import get_db
        from cosa.rest.postgres_models import Notification
        with get_db() as session:
            rows = session.query( Notification.id, Notification.response_options ).filter( Notification.id.in_( list( parsed ) ) ).all()
        for row in rows: found[ parsed[ row.id ] ] = self._extract_valid_options( row.response_options, normalise=True )
        return found

    def _predict_multiple_choice_per_field( self, category: str, similar_cases: list, options: Any ) -> PredictionResult:
        """
        Forecast a multiple-choice card one field at a time, abstaining on a field alone.

        Requires:
            - similar_cases is the non-empty list of ( similarity percent, record ) the retrieval returned
            - options is the current card's response_options, and parses

        Ensures:
            - a neighbour speaks to a field only when its own card has a field with the same normalised header,
              its options are known, and neither card's field is ambiguous
            - an option collects votes only from neighbours that offered it, and a pick that neighbour's card did
              not offer is a typed Other, counted apart
            - a single-select field forecasts its most-voted offered label, or abstains with reason other_likely when
              typed Other answers outweigh it; a multi-select field forecasts the labels chosen by at least half of
              the neighbours that offered them (or abstains the same way when half or more of the neighbours typed Other)
            - fields maps every header of the card to { "candidate", "confidence", "cases" } or { "reason" }, with the
              reasons ambiguous_labels, no_aligned_neighbours, no_positive_evidence, no_option_evidence and other_likely
            - predicted_value holds only the answered fields; with none, the result is a cold start with reason
              no_field_candidates, and fields is still set
            - confidence is the best retrieved similarity times the mean of the answered fields' confidences
        """
        current = self._extract_valid_options( options, normalise=True )
        ids     = [ record.get( "id" ) for _, record in similar_cases ]
        offered = self._neighbour_options( ids )
        fields  = {}

        decoded = []
        max_similarity = 0.0
        for similarity_pct, record in similar_cases:
            parsed = self._parse_mc_decision_value( record.get( "decision_value", "" ) )
            if parsed is None: continue
            answers = {}
            for header, value in parsed.get( "answers", {} ).items():
                key = self._normalise_text( header )
                answers[ key ] = None if key in answers else value   # two answers under one normalised header cannot be told apart
            decoded.append( ( record, offered.get( record.get( "id" ) ), answers ) )
            max_similarity = max( max_similarity, similarity_pct / 100.0 )

        for key, field_info in current.items():
            header = field_info[ "header" ]
            if field_info[ "ambiguous" ]:
                fields[ header ] = { "reason": "ambiguous_labels" }
                continue

            votes, offered_mass, mass, other_mass, cases = {}, {}, 0.0, 0.0, 0
            for record, neighbour, answers in decoded:
                if neighbour is None or key not in neighbour or neighbour[ key ][ "ambiguous" ]: continue
                if answers.get( key ) is None: continue
                neighbour_labels = neighbour[ key ][ "by_label" ]
                weight   = self._ratified_weight( record )
                positive = max( weight, 0.0 )
                picks    = answers[ key ] if isinstance( answers[ key ], list ) else [ answers[ key ] ]
                typed    = False
                for pick in picks:
                    name = self._normalise_text( pick )
                    if name in neighbour_labels:
                        if name in field_info[ "by_label" ]: votes[ name ] = votes.get( name, 0.0 ) + weight
                    else:
                        typed = True
                for name in neighbour_labels:
                    if name in field_info[ "by_label" ]: offered_mass[ name ] = offered_mass.get( name, 0.0 ) + positive
                if typed: other_mass += positive
                mass  += positive
                cases += 1

            if cases == 0:
                fields[ header ] = { "reason": "no_aligned_neighbours" }
                continue
            if mass <= 0:
                fields[ header ] = { "reason": "no_positive_evidence" }
                continue
            positive_votes = { name: weight for name, weight in votes.items() if weight > 0 }
            if not positive_votes:
                fields[ header ] = { "reason": "other_likely" if other_mass > 0 else "no_option_evidence" }
                continue

            if field_info[ "multi_select" ]:
                if other_mass / mass >= 0.5:
                    fields[ header ] = { "reason": "other_likely" }
                    continue
                chosen = [ name for name, weight in positive_votes.items() if weight / offered_mass[ name ] >= 0.5 ]
                if not chosen: chosen = [ max( positive_votes, key=lambda name: ( positive_votes[ name ], name ) ) ]
                confidence = sum( min( positive_votes[ name ] / offered_mass[ name ], 1.0 ) for name in chosen ) / len( chosen )
                candidate  = sorted( field_info[ "by_label" ][ name ][ 0 ] for name in chosen )
            else:
                winner = max( positive_votes, key=lambda name: ( positive_votes[ name ], name ) )
                if other_mass > positive_votes[ winner ]:
                    fields[ header ] = { "reason": "other_likely" }
                    continue
                confidence = min( positive_votes[ winner ] / mass, 1.0 )
                candidate  = field_info[ "by_label" ][ winner ][ 0 ]

            fields[ header ] = { "candidate": candidate, "confidence": round( confidence, 3 ), "cases": cases }

        answered = { header: f[ "candidate" ] for header, f in fields.items() if "candidate" in f }
        if not answered:
            return PredictionResult(
                response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = len( similar_cases ),
                metadata           = { "reason": "no_field_candidates" },
                fields             = fields
            )

        confidence = max_similarity * sum( fields[ header ][ "confidence" ] for header in answered ) / len( answered )
        return PredictionResult(
            response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
            category           = category,
            strategy           = STRATEGY_CBR_MAJORITY,
            predicted_value    = { "answers": answered },
            confidence         = confidence,
            similar_case_count = len( similar_cases ),
            metadata           = {
                "per_field"      : True,
                "abstained"      : sorted( header for header in fields if header not in answered ),
                "max_similarity" : round( max_similarity, 3 ),
                "valid_cases"    : len( decoded ),
            },
            fields             = fields
        )

    def _predict_multiple_choice( self, message: str, category: str,
                                     embedding: Optional[list],
                                     options: Any = None,
                                     owner_user_id: Optional[str] = None ) -> PredictionResult:
        """
        Predict multiple choice response using CBR majority vote (single or multi-select).

        Requires:
            - message: The notification message
            - category: Classified category
            - embedding: Message embedding vector (or None)
            - options: Response options structure with valid labels for validation

        Ensures:
            - Retrieves top-k similar past multiple_choice responses (filtered by response_type)
            - Detects single vs multi-select from options structure (fallback to data detection)
            - Single-select: per-header majority vote → string values, validated against options
            - Multi-select: per-header option frequency counting → list values, validated against options
            - Confidence = max_similarity * avg_consistency
            - Returns cold_start if no similar cases found or no valid options after filtering
            - predicted_value is {"answers": {"Header": "Option"}} or {"answers": {"Header": ["A", "B"]}}
        """
        if embedding is None:
            return PredictionResult(
                response_type = RESPONSE_TYPE_MULTIPLE_CHOICE,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "no_embedding" }
            )

        store = self._get_embedding_store()
        if store is None:
            return PredictionResult(
                response_type = RESPONSE_TYPE_MULTIPLE_CHOICE,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "no_embedding_store" }
            )

        # Extract valid options for validation
        valid_options = self._extract_valid_options( options )

        # Find similar past notifications (filtered by response_type)
        store_error = None
        try:
            similar_cases = self._find_candidates(
                store,
                message,
                query_embedding = embedding,
                category        = category,
                limit           = self.cbr_top_k,
                threshold       = self.similarity_threshold,
                response_type   = RESPONSE_TYPE_MULTIPLE_CHOICE,
                **self._personal_vote_filter( owner_user_id ),
                metric          = self.retrieval_metric
            )
        except QueryVectorRefused as refusal:
            return PredictionResult(
                response_type = RESPONSE_TYPE_MULTIPLE_CHOICE,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": f"query_vector_refused: {refusal.reason}" }
            )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] find_similar error (MC): {e}" )
            store_error   = e.__class__.__name__
            similar_cases = []
        evidence_recorder.note( similar_cases )

        if not similar_cases:
            return PredictionResult(
                response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = 0,
                metadata           = { "reason": self._empty_retrieval_reason( store_error ) }
            )

        # Per-field predictor (phase 7): each field of the card is judged from its own offered labels
        if self.per_field_mc_enabled and valid_options:
            return self._predict_multiple_choice_per_field( category, similar_cases, options )

        # Determine multi_select from options structure (fallback to data detection)
        options_multi_select = None
        if valid_options:
            options_multi_select = any( v[ "multi_select" ] for v in valid_options.values() )

        # Per-header vote accumulation (type-aware: single vs multi-select)
        # header_votes: { "Header": { "OptionA": count, "OptionB": count } } — raw integer
        # counts (used by metadata + the valid-option fallback, unchanged).
        # header_votes_weighted: same shape with ratification-WEIGHTED floats (approved
        # up-weight, rejected negative/steer-away) — drives BOTH the single-select winner
        # + consistency and (Stage 3) the multi-select tally.
        # positive_case_mass: sum of positive case weights — the weighted analogue of
        # valid_cases, the multi-select inclusion-threshold denominator.
        header_votes          = {}
        header_votes_weighted = {}
        max_similarity        = 0.0
        valid_cases           = 0
        positive_case_mass    = 0.0
        is_multi_select       = False

        for similarity_pct, record in similar_cases:
            decision_value = record.get( "decision_value", "" )
            parsed         = self._parse_mc_decision_value( decision_value )
            if parsed is None:
                continue

            valid_cases += 1
            max_similarity = max( max_similarity, similarity_pct / 100.0 )

            answers     = parsed.get( "answers", {} )
            if valid_options: answers = self._remap_answers_to_question( answers, valid_options )
            case_weight = self._ratified_weight( record )   # +approved / -rejected / 1.0
            positive_case_mass += max( case_weight, 0.0 )
            for header, option in answers.items():
                if header not in header_votes:
                    header_votes[ header ]          = {}
                    header_votes_weighted[ header ] = {}

                if isinstance( option, list ):
                    # Multi-select: raw count + ratification-WEIGHTED tally (Stage 3 —
                    # consumed by _tally_multi_select_votes below).
                    is_multi_select = True
                    for item in option:
                        header_votes[ header ][ item ]          = header_votes[ header ].get( item, 0 ) + 1
                        header_votes_weighted[ header ][ item ] = header_votes_weighted[ header ].get( item, 0.0 ) + case_weight
                else:
                    # Single-select: raw count + ratification-WEIGHTED tally (consumed below).
                    header_votes[ header ][ option ]          = header_votes[ header ].get( option, 0 ) + 1
                    header_votes_weighted[ header ][ option ] = header_votes_weighted[ header ].get( option, 0.0 ) + case_weight

        if not header_votes or valid_cases == 0:
            return PredictionResult(
                response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = len( similar_cases ),
                metadata           = { "reason": "no_valid_mc_cases" }
            )

        # The new question's own headers are the only ones that may be answered. A header
        # no similar case could speak to has no evidence, so there is nothing to predict.
        if valid_options and any( header not in header_votes for header in valid_options ):
            return PredictionResult(
                response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = len( similar_cases ),
                metadata           = { "reason": "no_evidence_for_question_headers", "valid_cases": valid_cases }
            )

        # Use options structure to determine multi_select when available
        if options_multi_select is not None:
            is_multi_select = options_multi_select

        # Build predicted answers — branch by single vs multi-select
        if is_multi_select:
            # Ratification-aware (Stage 3): weighted votes + positive-mass denominator.
            predicted_answers, avg_consistency = self._tally_multi_select_votes( header_votes_weighted, positive_case_mass )
            if not predicted_answers:
                # Every option in every header was steered away (thumbs-downed) — no
                # positive signal survives, so there is nothing to predict.
                return PredictionResult(
                    response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
                    category           = category,
                    strategy           = STRATEGY_COLD_START,
                    similar_case_count = len( similar_cases ),
                    metadata           = { "reason": "all_multi_select_options_steered_away", "valid_cases": valid_cases }
                )
        else:
            predicted_answers  = {}
            consistency_sum    = 0.0
            header_count       = 0

            for header, weighted_votes in header_votes_weighted.items():
                # Ratification-aware: winner = highest weighted tally; consistency bounded
                # to [0,1] via positive-mass normalization (rejected cases steer away).
                winner      = max( weighted_votes, key=weighted_votes.get )
                consistency = self._bounded_consistency( weighted_votes, winner )
                predicted_answers[ header ] = winner
                consistency_sum += consistency
                header_count    += 1

            avg_consistency = consistency_sum / header_count if header_count > 0 else 0.0

        # Validate predictions against available options
        constrained = False
        if valid_options:
            validated_answers = {}
            for header, prediction in predicted_answers.items():
                valid_labels = valid_options[ header ][ "labels" ]

                if isinstance( prediction, list ):
                    # Multi-select: filter to valid labels only
                    filtered = [ p for p in prediction if p in valid_labels ]
                    if filtered:
                        if set( filtered ) != set( prediction ):
                            constrained = True
                            if self.debug: print( f"[PredictionEngine] MC constrained '{header}': {prediction} → {filtered}" )
                        validated_answers[ header ] = sorted( filtered )
                    else:
                        # No valid options survived — will trigger cold_start below
                        validated_answers[ header ] = []
                else:
                    # Single-select: winner must be a valid label
                    if prediction in valid_labels:
                        validated_answers[ header ] = prediction
                    else:
                        # Fall back to highest-voted valid option
                        constrained = True
                        option_votes = header_votes.get( header, {} )
                        valid_voted  = { opt: count for opt, count in option_votes.items() if opt in valid_labels }
                        if valid_voted:
                            fallback = max( valid_voted, key=valid_voted.get )
                            if self.debug: print( f"[PredictionEngine] MC constrained '{header}': '{prediction}' → '{fallback}'" )
                            validated_answers[ header ] = fallback
                        else:
                            validated_answers[ header ] = None

            predicted_answers = validated_answers

            # Check if any header ended up empty after validation
            has_empty = any(
                ( v is None ) or ( isinstance( v, list ) and len( v ) == 0 )
                for v in predicted_answers.values()
            )
            if has_empty:
                return PredictionResult(
                    response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
                    category           = category,
                    strategy           = STRATEGY_COLD_START,
                    similar_case_count = len( similar_cases ),
                    metadata           = { "reason": "no_valid_options_after_filtering", "valid_cases": valid_cases }
                )

        confidence = max_similarity * avg_consistency

        if self.debug:
            mode = "multi" if is_multi_select else "single"
            extra = " (constrained)" if constrained else ""
            print( f"[PredictionEngine] MC({mode}){extra}: predicted={predicted_answers}, conf={confidence:.3f}, cases={valid_cases}" )

        return PredictionResult(
            response_type      = RESPONSE_TYPE_MULTIPLE_CHOICE,
            category           = category,
            strategy           = STRATEGY_CBR_MAJORITY,
            predicted_value    = { "answers": predicted_answers },
            confidence         = confidence,
            similar_case_count = len( similar_cases ),
            metadata           = {
                "votes"          : { h: dict( v ) for h, v in header_votes.items() },
                "max_similarity" : round( max_similarity, 3 ),
                "valid_cases"    : valid_cases,
                "multi_select"   : is_multi_select,
                "constrained"    : constrained,
            }
        )

    def _tally_multi_select_votes( self, header_option_votes: Dict[str, Dict[str, float]],
                                      positive_case_mass: float ) -> tuple:
        """
        Tally ratification-aware multi-select votes, keeping options at >= 50% of positive mass.

        Approved cases add +approved_weight per selected option, rejected cases a negative
        weight (steer-away), ordinary cases +1.0 (see _ratified_weight()). With no ratified
        cases this reduces to raw counts: all weights 1.0, positive_case_mass == valid_cases.

        Requires:
            - header_option_votes: { "Header": { "OptionA": signed_weight, ... } }
            - positive_case_mass: sum of positive case weights across valid cases (>= 0)

        Ensures:
            - Returns ( predicted_answers, avg_consistency ) tuple
            - predicted_answers: { "Header": ["OptionA", "OptionB"] } (list values)
            - Options included if weighted_vote / positive_case_mass >= 0.5
            - Options with non-positive weighted votes are never selected (steered away)
            - Headers where every option was steered away are omitted entirely —
              predicted_answers may be {} when everything was thumbs-downed
            - Fallback: highest positively-weighted option when none meets the threshold
            - avg_consistency based on mean inclusion rate of selected options, in [0,1]
        """
        predicted_answers = {}
        consistency_sum   = 0.0
        header_count      = 0

        for header, option_votes in header_option_votes.items():
            threshold = positive_case_mass * 0.5
            selected  = [ opt for opt, weight in option_votes.items() if weight > 0 and weight >= threshold ]

            # Fallback: no option meets the threshold — pick the highest positively-weighted
            # option. A header with NO positive option was steered away entirely → omit it.
            if not selected:
                positive_votes = { opt: weight for opt, weight in option_votes.items() if weight > 0 }
                if not positive_votes:
                    continue
                selected = [ max( positive_votes, key=positive_votes.get ) ]

            # Consistency = mean inclusion rate of selected options (clamped: float noise
            # in summed config weights could nudge a vote a hair above the positive mass).
            inclusion_rates = [ min( option_votes[ opt ] / positive_case_mass, 1.0 ) for opt in selected ]
            consistency     = sum( inclusion_rates ) / len( inclusion_rates )

            predicted_answers[ header ] = sorted( selected )
            consistency_sum += consistency
            header_count    += 1

        avg_consistency = consistency_sum / header_count if header_count > 0 else 0.0

        return ( predicted_answers, avg_consistency )

    def _predict_open_ended( self, message: str, category: str, embedding: Optional[list],
                             owner_user_id: Optional[str] = None ) -> PredictionResult:
        """
        Predict open-ended response using two-tier retrieval + LLM synthesis.

        Requires:
            - message: The notification message (question to predict answer for)
            - category: Classified category
            - embedding: Message embedding vector (or None)

        Ensures:
            - Tier 1: Exact normalized question match → STRATEGY_CBR_RETRIEVAL
            - Tier 2: Top K similar cases → LLM synthesis → STRATEGY_LLM_SYNTHESIS
            - Falls back to cold_start if no embedding, store, or similar cases
            - Falls back to retrieval if LLM call fails
        """
        return self._predict_two_tier( message, category, embedding, RESPONSE_TYPE_OPEN_ENDED, "OE", lambda value: value,
                                       owner_user_id=owner_user_id )

    def _predict_two_tier( self, message: str, category: str, embedding: Optional[list],
                           response_type: str, label: str, convert,
                           owner_user_id: Optional[str] = None ) -> PredictionResult:
        """
        Two-tier retrieval then LLM synthesis, shared by the open-ended and batch predictors.

        Requires:
            - message, category and embedding are as for _predict_open_ended
            - response_type is the store's response type to search and to stamp on the result
            - label is the short tag for debug lines ( "OE" or "OEB" )
            - convert maps a stored or synthesized answer text to the predicted value

        Ensures:
            - returns cold_start when there is no embedding, no store, no similar case, or every case was rejected
            - Tier 1: an exact normalized match returns STRATEGY_CBR_RETRIEVAL with the match's similarity as confidence
            - Tier 2: otherwise LLM synthesis returns STRATEGY_LLM_SYNTHESIS, confidence the lower of the top similarity and the model's
            - a failed synthesis returns the top case as STRATEGY_CBR_RETRIEVAL, tier "llm_fallback"
            - every predicted value goes through convert
        """
        if embedding is None:
            return PredictionResult(
                response_type = response_type,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "no_embedding" }
            )

        store = self._get_embedding_store()
        if store is None:
            return PredictionResult(
                response_type = response_type,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": "no_embedding_store" }
            )

        # Retrieve top K similar cases using open-ended-specific thresholds (filtered by response_type)
        store_error = None
        try:
            similar_cases = self._find_candidates(
                store,
                message,
                query_embedding = embedding,
                category        = category,
                limit           = self.open_ended_cbr_top_k,
                threshold       = self.open_ended_cbr_threshold,
                response_type   = response_type,
                **self._personal_vote_filter( owner_user_id ),
                metric          = self.retrieval_metric
            )
        except QueryVectorRefused as refusal:
            return PredictionResult(
                response_type = response_type,
                category      = category,
                strategy      = STRATEGY_COLD_START,
                metadata      = { "reason": f"query_vector_refused: {refusal.reason}" }
            )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] find_similar error ({label}): {e}" )
            store_error   = e.__class__.__name__
            similar_cases = []
        evidence_recorder.note( similar_cases )

        if not similar_cases:
            return PredictionResult(
                response_type      = response_type,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = 0,
                metadata           = { "reason": self._empty_retrieval_reason( store_error ) }
            )

        # Ratification-aware (Stage 3): rejected (thumbs-downed) cases can never BE the
        # answer; approved exact matches are preferred. Rejected cases still reach LLM
        # synthesis as anti-exemplars via user_verdict annotations (_build_synthesis_prompt).
        candidate_cases, exact_case = self._select_retrieval_case( similar_cases, message )

        if not candidate_cases:
            return PredictionResult(
                response_type      = response_type,
                category           = category,
                strategy           = STRATEGY_COLD_START,
                similar_case_count = len( similar_cases ),
                metadata           = { "reason": "all_cases_rejected" }
            )

        max_similarity = max( similarity for similarity, _ in candidate_cases ) / 100.0   # the first need not be the nearest under category ranking
        top_case       = candidate_cases[ 0 ][ 1 ]
        top_question   = top_case.get( "question", "" )

        # Tier 1 — Exact match (normalized; approved-preferred, rejected never)
        if exact_case is not None:
            exact_similarity = exact_case[ 0 ] / 100.0
            exact_question   = exact_case[ 1 ].get( "question", "" )
            decision_value   = exact_case[ 1 ].get( "decision_value", "" )

            if self.debug: print( f"[PredictionEngine] {label} exact match: q='{exact_question[:60]}'" )

            return PredictionResult(
                response_type      = response_type,
                category           = category,
                strategy           = STRATEGY_CBR_RETRIEVAL,
                predicted_value    = convert( decision_value ),
                confidence         = exact_similarity,
                similar_case_count = len( similar_cases ),
                metadata           = {
                    "max_similarity"    : round( exact_similarity, 3 ),
                    "top_case_question" : exact_question[ :100 ],
                    "case_count"        : len( similar_cases ),
                    "tier"              : "exact_match",
                    "original_message"  : message,
                }
            )

        # Tier 2 — LLM synthesis
        try:
            prompt = self._build_synthesis_prompt( message, similar_cases )
            client = self._get_llm_client()
            if client is None:
                raise RuntimeError( "LLM client unavailable" )

            response = client.run( prompt )

            from cosa.agents.prediction_engine.xml_models import OpenEndedSynthesisResponse
            parsed = OpenEndedSynthesisResponse.from_xml( response, root_tag="open_ended_synthesis_response" )

            llm_confidence   = parsed.get_confidence_float()
            final_confidence = min( max_similarity, llm_confidence )

            if self.debug: print( f"[PredictionEngine] {label} LLM synthesis: conf={final_confidence:.3f}" )

            return PredictionResult(
                response_type      = response_type,
                category           = category,
                strategy           = STRATEGY_LLM_SYNTHESIS,
                predicted_value    = convert( parsed.predicted_answer ),
                confidence         = final_confidence,
                similar_case_count = len( similar_cases ),
                metadata           = {
                    "max_similarity"      : round( max_similarity, 3 ),
                    "top_case_question"   : top_question[ :100 ],
                    "case_count"          : len( similar_cases ),
                    "synthesis_reasoning" : parsed.reasoning[ :200 ],
                    "tier"                : "llm_synthesis",
                    "original_message"    : message,
                }
            )

        except Exception as e:
            # Fallback to top case retrieval on LLM failure
            if self.debug: print( f"[PredictionEngine] {label} LLM synthesis failed, falling back to retrieval: {e}" )

            return PredictionResult(
                response_type      = response_type,
                category           = category,
                strategy           = STRATEGY_CBR_RETRIEVAL,
                predicted_value    = convert( top_case.get( "decision_value", "" ) ),
                confidence         = candidate_cases[ 0 ][ 0 ] / 100.0,   # the answering case's own figure
                similar_case_count = len( similar_cases ),
                metadata           = {
                    "max_similarity"    : round( max_similarity, 3 ),
                    "top_case_question" : top_question[ :100 ],
                    "case_count"        : len( similar_cases ),
                    "tier"              : "llm_fallback",
                    "llm_error"         : str( e )[ :200 ],
                    "original_message"  : message,
                }
            )

    def _build_synthesis_prompt( self, message: str, similar_cases: list ) -> str:
        """
        Build the LLM prompt for open-ended answer synthesis.

        Requires:
            - message: Current question text
            - similar_cases: List of ( similarity_pct, record ) tuples from CBR retrieval

        Ensures:
            - Returns a complete prompt string with template + context injected
            - {{PYDANTIC_XML_EXAMPLE}} replaced with XML example from OpenEndedSynthesisResponse
            - Cases formatted as numbered XML blocks
        """
        # Load prompt template
        template_raw = cu.get_file_as_string(
            cu.get_project_root() + self._synthesis_prompt_path
        )

        # Replace {{PYDANTIC_XML_EXAMPLE}} with model example
        from cosa.agents.prediction_engine.xml_models import OpenEndedSynthesisResponse
        xml_example    = OpenEndedSynthesisResponse.get_example_for_template().to_xml()
        xml_with_stop  = xml_example.rstrip() + "</stop>"
        template_ready = template_raw.replace( "{{PYDANTIC_XML_EXAMPLE}}", xml_with_stop )

        # Format cases as numbered XML blocks. Ratified cases carry a user_verdict
        # attribute (Stage 3): "approved" = human-confirmed (weight heavily);
        # "rejected" = explicitly thumbs-downed (anti-exemplar — steer away).
        case_lines = []
        for i, ( similarity_pct, record ) in enumerate( similar_cases, 1 ):
            question       = record.get( "question", "" )
            decision_value = record.get( "decision_value", "" )
            sim_score      = round( similarity_pct / 100.0, 2 )
            state          = ( record.get( "ratification_state" ) or "" ).lower()
            verdict_attr   = f' user_verdict="{state}"' if state in ( "approved", "rejected" ) else ""
            case_lines.append(
                f'<case n="{i}" similarity="{sim_score}"{verdict_attr}>\n'
                f'    <question>{question}</question>\n'
                f'    <response>{decision_value}</response>\n'
                f'</case>'
            )
        formatted_cases = "\n".join( case_lines )

        # Inject runtime context
        prompt = template_ready.format(
            current_question = message,
            case_count       = len( similar_cases ),
            formatted_cases  = formatted_cases,
        )

        return prompt

    def _predict_open_ended_batch( self, message: str, category: str, embedding: Optional[list],
                                   owner_user_id: Optional[str] = None ) -> PredictionResult:
        """
        Predict open_ended_batch response using two-tier retrieval + LLM synthesis.

        Requires:
            - message: The notification message
            - category: Classified category
            - embedding: Message embedding vector (or None)

        Ensures:
            - Same two-tier approach as _predict_open_ended
            - Decision values are JSON-parsed to dicts when possible
            - Returns cold_start if insufficient data
        """
        return self._predict_two_tier( message, category, embedding, RESPONSE_TYPE_OPEN_ENDED_BATCH, "OEB", self._parse_batch_decision_value,
                                       owner_user_id=owner_user_id )

    @staticmethod
    def _parse_batch_decision_value( decision_value: str ) -> Any:
        """
        Parse a batch decision_value string into a dict or return raw string.

        Requires:
            - decision_value: String (possibly JSON with "answers" key)

        Ensures:
            - Returns dict with "answers" key if valid JSON batch format
            - Returns raw string otherwise
        """
        import json
        if not decision_value or not decision_value.strip():
            return decision_value

        try:
            parsed = json.loads( decision_value )
            if isinstance( parsed, dict ) and "answers" in parsed:
                return parsed
        except ( json.JSONDecodeError, TypeError ):
            pass

        return decision_value

    def _get_llm_client( self ):
        """
        Lazy-load the LLM client for open-ended synthesis.

        Ensures:
            - Returns LlmClient instance or None on failure
            - Caches client for reuse
        """
        if self._llm_client is None:
            try:
                from cosa.agents.llm_client_factory import LlmClientFactory
                factory          = LlmClientFactory()
                self._llm_client = factory.get_client( self._llm_spec_key, debug=self.debug )
            except Exception as e:
                if self.debug: print( f"[PredictionEngine] Failed to load LLM client: {e}" )
        return self._llm_client

    @staticmethod
    def _cosine_similarity( vec_a, vec_b ):
        """
        Compute the true cosine similarity between two vectors of any length.

        EmbeddingProvider does not normalise its output, so a bare dot product
        exceeds 1 for non-unit vectors. Divide by both norms instead.

        Requires:
            - vec_a and vec_b are lists/arrays of equal length

        Ensures:
            - Returns a float in [ -1.0, 1.0 ] ( up to rounding )
            - Returns 0.0 when either vector has zero length
        """
        import numpy as np
        a      = np.array( vec_a, dtype=float )
        b      = np.array( vec_b, dtype=float )
        denom  = float( np.linalg.norm( a ) * np.linalg.norm( b ) )
        if denom == 0.0: return 0.0
        return float( max( -1.0, min( 1.0, float( np.dot( a, b ) ) / denom ) ) )

    def _enrich_with_embedding_similarity( self, actual_dict: dict,
                                            prediction_result: 'PredictionResult',
                                            response_type: str ) -> None:
        """
        Compute embedding similarity between predicted and actual text, inject into actual_dict.

        Requires:
            - actual_dict: The normalized actual response dict (mutable)
            - prediction_result: The PredictionResult from predict()
            - response_type: RESPONSE_TYPE_OPEN_ENDED or RESPONSE_TYPE_OPEN_ENDED_BATCH

        Ensures:
            - For open_ended: injects actual_dict["_embedding_similarity"] = float
            - For open_ended_batch: injects actual_dict["_embedding_similarity"] = {"H1": float, ...}
            - Graceful degradation on any failure (no exception propagation)
            - Transient keys (prefixed with _) are stripped before DB write by record_outcome()
        """
        try:
            predicted_value = prediction_result.predicted_value
            if predicted_value is None:
                return

            if response_type == RESPONSE_TYPE_OPEN_ENDED:
                # Single text comparison
                predicted_text = predicted_value if isinstance( predicted_value, str ) else str( predicted_value )
                actual_text    = actual_dict.get( "value", "" )

                if not predicted_text or not actual_text:
                    return

                pred_emb   = self._generate_embedding( predicted_text )
                actual_emb = self._generate_embedding( actual_text )

                if pred_emb is not None and actual_emb is not None:
                    similarity = self._cosine_similarity( pred_emb, actual_emb )
                    actual_dict[ "_embedding_similarity" ] = round( similarity, 4 )

            elif response_type == RESPONSE_TYPE_OPEN_ENDED_BATCH:
                # Per-header text comparison
                pred_answers   = predicted_value.get( "answers", {} ) if isinstance( predicted_value, dict ) else {}
                actual_answers = actual_dict.get( "answers", {} )

                if not pred_answers or not actual_answers:
                    return

                header_sims = {}
                for header in actual_answers:
                    pred_text   = str( pred_answers.get( header, "" ) )
                    actual_text = str( actual_answers.get( header, "" ) )

                    if not pred_text or not actual_text:
                        continue

                    pred_emb   = self._generate_embedding( pred_text )
                    actual_emb = self._generate_embedding( actual_text )

                    if pred_emb is not None and actual_emb is not None:
                        header_sims[ header ] = round( self._cosine_similarity( pred_emb, actual_emb ), 4 )

                if header_sims:
                    actual_dict[ "_embedding_similarity" ] = header_sims

        except Exception as e:
            if self.debug: print( f"[PredictionEngine] _enrich_with_embedding_similarity error: {e}" )

    @staticmethod
    def _parse_mc_decision_value( decision_value: str ) -> Optional[dict]:
        """
        Parse a multiple_choice decision_value string into a dict.

        Requires:
            - decision_value is a string (possibly JSON)

        Ensures:
            - Returns dict with "answers" key if valid JSON with answers
            - Returns None for empty, non-JSON, or invalid formats
        """
        if not decision_value or not decision_value.strip():
            return None

        import json
        try:
            parsed = json.loads( decision_value )
            if isinstance( parsed, dict ) and "answers" in parsed:
                return parsed
            return None
        except ( json.JSONDecodeError, TypeError ):
            return None

    def always_yes_rate( self, recipient_id: str ) -> Optional[Dict[str, Any]]:
        """
        Compute the always-yes label for a yes/no ask, from the recipient's past answers.

        Requires:
            - recipient_id: UUID string of the notification's recipient

        Ensures:
            - returns { yes, n, rate } as PredictionLogRepository.always_yes_counts does, counting answers
              recorded before now
            - returns None when there is no answer with a stance, or on any failure; never raises
        """
        try:
            from cosa.rest.db.database import get_db
            from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository

            with get_db() as session:
                return PredictionLogRepository( session ).always_yes_counts( recipient_id )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] always_yes_rate error: {e}" )
            return None

    def config_version( self ) -> str:
        """
        Name the settings the forecast ran under.

        Ensures:
            - returns the first 12 hex characters of a sha256 over the retrieval, display, retrieval-metric and calibration settings,
              and over the per-field multiple-choice, lookup-neither, complete-action, two candidate, category-ranking,
              lexical and whole-word switches, each only when it is on; a switch's number or mode counts only with it on
            - the same settings give the same string, and a changed setting gives a different one
        """
        settings = { "cbr_top_k": self.cbr_top_k, "similarity_threshold": self.similarity_threshold,
                     "confidence_threshold": self.confidence_threshold, "yes_no_no_margin": self.yes_no_no_margin,
                     "open_ended_cbr_top_k": self.open_ended_cbr_top_k,
                     "open_ended_cbr_threshold": self.open_ended_cbr_threshold,
                     "retrieval_metric": self.retrieval_metric, "calibration_enabled": self.calibration_enabled }
        if self.per_field_mc_enabled: settings[ "per_field_mc_enabled" ] = True   # absent when off, so every earlier version string is unchanged
        if self.lookup_neither_forecast_enabled: settings[ "lookup_neither_forecast_enabled" ] = True
        if self.complete_action_scoring_enabled: settings[ "complete_action_scoring_enabled" ] = True
        if self.complete_action_whole_card_batch_enabled: settings[ "complete_action_whole_card_batch_enabled" ] = True
        if self.candidate_retry_dedupe_enabled: settings[ "candidate_retry_dedupe_enabled" ] = True
        if self.candidate_template_cap_enabled: settings[ "candidate_template_cap" ] = self.candidate_template_cap
        if self.category_as_ranking: settings[ "category_rank_boost" ] = self.category_rank_boost
        if self.lexical_candidates_enabled: settings[ "lexical_candidates_mode" ] = self.lexical_candidates_mode
        if self.whole_word_classifier_enabled: settings[ "whole_word_classifier_enabled" ] = True
        return hashlib.sha256( json.dumps( settings, sort_keys=True ).encode( "utf-8" ) ).hexdigest()[ :12 ]

    def three_way_forecast( self, ask: Dict[str, Any], cases: List[Dict[str, Any]] ) -> Optional[Dict[str, Any]]:
        """
        Forecast yes, no or neither for a yes/no ask with the three-way challenger, in shadow.

        Requires:
            - ask has question_embedding, asked_at and owner_user_id
            - cases are the answered cases visible at the ask, as the replay's visible rows

        Ensures:
            - with the switch off, returns None and reads nothing
            - with it on, returns three_way_stance.three_way_forecast for the ask, using this engine's
              recency half-life
            - never changes the engine, a stored row or the card; record_three_way_shadow calls it on every live yes/no ask
        """
        if not self.three_way_enabled: return None
        from cosa.agents.prediction_engine import three_way_stance
        return three_way_stance.three_way_forecast( ask, cases, self.recency_half_life_days )

    def record_three_way_shadow( self, notification_id: str, notification_dict: Dict[str, Any],
                                 asked_at: Optional[datetime] = None ) -> Optional[Dict[str, Any]]:
        """
        Run the three-way challenger on a live yes/no ask and store its stance on the row.

        Requires:
            - the ask's prediction_log row is written, because the stance is added to it
            - notification_dict has message, response_type, sender_id, recipient_id and title

        Ensures:
            - with the switch off, or for an ask that is not yes/no, returns None and reads nothing
            - otherwise stores { value, qualifier, confidence, probabilities, neighbours } in three_way_shadow and returns it
            - an ask the engine cannot embed stores { status: no_embedding }, and any failure stores
              { status: error, error_class }; neither changes the forecast row's other fields
            - never changes the card, the displayed forecast or any other column
            - never raises
        """
        if not self.three_way_enabled or notification_dict.get( "response_type" ) != RESPONSE_TYPE_YES_NO: return None
        from cosa.agents.prediction_engine import three_way_shadow
        try:
            message   = notification_dict[ "message" ]
            embedding = self._generate_embedding( message )
            if embedding is None:
                stance = three_way_shadow.unavailable( "no_embedding" )
            else:
                category, _ = self.classifier.classify( message, sender_id=notification_dict[ "sender_id" ] )
                ask = { "question_embedding": embedding, "asked_at": asked_at or datetime.now( timezone.utc ),
                        "owner_user_id": notification_dict[ "recipient_id" ], "response_type": RESPONSE_TYPE_YES_NO,
                        "category": category, "title": notification_dict[ "title" ], "message": message,
                        "sender_id": notification_dict[ "sender_id" ] }
                from cosa.rest.db.database import get_db
                with get_db() as session:
                    cases = three_way_shadow.live_cases( session, notification_dict[ "recipient_id" ] )
                stance = three_way_shadow.stance_of( self.three_way_forecast( ask, cases ) )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] three-way shadow error: {e}" )
            stance = three_way_shadow.unavailable( "error", e.__class__.__name__ )
        try:
            from cosa.rest.db.database import get_db
            from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository
            with get_db() as session:
                PredictionLogRepository( session ).set_three_way_shadow( notification_id, stance )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] three-way shadow write error: {e}" )
        return stance

    def _empty_retrieval_reason( self, store_error: Optional[str] ) -> str:
        """
        Name why a retrieval came back empty.

        Requires:
            - store_error is the class name of an exception find_similar raised and the engine swallowed, or None

        Ensures:
            - "store_error: <class>" when failure visibility is on and store_error is not None
            - "no_similar_cases" otherwise, exactly as before
        """
        reason = failure_visibility.LEGACY_NO_SIMILAR_CASES
        if not self.failure_visibility_enabled: return reason
        return failure_visibility.name_failure( reason, store_error )

    def _name_and_log_failure( self, notification_id: str, reason: Optional[str] ) -> Optional[str]:
        """
        Give a stored abstention reason its failure name and log the failure kinds.

        Requires:
            - reason is the reason record_forecast is about to store, or None

        Ensures:
            - with failure visibility off, returns reason unchanged and logs nothing
            - with it on, returns the named reason ("no_embedding" becomes "embedding_missing")
            - logs one [PREDICTION-FAILURE] line when the named reason is embedding_missing or a store_error
        """
        if not self.failure_visibility_enabled: return reason
        named = failure_visibility.name_failure( reason )
        # store_write_failed is logged once, with its exception class, by _record_after_write_failure.
        if failure_visibility.is_failure_reason( named ) and named != failure_visibility.REASON_STORE_WRITE_FAILED:
            failure_visibility.log_failure( notification_id, named )
        return named

    def _record_after_write_failure( self, notification_id: str, notification_dict: Dict[str, Any],
                                     error: Exception, forecast_source: str, display_decision: Optional[str],
                                     asked_at: Optional[datetime], owner_email: Optional[str],
                                     always_yes_rate: Optional[Dict[str, Any]] ) -> bool:
        """
        After a forecast write failed, log it and try once to store a bare row naming the failure.

        Requires:
            - error is the exception the first write raised
            - the other arguments are those record_forecast was given

        Ensures:
            - with failure visibility off, returns False and does nothing
            - a duplicate (IntegrityError: the notification already has its row) is not a failure and returns False
            - otherwise logs one [PREDICTION-FAILURE] line and writes one row: no forecast, strategy error,
              abstention_reason "store_write_failed", no pre-commit hook; returns whether that write succeeded
            - never raises
        """
        if not self.failure_visibility_enabled: return False
        from sqlalchemy.exc import IntegrityError
        if isinstance( error, IntegrityError ): return False
        failure_visibility.log_failure( notification_id, failure_visibility.REASON_STORE_WRITE_FAILED, error.__class__.__name__ )
        return self.record_forecast(
            notification_id, notification_dict, forecast_source=forecast_source, strategy=STRATEGY_ERROR,
            abstention_reason=failure_visibility.REASON_STORE_WRITE_FAILED, display_decision=display_decision,
            asked_at=asked_at, owner_email=owner_email, always_yes_rate=always_yes_rate, _after_write_failure=True )

    def record_forecast( self, notification_id: str, notification_dict: Dict[str, Any],
                         prediction_result: Optional[PredictionResult] = None,
                         forecast_source: str = FORECAST_SOURCE_FOUNDATION,
                         strategy: str = STRATEGY_ERROR, abstention_reason: Optional[str] = None,
                         display_decision: Optional[str] = None, asked_at: Optional[datetime] = None,
                         owner_email: Optional[str] = None, always_yes_rate: Optional[Dict[str, Any]] = None,
                         pre_commit_hook: Optional[Callable[[ Any, Dict[str, Any] ], None]] = None,
                         _after_write_failure: bool = False ) -> bool:
        """
        Write the ask-time forecast row for a notification, before the hint is sent.

        Requires:
            - notification_id: UUID string of the notification
            - notification_dict: the dict predict() was given (message, response_type, sender_id)
            - prediction_result: what predict() returned, or None when no forecast was made
            - strategy, abstention_reason: used only when prediction_result is None
            - display_decision: the card's state (ready, insufficient_evidence, below_threshold or
              unavailable), as the caller decided; the row and the payload carry the same value
            - always_yes_rate: the { yes, n, rate } label shown on a yes/no card, or None
            - pre_commit_hook: None, or a function( session, forecast ) that writes more rows on the
              same session; forecast holds notification_id, predictor_version, forecast, input_cutoff,
              evidence_ids, forecast_ready_at, abstention_reason and forecast_source, as stored

        Ensures:
            - writes exactly one prediction_log row with the ledger columns filled
            - with no hook, nothing else runs and the behaviour is exactly as it was
            - a hook runs after the prediction_log row is added and before the commit, so what it writes
              is committed with the row; if the hook raises, neither is stored and the result is False
            - with a result: its strategy, category, value, confidence, case count, evidence and latency
              are stored, and abstention_reason is the result's metadata reason (None for a forecast)
            - a result whose reason is prediction_error is stored with strategy error and the reason
              "predictor_error: <exception class>"
            - without a result: confidence and case count are 0, predicted_value is None, the strategy
              and abstention_reason are the arguments, and the category is the classifier's, or "unknown"
            - the row carries the code identity, config version and predictor version
            - field_forecasts holds the result's per-field output, or None when it has none
            - returns True when the row was written, and False on any failure (a hook's included) or when
              the notification already has a row; never raises
            - with failure visibility on: "no_embedding" is stored as "embedding_missing", a
              swallowed store error as "store_error: <class>", each with one [PREDICTION-FAILURE] log line;
              a failed write is logged and followed by one bare retry row with reason "store_write_failed"
              (_after_write_failure marks that retry, so a second failure does not retry again)
        """
        try:
            message = notification_dict.get( "message", "" )
            meta    = ( prediction_result.metadata if prediction_result is not None else None ) or {}

            if prediction_result is not None:
                response_type = prediction_result.response_type
                category      = prediction_result.category
                predicted     = prediction_result._wrap_predicted_value()
                confidence    = prediction_result.confidence
                count         = prediction_result.similar_case_count
                strategy      = prediction_result.strategy
                reason        = meta.get( "reason" ) if abstention_reason is None else abstention_reason
                if meta.get( "reason" ) == "prediction_error" and abstention_reason is None:
                    # predict() never raises; it reports a failure this way, so name the class here.
                    strategy = STRATEGY_ERROR
                    reason   = f"predictor_error: {meta.get( 'error_class' )}"
            else:
                response_type = notification_dict.get( "response_type", "" )
                try:
                    category, _ = self.classifier.classify( message, sender_id=notification_dict.get( "sender_id", "" ) )
                except Exception:
                    category = "unknown"
                predicted  = None
                confidence = 0.0
                count      = 0
                reason     = abstention_reason

            reason = self._name_and_log_failure( notification_id, reason )

            now    = datetime.now( timezone.utc )
            ledger = {
                "asked_at"           : asked_at or now,
                "forecast_ready_at"  : now,
                "forecast_source"    : forecast_source,
                "predictor_version"  : PREDICTOR_VERSION,
                "config_version"     : self.config_version(),
                "owner_email"        : owner_email,
                "evidence_ids"       : meta.get( "evidence_ids" ),
                "evidence_scores"    : meta.get( "evidence_scores" ),
                "abstention_reason"  : reason,
                "latency_ms"         : meta.get( "latency_ms" ),
                "display_decision"   : display_decision,
                "original_message"   : message,
                "batch_question_key" : meta.get( "batch_question_key" ),
                "code_identity"      : get_code_identity(),
                "always_yes_rate"    : always_yes_rate,
                "field_forecasts"    : prediction_result.fields if prediction_result is not None else None,
            }

            from cosa.rest.db.database import get_db
            from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository

            with get_db() as session:
                PredictionLogRepository( session ).log_prediction(
                    notification_id       = notification_id,
                    response_type         = response_type,
                    category              = category,
                    predicted_value       = predicted,
                    prediction_confidence = confidence,
                    prediction_strategy   = strategy,
                    similar_case_count    = count,
                    sender_id             = notification_dict.get( "sender_id" ),
                    ledger                = ledger,
                )
                if pre_commit_hook is not None:
                    pre_commit_hook( session, {
                        "notification_id"   : notification_id,
                        "predictor_version" : ledger[ "predictor_version" ],
                        "forecast"          : predicted,
                        "input_cutoff"      : ledger[ "asked_at" ],
                        "evidence_ids"      : ledger[ "evidence_ids" ],
                        "forecast_ready_at" : ledger[ "forecast_ready_at" ],
                        "abstention_reason" : ledger[ "abstention_reason" ],
                        "forecast_source"   : forecast_source,
                    } )
                session.commit()
            return True

        except Exception as e:
            if self.debug: print( f"[PredictionEngine] record_forecast error: {e}" )
            if _after_write_failure: return False
            return self._record_after_write_failure( notification_id, notification_dict, e, forecast_source,
                                                     display_decision, asked_at, owner_email, always_yes_rate )

    @staticmethod
    def _result_from_row( row ) -> PredictionResult:
        """
        Rebuild the PredictionResult a forecast row was written from.

        Requires:
            - row is a prediction_log row written by record_forecast

        Ensures:
            - strategy, category, response_type, confidence and case count come from their columns
            - predicted_value and predicted_qualifier are un-wrapped from the stored predicted_value
              (a { "value": x } wrapper gives x; any other dict is kept; a "qualifier" key becomes the qualifier)
            - fields is the stored field_forecasts (None for a row the per-field predictor did not write)
            - metadata carries original_message, batch_question_key, evidence_ids and evidence_scores
        """
        stored    = dict( row.predicted_value ) if row.predicted_value is not None else None
        qualifier = stored.pop( "qualifier", None ) if stored is not None else None
        if stored is not None and set( stored ) == { "value" }: stored = stored[ "value" ]
        return PredictionResult(
            response_type       = row.response_type,
            category            = row.category,
            strategy            = row.prediction_strategy,
            predicted_value     = stored,
            confidence          = row.prediction_confidence,
            similar_case_count  = row.similar_case_count,
            predicted_qualifier = qualifier,
            fields              = row.field_forecasts,
            metadata            = {
                "original_message"   : row.original_message,
                "batch_question_key" : row.batch_question_key,
                "evidence_ids"       : row.evidence_ids,
                "evidence_scores"    : row.evidence_scores,
            }
        )

    def record_outcome_from_ledger( self, notification_id: str, actual_value: Any,
                                    answered_by: Optional[Dict[str, Any]] = None,
                                    response_options: Optional[Dict[str, Any]] = None,
                                    answer_source: Optional[str] = None ) -> bool:
        """
        Attach an answer to the forecast row stored at ask time, with no help from memory.

        Requires:
            - notification_id: UUID string of the notification
            - actual_value, answered_by, response_options, answer_source: as record_outcome takes them

        Ensures:
            - looks the forecast up with PredictionLogRepository.get_by_notification_id and rebuilds
              what record_outcome needs from the row, so a restart between ask and answer loses nothing
            - a forecast row runs record_outcome, which attaches the answer once and stores the case
            - a test_override row gets the answer attached with no accuracy figure and stores no case,
              because an injected hint is not a prediction
            - returns True when a row was found and handled, False when the notification has no row
            - never raises
        """
        try:
            from cosa.rest.db.database import get_db
            from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository, OutcomeAlreadyRecorded

            override = False
            with get_db() as session:
                repo   = PredictionLogRepository( session )
                row    = repo.get_by_notification_id( notification_id )
                result = self._result_from_row( row ) if row is not None else None
                override = result is not None and result.strategy == STRATEGY_TEST_OVERRIDE

                if override:
                    actual = actual_value if isinstance( actual_value, dict ) else { "value": str( actual_value ) }
                    try:
                        repo.update_outcome( notification_id, actual, None, None )
                        session.commit()
                    except OutcomeAlreadyRecorded:
                        pass

            if result is None: return False
            if not override:
                self.record_outcome( notification_id, result, actual_value, result.response_type, answered_by, response_options, answer_source )
            return True

        except Exception as e:
            if self.debug: print( f"[PredictionEngine] record_outcome_from_ledger error: {e}" )
            return False

    def record_outcome( self, notification_id: str, prediction_result: PredictionResult,
                        actual_value: Any, response_type: str, answered_by: Optional[Dict[str, Any]] = None,
                        response_options: Optional[Dict[str, Any]] = None,
                        answer_source: Optional[str] = None ) -> None:
        """
        Record the prediction outcome on the notification's prediction_log row.

        Requires:
            - notification_id: UUID string of the notification
            - prediction_result: The PredictionResult from predict()
            - actual_value: The actual response from the user
            - response_type: The response type string
            - answered_by: the server's { user_id, account_email, method } for the answer, or None
            - response_options: the notification's stored schema, or None for a card that has none
            - answer_source: the endpoint's answer_source_of label ("human", "default", "not_operator" or "unattributed"), or None when the caller cannot say

        Ensures:
            - A multiple-choice answer is scored field by field by that schema
            - Attaches the outcome to the forecast row written at ask time, once; a second call changes nothing
            - When the notification has no forecast row, writes the row and the outcome together
            - Stores embedding in LanceDB for future CBR retrieval
            - Accuracy comparison computed and logged
            - Never raises exceptions (graceful degradation)
        """
        try:
            # Normalize actual_value to dict
            if isinstance( actual_value, str ):
                actual_dict = { "value": actual_value }
            elif isinstance( actual_value, dict ):
                actual_dict = actual_value
            else:
                actual_dict = { "value": str( actual_value ) }

            # MC and batch answers reach the router as a JSON string, so the wrap above leaves
            # them under "value" and the comparators find no "answers" key (row 4e8b56e0).
            if response_type in ( RESPONSE_TYPE_MULTIPLE_CHOICE, RESPONSE_TYPE_OPEN_ENDED_BATCH ):
                decoded = self._parse_mc_decision_value( actual_dict[ "value" ] ) if isinstance( actual_dict.get( "value" ), str ) else None
                if decoded is not None: actual_dict = decoded

            # Enrich open-ended types with embedding similarity (injects transient _embedding_similarity key)
            if response_type in ( RESPONSE_TYPE_OPEN_ENDED, RESPONSE_TYPE_OPEN_ENDED_BATCH ):
                self._enrich_with_embedding_similarity( actual_dict, prediction_result, response_type )

            # Compare prediction against actual (a multiple-choice card is scored by its stored schema)
            scoring    = { "complete_action": True } if self.complete_action_scoring_enabled else {}   # passed only when on, so the switch-off call is exactly as before
            if self.complete_action_whole_card_batch_enabled: scoring[ "whole_card_batch" ] = True
            comparator = get_comparator( response_type, open_ended_threshold=self.open_ended_match_threshold, response_options=response_options, per_field=self.per_field_mc_enabled, **scoring )
            predicted_dict = prediction_result._wrap_predicted_value()
            accuracy_match, accuracy_detail = comparator( predicted_dict, actual_dict )

            # Strip transient keys (prefixed with _) before DB write
            db_actual = { k: v for k, v in actual_dict.items() if not k.startswith( "_" ) }

            # Write to prediction_log
            from cosa.rest.db.database import get_db
            from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository, OutcomeAlreadyRecorded

            with get_db() as session:
                repo = PredictionLogRepository( session )

                # The forecast row was written at ask time; attach the answer to it.
                try:
                    stored = repo.update_outcome(
                        notification_id = notification_id,
                        actual_value    = db_actual,
                        accuracy_match  = accuracy_match,
                        accuracy_detail = accuracy_detail
                    )
                except OutcomeAlreadyRecorded:
                    # A duplicate callback: the first answer stands, and it already wrote its case.
                    if self.debug: print( f"[PredictionEngine] record_outcome: outcome already recorded for {notification_id}" )
                    if self.missing_case_repair_enabled:
                        self._repair_missing_case( repo, notification_id, prediction_result, actual_value, db_actual, response_type, answered_by, answer_source )
                    return

                if stored is None:
                    # No forecast row: the ask predates the ledger, so write the pair the old way.
                    repo.log_prediction(
                        notification_id       = notification_id,
                        response_type         = prediction_result.response_type,
                        category              = prediction_result.category,
                        predicted_value       = predicted_dict,
                        prediction_confidence = prediction_result.confidence,
                        prediction_strategy   = prediction_result.strategy,
                        similar_case_count    = prediction_result.similar_case_count,
                        sender_id             = None,  # Filled by caller if needed
                    )
                    repo.update_outcome(
                        notification_id = notification_id,
                        actual_value    = db_actual,
                        accuracy_match  = accuracy_match,
                        accuracy_detail = accuracy_detail
                    )

                session.commit()

            # Store in LanceDB for future CBR retrieval
            self._store_decision( notification_id, prediction_result, actual_value, response_type, answered_by, answer_source )

            if self.debug:
                print( f"[PredictionEngine] Recorded outcome: id={notification_id}, match={accuracy_match}" )

        except Exception as e:
            if self.debug: print( f"[PredictionEngine] record_outcome error: {e}" )

    def _repair_missing_case( self, repo, notification_id: str, prediction_result: PredictionResult, actual_value: Any,
                              db_actual: Dict[str, Any], response_type: str, answered_by: Optional[Dict[str, Any]],
                              answer_source: Optional[str] ) -> None:
        """
        Write the case of an answer that was scored but never stored.

        Requires:
            - repo is the forecast-row repository of the open session
            - db_actual is the repeated answer in the form update_outcome stores it
            - the other arguments are those of record_outcome for this repeat

        Ensures:
            - writes the case, as _store_decision does, only when the row holds this same answer and the store has no
              case under notification_id
            - a different answer, a missing row or no store writes nothing: the first answer stands
            - the row does not keep who answered, so the case carries this repeat's answered_by and answer_source
        """
        row = repo.get_by_notification_id( notification_id )
        if row is None or row.actual_value != db_actual: return
        store = self._get_embedding_store()
        if store is None or store.exists( notification_id ): return
        self._store_decision( notification_id, prediction_result, actual_value, response_type, answered_by, answer_source )

    def _judged_forecast( self, notification_id: str ) -> Optional[tuple]:
        """
        Read the forecast a thumbs vote was cast on.

        Requires:
            - notification_id is the voted notification's id, which a client may send in any form

        Ensures:
            - returns ( predicted_value, category, response_type ) from the ask's forecast row
            - returns None when the id is not a UUID, there is no row, or the row holds no predicted value

        Raises:
            - whatever the database raises, so a vote is never stored against an unread forecast
        """
        try:
            uuid.UUID( str( notification_id ) )
        except ValueError:
            return None
        from cosa.rest.db.database import get_db
        from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository
        with get_db() as session:
            row = PredictionLogRepository( session ).get_by_notification_id( str( notification_id ) )
            judged = None if row is None or row.predicted_value is None else ( row.predicted_value, row.category, row.response_type )
        return judged

    def _store_decision( self, notification_id: str, prediction_result: PredictionResult,
                         actual_value: Any, response_type: str,
                         answered_by: Optional[Dict[str, Any]] = None,
                         answer_source: Optional[str] = None ) -> None:
        """
        Store the actual response in LanceDB for future CBR retrieval.

        Requires:
            - answered_by is the response route's { user_id, ... } dict, or None
            - answer_source is the endpoint's answer_source_of label, or None when the caller cannot say

        Ensures:
            - stores nothing and embeds nothing when the engine is off
            - owner is answered_by["user_id"]
            - the stored source follows answer_source, not the presence of an owner: "human" stays "human", "default" is stored
              as "timeout_default", and "not_operator", "unattributed" and None are stored as "unknown",
              so an API-key answer, a default or a caller that cannot say who answered casts no personal vote
            - Generates embedding for the original question
            - Stores decision_value as the actual response
            - Uses response_type-specific formatting
        """
        if not self.enabled: return

        try:
            store    = self._get_embedding_store()
            provider = self._get_embedding_provider()
            if store is None or provider is None:
                return

            # Extract the storage key from metadata. For an open_ended_batch prefer
            # the content-bearing batch_question_key over the count-preamble
            # original_message — storing the preamble is what let unrelated batches
            # collide at similarity 1.0 (bug cdb5a76f). Retrieval embeds the same key.
            meta    = prediction_result.metadata or {}
            message = meta.get( "batch_question_key" ) or meta.get( "original_message", "" )
            if not message:
                return  # Can't store without the original message

            embedding = provider.generate_embedding( message, content_type="prose" )
            owner     = ( answered_by or { } ).get( "user_id" )

            # Format decision_value based on response type
            import json
            if isinstance( actual_value, str ):
                # MC responses arrive as JSON strings from the browser (e.g., '{"answers":{"Commit":"Commit only"}}')
                # Try to parse and extract structured answers before falling back to _other wrapping
                if response_type == RESPONSE_TYPE_MULTIPLE_CHOICE:
                    try:
                        parsed = json.loads( actual_value )
                        if isinstance( parsed, dict ) and "answers" in parsed:
                            decision_value = json.dumps( { "answers": parsed[ "answers" ] } )
                        else:
                            decision_value = json.dumps( { "answers": { "_other": actual_value } } )
                    except ( json.JSONDecodeError, TypeError ):
                        decision_value = json.dumps( { "answers": { "_other": actual_value } } )
                else:
                    decision_value = actual_value
            elif isinstance( actual_value, dict ):
                answers = actual_value.get( "answers" )
                if answers:
                    decision_value = json.dumps( { "answers": answers } )
                else:
                    value = actual_value.get( "value", "" )
                    if value:
                        decision_value = str( value )
                    else:
                        decision_value = str( actual_value )
            else:
                decision_value = str( actual_value )

            store.add_decision(
                id                 = notification_id,
                question           = message,
                category           = prediction_result.category,
                decision_value     = decision_value,
                ratification_state = "not_required",
                question_embedding = embedding,
                created_at         = datetime.now( timezone.utc ).isoformat(),
                data_origin        = "organic",
                response_type      = response_type,
                owner_user_id      = owner,
                answer_source      = CASE_STORE_SOURCE_OF.get( answer_source, "unknown" )
            )

        except Exception as e:
            if self.debug: print( f"[PredictionEngine] _store_decision error: {e}" )
            if self.failure_visibility_enabled:
                failure_visibility.log_failure( notification_id, failure_visibility.REASON_STORE_WRITE_FAILED, e.__class__.__name__ )

    @staticmethod
    def _decision_value_from_predicted( predicted_value ) -> str:
        """
        Serialize a hint's predicted_value to the CBR decision_value string format.

        Ensures:
            - dict with "answers" → json.dumps({"answers": ...}) (MC / batch shape)
            - dict with "value"   → str(value) (yes_no envelope shape)
            - other dict          → json.dumps(dict)
            - non-dict            → str(predicted_value) (yes/no/open-ended scalar)
        """
        import json
        if isinstance( predicted_value, dict ):
            answers = predicted_value.get( "answers" )
            if answers is not None:
                return json.dumps( { "answers": answers } )
            value = predicted_value.get( "value" )
            return str( value ) if value is not None else json.dumps( predicted_value )
        return str( predicted_value )

    def record_hint_vote( self, notification_id, question, predicted_value, category, response_type, vote ):
        """
        Record a user thumbs up/down on a prediction hint as a human-confirmed CBR case.

        Up sets ratification_state="approved" (reinforces that answer in retrieval).
        Down sets "rejected" (the tally casts a negative vote, so the engine steers away).
        The case key comes from the notification id, so a re-vote flips state in place.

        Requires:
            - notification_id, question non-empty; vote in {"up","down"}
            - predicted_value is the hint's predicted value (str or {"answers": {...}})

        Ensures:
            - writes/updates exactly one organic case; returns
              {case_id, ratification_state, updated}
            - a first vote inserts the case through the add_decision path
            - with the judged-from-ledger switch on, a first vote's value, category and response type come from the
              ask's forecast row; the client's stand only when _judged_forecast finds none

        Raises:
            - ValueError if vote is not "up"/"down"
            - RuntimeError if the embedding store/provider is unavailable
        """
        if vote not in ( "up", "down" ):
            raise ValueError( f"vote must be 'up' or 'down', got {vote!r}" )

        store    = self._get_embedding_store()
        provider = self._get_embedding_provider()
        if store is None or provider is None:
            raise RuntimeError( "embedding store/provider unavailable — cannot record hint vote" )

        ratification_state = "approved" if vote == "up" else "rejected"
        case_id            = f"hintvote-{notification_id}"

        # Re-vote: flip the existing case's state in place (idempotent). First vote: insert.
        #
        # This is a CHECK-THEN-ACT: exists() → (update | add). Now that callers
        # offload record_hint_vote via asyncio.to_thread, two concurrent votes
        # could both see exists()==False and both insert → a duplicate/clobbered
        # case. Hold the store's shared re-entrant write-lock ACROSS the whole
        # exists()→write compound to make it atomic; the nested
        # update_ratification_state/add_decision re-acquire the same RLock cleanly.
        with store._write_lock:
            if store.exists( case_id ):
                store.update_ratification_state( case_id, ratification_state )
                return { "case_id": case_id, "ratification_state": ratification_state, "updated": True }

            judged = self._judged_forecast( notification_id ) if self.hint_vote_judged_from_ledger_enabled else None
            if judged is not None: predicted_value, category, response_type = judged
            decision_value = self._decision_value_from_predicted( predicted_value )
            embedding      = provider.generate_embedding( question, content_type="prose" )
            store.add_decision(
                id                 = case_id,
                question           = question,
                category           = category or "general",
                decision_value     = decision_value,
                ratification_state = ratification_state,
                question_embedding = embedding,
                created_at         = datetime.now( timezone.utc ).isoformat(),
                data_origin        = "organic",
                response_type      = response_type or "",
                owner_user_id      = None,
                answer_source      = "hint_vote"
            )
            return { "case_id": case_id, "ratification_state": ratification_state, "updated": False }

    def get_accuracy_summary( self, window_days: int = 30, category: Optional[str] = None,
                              response_type: Optional[str] = None ) -> Dict[str, Any]:
        """
        Get accuracy statistics from the prediction_log table.

        Requires:
            - window_days: Number of days to look back

        Ensures:
            - Returns dict with accuracy metrics
            - Safe to call even if no predictions exist
            - A database failure returns accuracy_rate None and status "error", never a zero rate
        """
        try:
            from cosa.rest.db.database import get_db
            from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository

            with get_db() as session:
                repo = PredictionLogRepository( session )
                return repo.get_accuracy_summary(
                    window_days   = window_days,
                    category      = category,
                    response_type = response_type
                )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] get_accuracy_summary error: {e}" )
            return {
                "window_days"       : window_days,
                "total_predictions" : 0,
                "total_responded"   : 0,
                "accuracy_rate"     : None,
                "status"            : "error",
                "error"             : str( e )
            }

    def _generate_embedding( self, text: str ) -> Optional[list]:
        """
        Generate embedding vector for a text string.

        Tries local EmbeddingProvider first (works inside the server process).
        Falls back to an HTTP call to /api/embeddings/generate, which works from any
        external process without loading a second GPU model.

        Requires:
            - text is a non-empty string

        Ensures:
            - Returns list of floats (768-dim) or None on failure
            - Tries local provider first, then HTTP fallback
        """
        if not text or not text.strip():
            return None

        # Strategy 1: Local EmbeddingProvider (in-process GPU)
        provider = self._get_embedding_provider()
        if provider is not None:
            try:
                embedding = provider.generate_embedding( text, content_type="prose" )
                if embedding is not None:
                    return embedding
            except Exception as e:
                if self.debug: print( f"[PredictionEngine] Local embedding failed, trying HTTP fallback: {e}" )

        # Strategy 2: HTTP fallback to server's embedding endpoint
        if self.debug: print( "[PredictionEngine] Using HTTP embedding fallback" )
        return self._generate_embedding_via_http( text )

    def _generate_embedding_via_http( self, text: str ) -> Optional[list]:
        """
        Generate embedding via HTTP call to the FastAPI embeddings endpoint.

        Used as fallback when local GPU loading fails (e.g., CUDA OOM from
        external process while server already occupies the GPU).

        Requires:
            - text is a non-empty string
            - FastAPI server running on self._server_port
            - API key file exists at src/conf/keys/notification-api-claude-code-dev

        Ensures:
            - Returns list of floats (768-dim) or None on failure
            - Uses X-API-Key auth (require_api_key_or_jwt on embeddings endpoint)
        """
        import requests

        api_key = cu.get_api_key( "notification-api-claude-code-dev" )
        if not api_key:
            if self.debug: print( "[PredictionEngine] HTTP fallback: no API key found" )
            return None

        try:
            response = requests.post(
                f"http://localhost:{self._server_port}/api/embeddings/generate",
                json    = { "text": text, "content_type": "prose" },
                headers = { "X-API-Key": api_key },
                timeout = _EMBEDDING_HTTP_FALLBACK_TIMEOUT_SECONDS
            )
            if response.status_code == 200:
                return response.json()[ "embedding" ]
            else:
                if self.debug: print( f"[PredictionEngine] HTTP fallback returned {response.status_code}: {response.text}" )
        except Exception as e:
            if self.debug: print( f"[PredictionEngine] HTTP embedding fallback failed: {e}" )

        return None

    @classmethod
    def reset( cls ):
        """
        Reset the singleton instance (for testing only).

        Ensures:
            - Next call to PredictionEngine() creates a fresh instance
        """
        with cls._lock:
            cls._instance = None


def get_prediction_engine( config_mgr=None, debug=False ) -> PredictionEngine:
    """
    Convenience function to get the PredictionEngine singleton.

    Requires:
        - config_mgr: ConfigurationManager (only needed for first call)

    Ensures:
        - Returns the singleton PredictionEngine instance
        - Thread-safe initialization
    """
    return PredictionEngine( config_mgr=config_mgr, debug=debug )


# Register PredictionEngine.reset as the invalidator for /api/init hot-reload.
# Mirrors the existing reset semantics (drop singleton, next call rebuilds).
from cosa.config.cache_registry import register_invalidator as _register_invalidator

# Bound on the local /api/embeddings/generate fallback POST (row f6ce66f1).
_EMBEDDING_HTTP_FALLBACK_TIMEOUT_SECONDS = 10
_register_invalidator( "prediction_engine", PredictionEngine.reset )


def quick_smoke_test():
    """Quick smoke test for PredictionEngine."""
    import cosa.utils.util as du

    du.print_banner( "PredictionEngine Smoke Test", prepend_nl=True )

    try:
        # Reset any existing singleton
        PredictionEngine.reset()

        # Test 1: Singleton creation
        print( "Testing singleton creation..." )
        engine1 = PredictionEngine( debug=True )
        engine2 = PredictionEngine( debug=True )
        assert engine1 is engine2, "Singleton pattern broken"
        print( "✓ Singleton pattern works" )

        # Test 2: Cold start prediction (no embedding store)
        print( "Testing cold start prediction..." )
        result = engine1.predict( {
            "message"       : "Should I proceed with the deployment?",
            "response_type" : "yes_no",
            "sender_id"     : "test@lupin.deepily.ai"
        } )
        assert result.response_type == "yes_no"
        assert result.category in [ "permission", "workflow", "uncategorized" ]
        assert result.strategy in [ STRATEGY_COLD_START, STRATEGY_CBR_MAJORITY ]
        print( f"✓ Cold start prediction: category={result.category}, strategy={result.strategy}" )

        # Test 3: Multiple choice returns prediction (cold_start or cbr)
        print( "Testing multiple_choice dispatch..." )
        result = engine1.predict( {
            "message"       : "Pick a database",
            "response_type" : "multiple_choice",
            "sender_id"     : "test@lupin.deepily.ai"
        } )
        assert result.response_type == "multiple_choice"
        assert result.strategy in [ STRATEGY_COLD_START, STRATEGY_CBR_MAJORITY ]
        print( f"✓ Multiple choice dispatch: strategy={result.strategy}" )

        # Test 4: Disabled engine
        print( "Testing disabled engine..." )
        engine1.enabled = False
        result = engine1.predict( {
            "message"       : "Should I proceed?",
            "response_type" : "yes_no"
        } )
        assert result.strategy == STRATEGY_COLD_START
        assert result.metadata.get( "reason" ) == "engine_disabled"
        engine1.enabled = True
        print( "✓ Disabled engine returns cold start with reason" )

        # Test 5: Convenience function
        print( "Testing get_prediction_engine()..." )
        engine3 = get_prediction_engine()
        assert engine3 is engine1
        print( "✓ get_prediction_engine() returns same singleton" )

        # Test 6: PredictionResult with qualifier populates hint_dict
        print( "Testing PredictionResult qualifier in hint_dict..." )
        qualified_result = PredictionResult(
            response_type       = RESPONSE_TYPE_YES_NO,
            category            = "permission",
            strategy            = STRATEGY_CBR_MAJORITY,
            predicted_value     = "yes",
            confidence          = 0.9,
            similar_case_count  = 3,
            predicted_qualifier = "only the old files"
        )
        hint = qualified_result.to_hint_dict( 0.5, "dot" )
        assert hint[ "predicted_qualifier" ] == "only the old files"
        print( "✓ Qualifier appears in hint_dict" )

        # Test 7: HTTP embedding fallback
        print( "Testing HTTP embedding fallback..." )
        embedding = engine1._generate_embedding_via_http( "Should I proceed with the deployment?" )
        if embedding is not None:
            assert isinstance( embedding, list ), "HTTP embedding should return a list"
            assert len( embedding ) == 768, f"Expected 768-dim vector, got {len( embedding )}"
            print( f"✓ HTTP embedding fallback works (768-dim vector returned)" )
        else:
            print( "⚠ HTTP embedding fallback unavailable (server not running or no API key)" )

        # Test 8: Open-ended dispatch (cold start — no embedding store)
        print( "Testing open_ended dispatch..." )
        result = engine1.predict( {
            "message"       : "What naming convention should I use?",
            "response_type" : "open_ended",
            "sender_id"     : "test@lupin.deepily.ai"
        } )
        assert result.response_type == "open_ended"
        assert result.strategy in [ STRATEGY_COLD_START, STRATEGY_CBR_RETRIEVAL, STRATEGY_LLM_SYNTHESIS ]
        print( f"✓ Open-ended dispatch: strategy={result.strategy}" )

        # Test 9: Open-ended batch dispatch (cold start)
        print( "Testing open_ended_batch dispatch..." )
        result = engine1.predict( {
            "message"       : "Provide project details",
            "response_type" : "open_ended_batch",
            "sender_id"     : "test@lupin.deepily.ai"
        } )
        assert result.response_type == "open_ended_batch"
        assert result.strategy in [ STRATEGY_COLD_START, STRATEGY_CBR_RETRIEVAL, STRATEGY_LLM_SYNTHESIS ]
        print( f"✓ Open-ended batch dispatch: strategy={result.strategy}" )

        # Cleanup
        PredictionEngine.reset()

        print( "\n✓ All PredictionEngine smoke tests passed!" )

    except Exception as e:
        print( f"\n✗ Smoke test failed: {e}" )
        du.print_stack_trace( e, caller="prediction_engine.quick_smoke_test()" )
        PredictionEngine.reset()


if __name__ == "__main__":
    quick_smoke_test()
