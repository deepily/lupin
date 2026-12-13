"""
What a run costs, measured by the harness (plan 3, section 7.4).

The pilot pair exists to size the cap and to say how many pairs one machine can run at once. So each run records, beside its
verdicts, how long it took in working days, the CPU it used, its peak memory and its seats.

A working day is a day that is not a Saturday or a Sunday in the configured app timezone. Nights count.
The harness cannot pause a run and cannot know which hours the host was off, so only the weekend is taken out.

Named limits, each stated again where the figure is logged:
- peak memory of the harness's own commands is the largest single process, not the sum of processes that overlap;
- the server container is sampled at each verdict, so its peak is the largest sample, not a continuous reading;
- peak seats of a headless session is the session plus the most subagent calls seen in one assistant message, so a subagent running in the background across messages is not counted;
- the seats of a fleet run are sampled from the live session records every poll, so a seat that lived between two samples is not seen, and each count holds until the next sample.

A fleet run's seats are real fleet seats (plan 3, section 13.2): the run's first seat and every seat whose spawned_by leads back to it.
Every reply in their transcripts must name the run's pinned model (section 13.5).
"""
import datetime
import json
import re
import resource
import zoneinfo

from lupin_mcp.reuse_harness import errors as err

GUARD_WORKING_DAYS = 10
SECONDS_PER_DAY    = 86400
KB_TO_BYTES        = 1024
FIRST_WEEKEND_DAY  = 5
AGENT_TOOLS        = ( "Agent", "Task" )
# Claude Code writes this in place of a model id on a message no model produced, such as an API error. It is not a reply.
SYNTHETIC_MODEL    = "<synthetic>"
# Printed in each stop record, so a reader of the log sees how its figures were measured without opening the code.
NOTES              = ( "a working day is Monday to Friday in working_zone; nights count and only the weekend is taken out",
                       "peak_rss_bytes is the largest single finished child of the harness, not a sum of overlapping processes",
                       "server_peak_rss_bytes and server_peak_cpu_percent are the largest of the samples taken at each verdict",
                       "under a headless session, peak_seats is a lower bound: the session plus the most Agent or Task calls in one message, and a slice cut off by its time limit counts only what it printed",
                       "under fleet seats, peak_seats and seat_hours come from samples of the run's live seats; each count holds until the next sample, so a seat that lived between two samples is not seen" )
UNIT_BYTES         = { "B" : 1, "kB" : 1000, "KiB" : 1024, "MB" : 1000 ** 2, "MiB" : 1024 ** 2, "GB" : 1000 ** 3, "GiB" : 1024 ** 3, "TiB" : 1024 ** 4 }
STATS_PATTERN      = re.compile( r"^\s*([0-9.]+)\s*([A-Za-z]+)\s*/.*\|\s*([0-9.]+)%\s*$" )


def working_seconds( start, end, zone ):
    """
    Count the seconds between two moments that fall on a weekday in the given zone.

    Requires:
        - start and end are timezone-aware datetimes with start not after end
        - zone is an IANA zone name, read from the `app timezone` key and never defaulted here

    Ensures:
        - a Saturday or Sunday in the zone adds nothing, a weekday adds its real elapsed seconds, measured in UTC, so a change of clocks over a weekend cannot shift the count
        - the result is between 0 and the plain elapsed seconds

    Raises:
        - HarnessError BAD_SPEC if end is before start
    """
    if end < start: raise err.HarnessError( err.BAD_SPEC, f"the run ended ({end.isoformat()}) before it started ({start.isoformat()})" )
    zone   = zoneinfo.ZoneInfo( zone )
    cursor = start.astimezone( zone )
    stop   = end.astimezone( zone )
    total  = 0.0
    while cursor < stop:
        midnight    = datetime.datetime.combine( cursor.date() + datetime.timedelta( days=1 ), datetime.time.min, tzinfo=zone )
        segment_end = min( midnight, stop )
        if cursor.weekday() < FIRST_WEEKEND_DAY: total += ( segment_end.astimezone( datetime.timezone.utc ) - cursor.astimezone( datetime.timezone.utc ) ).total_seconds()
        cursor = segment_end
    return total


def working_days( start, end, zone ):
    """Return working_seconds as days of 24 hours."""
    return working_seconds( start, end, zone ) / SECONDS_PER_DAY


def guard_reached( start, end, zone ):
    """Say whether a pilot has used up its GUARD_WORKING_DAYS between start and end."""
    return working_days( start, end, zone ) >= GUARD_WORKING_DAYS


def parse_stats( text ):
    """
    Read one line of `docker stats --no-stream --format "{{.MemUsage}}|{{.CPUPerc}}"`.

    Requires:
        - text is that line, such as "123.4MiB / 31.3GiB|2.50%"

    Ensures:
        - returns { mem_bytes, cpu_percent }, the memory in use and the CPU share since the container started its last interval
        - returns None for a line that does not have that shape or a unit that is not known, so a figure is never guessed
    """
    found = STATS_PATTERN.match( text )
    if found is None or found.group( 2 ) not in UNIT_BYTES: return None
    return { "mem_bytes" : int( float( found.group( 1 ) ) * UNIT_BYTES[ found.group( 2 ) ] ), "cpu_percent" : float( found.group( 3 ) ) }


def peak_agents( events ):
    """
    Find the most subagent calls one assistant message made at once.

    Requires:
        - events are the JSON objects of a stream-json output

    Ensures:
        - counts tool calls named in AGENT_TOOLS, per assistant message, and returns the largest count (0 when there are none)
        - the tool names are an assumption about the CLI's stream until a live pilot has shown them
    """
    peak = 0
    for event in events:
        content = event.get( "message", {} ).get( "content", [] ) if event.get( "type" ) == "assistant" else []
        if not isinstance( content, list ): continue
        peak = max( peak, sum( 1 for block in content if isinstance( block, dict ) and block.get( "type" ) == "tool_use" and block.get( "name" ) in AGENT_TOOLS ) )
    return peak


class Meter:
    """Reads what the harness's own commands have used so far."""

    def read( self ):
        """
        Read the CPU and the largest process of every command the harness has finished.

        Ensures:
            - returns { cpu_seconds, peak_rss_bytes } from the finished child processes and their finished descendants
            - cpu_seconds only grows; peak_rss_bytes is the largest one process, not a sum (Linux counts kilobytes)
        """
        used = resource.getrusage( resource.RUSAGE_CHILDREN )
        return { "cpu_seconds" : used.ru_utime + used.ru_stime, "peak_rss_bytes" : used.ru_maxrss * KB_TO_BYTES }


class Clock:
    """The wall clock of a run, and the zone its working days are counted in."""

    def __init__( self, zone ):
        """
        Remember the zone.

        Requires:
            - zone is an IANA zone name read from the `app timezone` key

        Ensures:
            - zone is kept as the attribute zone
        """
        self.zone = zone

    def now( self ):
        """Return the current moment as a timezone-aware UTC datetime."""
        return datetime.datetime.now( datetime.timezone.utc )


def ids_of( record ):
    """Return the non-blank ids a session record answers to."""
    known = record.get( "session_ids" )
    ids   = list( known ) if isinstance( known, list ) else []
    ids  += [ record.get( "session_id" ), record.get( "stable_session_id" ) ]
    return { value for value in ids if value }


def run_seats( records, root_id ):
    """
    Find the seats of one run among the live session records.

    Requires:
        - records are session records (bridges), each with spawned_by when a manager started it
        - root_id is the id the run's first seat was spawned under, the run id

    Ensures:
        - returns [ ( depth, record ) ]: depth 1 for a record spawned by root_id, depth n + 1 for one spawned by any id of a depth-n seat
        - sorted by depth, then in the order of records; a record is listed once
        - a record whose spawned_by leads to no seat of the run is left out, so the live fleet is never counted
    """
    found, frontier, depth, taken = [], { root_id }, 0, set()
    while frontier:
        depth += 1
        layer  = [ ( index, record ) for index, record in enumerate( records ) if index not in taken and record.get( "spawned_by" ) in frontier ]
        taken.update( index for index, _ in layer )
        found.extend( ( depth, record ) for _, record in layer )
        frontier = set().union( *( ids_of( record ) for _, record in layer ) )
    return found


def models_of( transcript ):
    """
    Read the model of every reply in a Claude Code transcript.

    Requires:
        - transcript is the text of a session's JSON-lines transcript

    Ensures:
        - returns the model id of each assistant entry, in order; a line that is not a JSON object, an entry with no model and a SYNTHETIC_MODEL entry are skipped
    """
    found = []
    for line in transcript.splitlines():
        try:
            entry = json.loads( line )
        except ValueError:
            continue
        message = entry.get( "message" ) if isinstance( entry, dict ) and entry.get( "type" ) == "assistant" else None
        model   = message.get( "model" ) if isinstance( message, dict ) else None
        if model and model != SYNTHETIC_MODEL: found.append( model )
    return found


def check_models( transcripts, pinned ):
    """
    Refuse a run in which a seat replied with another model than the pinned one.

    The pin is set in plan 3, section 13.5.

    Requires:
        - transcripts maps a seat's name to the text of its transcript; pinned is the run's model id

    Ensures:
        - returns the number of replies read, all from the pinned model

    Raises:
        - HarnessError MODEL_MISMATCH naming each seat and the other models it replied with
    """
    replies, wrong = 0, {}
    for seat, text in transcripts.items():
        models   = models_of( text )
        replies += len( models )
        others   = sorted( set( models ) - { pinned } )
        if others: wrong[ seat ] = others
    if wrong: raise err.HarnessError( err.MODEL_MISMATCH, f"the run pins {pinned!r}, and these seats replied with other models: {wrong}" )
    return replies


class CrewMeter:
    """
    Seat-hours and peak seats of a crew, from samples of how many of its seats are live.

    Each count holds from its sample until the next one, so the samples are summed as steps, never interpolated.
    """

    def __init__( self ):
        """
        Start with nothing sampled.

        Ensures:
            - seat_seconds is 0, peak is 0, and no sample is held
        """
        self.seat_seconds = 0.0
        self.peak         = 0
        self.last         = None

    def sample( self, at, seats ):
        """
        Record how many seats are live at a moment.

        Requires:
            - at is a monotonic clock reading in seconds; seats is a count of zero or more

        Ensures:
            - adds the time since the last sample times the last sample's count to seat_seconds
            - peak is the largest count sampled so far

        Raises:
            - HarnessError BAD_SPEC if at is earlier than the last sample
        """
        if self.last is not None:
            last_at, last_seats = self.last
            if at < last_at: raise err.HarnessError( err.BAD_SPEC, f"a crew sample at {at} came before the last one at {last_at}" )
            self.seat_seconds += ( at - last_at ) * last_seats
        self.last = ( at, seats )
        self.peak = max( self.peak, seats )

    @property
    def seat_hours( self ):
        """Return seat_seconds in hours."""
        return self.seat_seconds / 3600
