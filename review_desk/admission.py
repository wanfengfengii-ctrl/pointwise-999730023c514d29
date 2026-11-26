from review_desk.worklog import (
    bind_admission_request, debit_desk, find_admission, find_segment_admission, record_admission,
)
from segments.replica import read_local_segment
from session.stations import Problem, require_open_session, require_station, text_value, transaction


def admit_segment(db, session_id, station_id, segment_id, admission_no):
    text_value(station_id, 'station_id')
    text_value(segment_id, 'segment_id')
    text_value(admission_no, 'admission_no')
    with transaction(db):
        station = require_station(db, session_id, station_id)
        prior = find_admission(db, session_id, admission_no)
        if prior is not None:
            if prior['segment_id'] != segment_id:
                raise Problem('request_conflict', 'Admission identifier already refers to another segment')
            return prior
        existing = find_segment_admission(db, session_id, segment_id)
        if existing is not None:
            bind_admission_request(db, session_id, admission_no, existing['admission_id'])
            return existing
        require_open_session(db, session_id)
        read_local_segment(db, session_id, segment_id)
        available = debit_desk(db, station)
        return record_admission(db, station, segment_id, admission_no, available)
