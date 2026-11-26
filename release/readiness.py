from dataclasses import dataclass

from review_desk.worklog import DeskSnapshot
from segments.manifest import SubtitleSegment, get_segment
from session.stations import Problem


@dataclass(frozen=True)
class ReadyCaption:
    segment: SubtitleSegment
    station_id: str
    admission_id: int
    version: int
    text: str


def _revised_admissions(snapshot: DeskSnapshot):
    return {item['segment_id']: item for item in snapshot.admissions if item['revision'] is not None}


def check_readiness(db, session_id, segment_ids, main, get_secondary):
    segments = []
    for segment_id in segment_ids:
        segment = get_segment(db, session_id, segment_id)
        if segment is None:
            raise Problem('unknown_segment', f'Segment {segment_id} does not exist', 404)
        segments.append(segment)
    primary = _revised_admissions(main)
    missing = set(segment_ids) - primary.keys()
    secondary = _revised_admissions(get_secondary()) if missing else {}
    result = []
    for segment in segments:
        chosen = primary.get(segment.segment_id) or secondary.get(segment.segment_id)
        if chosen is None:
            raise Problem('needs_revision', f'Segment {segment.segment_id} has no committed correction')
        revision = chosen['revision']
        result.append(ReadyCaption(segment, chosen['station_id'], chosen['admission_id'],
                                   revision['version'], revision['text']))
    return result
