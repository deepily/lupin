"""
What a run of a process explainer is doing now, as run.json carries it to the viewer.

The jobs write each step with the same words they send as progress cards, and the view door reads it back. A run.json
with none of these fields is a run made before them, and reads as a run with nothing to follow.
"""

import datetime
from collections import Counter

WAITING  = "waiting"    # queued, and no job has started on it
CHECKING = "checking"
TIMING   = "timing"     # the preview's silent voice times each sentence
SPEECH   = "speech"     # the narration buys, or reads back, each sentence
DRAWING  = "drawing"
JOINING  = "joining"

PREVIEW   = "preview"
NARRATION = "narration"
RELISTEN  = "relisten"

WAITING_WORDS = "Waiting in the queue."
JOINING_WORDS = "Joining the video."

QUEUE_WAIT_SECONDS = 2 * 60 * 60   # how long a queued job may wait for its turn before it is taken for gone


def stamp_now():
    """The time now in UTC, to the second, as run.json writes it."""
    return datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" )


def describe_step( kind, step, words, n=None, of=None, early=False ):
    """
    Give the value of run.json's progress for one step.

    Requires:
        - kind and step are each one of this module's constants for them
        - words is the sentence the progress card says; n and of are a count and its total, or both None

    Ensures:
        - returns { job, step, words, n, of, early }, where early says the preview is drawn while the checks run
    """
    return { "job": kind, "step": step, "words": words, "n": n, "of": of, "early": early }


def queue_work( kind ):
    """
    Give the fields run.json gets when a person's press queues new work.

    Ensures:
        - returns work_started_at, now, and a waiting progress of that kind
    """
    return { "work_started_at": stamp_now(), "progress": describe_step( kind, WAITING, WAITING_WORDS ) }


def count_changed_sentences( before, after ):
    """
    Count the sentences of a scene file that were not in the file before it.

    Requires:
        - before and after are scene files' data

    Ensures:
        - returns how many line texts of after are more numerous there than in before, so a moved sentence or a changed
          speaker is not counted, and a removed sentence is not either
    """
    def texts( data ):
        return Counter( line[ "text" ] for scene in data[ "scenes" ] for line in scene[ "lines" ] )
    return sum( ( texts( after ) - texts( before ) ).values() )


def read_work( run, busy, now=None ):
    """
    Say what of a run's work the viewer should follow.

    Requires:
        - run is run.json's data, and busy says whether a job holds the folder

    Ensures:
        - returns { working, progress, elapsed_seconds, work_started }
        - working is True while a job holds the folder, and for a narration still waiting for its turn, which holds no
          claim, until QUEUE_WAIT_SECONDS after it was queued
        - progress is run.json's while working, else None; elapsed_seconds counts from work_started_at while working
        - work_started says whether run.json records when work last started
    """
    started  = run.get( "work_started_at" )
    progress = run.get( "progress" )
    now      = now or datetime.datetime.now( datetime.timezone.utc )
    elapsed  = None if started is None else max( 0, int( ( now - datetime.datetime.fromisoformat( started ) ).total_seconds() ) )
    queued   = bool( progress ) and progress[ "step" ] == WAITING and progress[ "job" ] != PREVIEW and elapsed is not None and elapsed < QUEUE_WAIT_SECONDS
    working  = busy or queued
    return { "working": working, "progress": progress if working else None, "elapsed_seconds": elapsed if working else None,
             "work_started": started is not None }
