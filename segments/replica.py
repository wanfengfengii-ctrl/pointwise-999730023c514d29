from dataclasses import asdict

from segments.manifest import SubtitleSegment, get_segment, insert_segment
from segments.validation import validate_transcript
from session.stations import Problem, integer, require_open_session, require_station, text_value, transaction


def _manifest_segment(session_id, record):
    if not isinstance(record, dict) or record.keys() != SubtitleSegment.__dataclass_fields__.keys():
        raise Problem('invalid_manifest', 'Incomplete segment record', 400)
    ordinal = integer(record['ordinal'], 'ordinal', 1)
    text_value(record['batch_id'], 'batch_id')
    integer(record['start_ms'], 'start_ms')
    integer(record['end_ms'], 'end_ms')
    sources = validate_transcript(record['sources'])
    if record['session_id'] != session_id or record['segment_id'] != f'P{ordinal}' or not sources:
        raise Problem('invalid_manifest', 'Segment identity or source list does not match', 400)
    ordered = sorted(sources, key=lambda item: (item.start_ms, item.end_ms))
    if (sources != ordered or record['start_ms'] != sources[0].start_ms
            or record['end_ms'] != max(item.end_ms for item in sources)
            or record['text'] != ''.join(item.text for item in sources)):
        raise Problem('invalid_manifest', 'Segment timing or text disagrees with its sources', 400)
    return SubtitleSegment(**{**record, 'sources': [asdict(item) for item in sources]})


def install_manifest(db, session_id, records):
    if not isinstance(records, list):
        raise Problem('invalid_manifest', 'Manifest must be an array', 400)
    segments = [_manifest_segment(session_id, record) for record in records]
    with transaction(db):
        require_station(db, session_id, role='secondary')
        for segment in segments:
            existing = get_segment(db, session_id, segment.segment_id)
            if existing is None:
                require_open_session(db, session_id)
                insert_segment(db, segment)
            elif existing != segment:
                raise Problem('request_conflict', 'A committed segment cannot be replaced')
    return {'installed': len(segments)}


def read_local_segment(db, session_id, segment_id):
    segment = get_segment(db, session_id, segment_id)
    if segment is None:
        raise Problem('unknown_segment', 'No committed segment with this identifier at this desk', 404)
    return segment
