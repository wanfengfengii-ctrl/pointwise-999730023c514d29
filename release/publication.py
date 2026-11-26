from dataclasses import asdict

from release.archive import find_record, store_publication
from release.compose import compose_caption
from release.readiness import check_readiness
from review_desk.worklog import read_desk_snapshot
from session.stations import Problem, require_open_session, require_station, text_value, transaction


def issue_release(db, session_id, release_id, segment_ids, get_secondary):
    text_value(release_id, 'release_id')
    if not isinstance(segment_ids, list) or not segment_ids:
        raise Problem('invalid_segments', 'Specify a nonempty list of segment identifiers', 400)
    requested = sorted(text_value(item, 'segment_id') for item in segment_ids)
    if len(set(requested)) != len(requested):
        raise Problem('invalid_segments', 'Duplicate segment identifiers are not allowed', 400)
    with transaction(db):
        require_station(db, session_id, role='main')
        prior = find_record(db, session_id, 'release', release_id)
        if prior is not None:
            if prior['segment_ids'] != requested:
                raise Problem('request_conflict', 'Release identifier already refers to another selection')
            return prior
        require_open_session(db, session_id)
        ready = check_readiness(db, session_id, requested, read_desk_snapshot(db, session_id), get_secondary)
        record = {'session_id': session_id, 'release_id': release_id, 'segment_ids': requested,
                  'lines': [asdict(line) for line in compose_caption(ready)]}
        store_publication(db, session_id, release_id, record)
        return record
