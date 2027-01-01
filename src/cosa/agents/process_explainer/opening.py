"""
The spoken opening of a process explainer: a series screen, then a topic screen.

A scene file opens this way when its title card holds a topic sentence. The series screen is the same in every
video and its words come from the INI. Maria and Mr. Radio share it. The topic screen is the file's title card,
and Mr. Radio says its topic sentence over it. A file with no topic sentence opens with the silent title card.
"""
from cosa.agents.process_explainer.voices import BREATH_KEY
from cosa.agents.shared.config_loader import required_non_negative_float, required_text
from lupin_mcp.demo_video.compose import split_sentences

TITLE_KEY    = "process explainer intro title"
SUBTITLE_KEY = "process explainer intro subtitle"
HOSTS_KEY    = "process explainer intro hosts"
MARIA_KEY    = "process explainer intro maria line"
RADIO_KEY    = "process explainer intro mr radio line"
PAUSE_KEY    = "process explainer intro pause seconds"   # after the topic sentence, before the first scene


def _say_greetings( maria, radio ):
    """
    Put the two fixed greetings in speaking order, each with its speaker.

    Ensures:
        - returns Maria's { speaker, text }, then Mr. Radio's
    """
    return [ { "speaker": "Maria", "text": maria }, { "speaker": "Mr. Radio", "text": radio } ]


def read_greetings( config_mgr=None ):
    """
    Give the two fixed greetings, for a page that shows them with or without a topic sentence.

    Ensures:
        - returns the { speaker, text } pairs read_opening would open with

    Raises:
        - MissingConfigKeyError or ValueError for a setting that is absent or blank
    """
    return _say_greetings( required_text( MARIA_KEY, config_mgr ), required_text( RADIO_KEY, config_mgr ) )


def read_opening( scenes, config_mgr=None ):
    """
    Give the words, silences and screens a scene file opens with.

    Requires:
        - scenes is a scene file's data, as load_scenes returns it

    Ensures:
        - returns None for a file whose title card has no topic sentence, and reads no setting then
        - otherwise { title, subtitle, hosts, greetings, lines, silences, topic_at, screens }
        - greetings are { speaker, text } as the INI holds them: Maria's, then Mr. Radio's
        - lines are what is voiced and captioned: the greetings and the topic sentence, one { speaker, text } for each
          sentence in them, as compose() splits the narration; topic_at is the index of the topic's first
        - silences holds the silence after each line: the breath after Maria's last, the INI pause after the topic's
          last, and none elsewhere
        - screens are the two screens { heading, lines }: the series, then the title card

    Raises:
        - MissingConfigKeyError or ValueError for a setting that is absent, blank or no number of 0 or more
    """
    card = scenes.get( "title_card" ) or {}
    if "topic" not in card: return None
    title, subtitle, hosts, maria, radio = ( required_text( key, config_mgr ) for key in ( TITLE_KEY, SUBTITLE_KEY, HOSTS_KEY, MARIA_KEY, RADIO_KEY ) )
    greetings = _say_greetings( maria, radio )
    parts     = [ *greetings, { "speaker": "Mr. Radio", "text": card[ "topic" ] } ]
    lines, silences, starts = [], [], []
    for part, after in zip( parts, ( required_non_negative_float( BREATH_KEY, config_mgr ), 0.0, required_non_negative_float( PAUSE_KEY, config_mgr ) ) ):
        sentences = split_sentences( part[ "text" ] )
        starts.append( len( lines ) )
        lines    += [ { "speaker": part[ "speaker" ], "text": sentence } for sentence in sentences ]
        silences += [ 0.0 ] * ( len( sentences ) - 1 ) + [ after ]
    return {
        "title"     : title,
        "subtitle"  : subtitle,
        "hosts"     : hosts,
        "greetings" : greetings,
        "lines"     : lines,
        "silences"  : silences,
        "topic_at"  : starts[ -1 ],
        "screens"   : [ { "heading": title, "lines": [ subtitle, hosts ] }, { "heading": card[ "heading" ], "lines": card.get( "lines", [] ) } ],
    }
