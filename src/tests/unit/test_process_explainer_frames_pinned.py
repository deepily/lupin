"""Pins the cascaded review fixture frames so new drawing features leave them as they are."""

import hashlib
import json

import cosa.utils.util as cu
from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.timing import times_for

ROOT     = cu.get_project_root()
FIXTURES = ROOT + "/src/tests/unit/fixtures/process_explainer/"
SECONDS  = 4     # every line is given this many seconds, so the moments are the same on every run
SETTLE   = 0.01  # the end of a scene belongs to the next one, so the last moment is just before it


def frame_hashes( scenes ):
    """
    Hash the SVG of every scene at its start, middle and last moment.

    Requires:
        - scenes is what load_scenes returned, or the same data read from JSON

    Ensures:
        - returns { scene name: [ sha256 of the start, of the middle, of the last moment ] }
    """
    durations = [ SECONDS ] * sum( len( scene[ "lines" ] ) for scene in scenes[ "scenes" ] )
    times     = times_for( scenes, durations )
    pinned    = {}
    for scene, time in zip( scenes[ "scenes" ], times ):
        moments = ( time[ "start" ], ( time[ "start" ] + time[ "end" ] ) / 2, time[ "end" ] - SETTLE )
        pinned[ scene[ "name" ] ] = [ hashlib.sha256( draw( scenes, times, t ).encode( "utf-8" ) ).hexdigest() for t in moments ]
    return pinned


def test_the_cascaded_review_still_draws_the_frames_committed_before_architecture_diagrams():
    scenes = json.load( open( FIXTURES + "cascaded-review.scenes.json" ) )
    pinned = json.load( open( FIXTURES + "cascaded-review.frame-hashes.json" ) )
    assert len( pinned ) == len( scenes[ "scenes" ] ) == 5
    assert all( len( hashes ) == 3 for hashes in pinned.values() )
    assert frame_hashes( scenes ) == pinned


def test_a_changed_frame_would_change_its_hash():
    scenes = json.load( open( FIXTURES + "cascaded-review.scenes.json" ) )
    first  = next( iter( scenes[ "elements" ].values() ) )
    for place in first.values(): place[ "label" ] = place[ "label" ] + "s"
    pinned = json.load( open( FIXTURES + "cascaded-review.frame-hashes.json" ) )
    assert frame_hashes( scenes ) != pinned


if __name__ == "__main__":
    print( json.dumps( frame_hashes( json.load( open( FIXTURES + "cascaded-review.scenes.json" ) ) ), indent=2 ) )
