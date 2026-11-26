from review_desk.worklog import append_revision, get_admission
from session.stations import integer, require_open_session, require_station, text_value, transaction


def submit_correction(db, station_id, admission_id, text):
    text_value(station_id, 'station_id')
    integer(admission_id, 'admission_id', 1)
    text_value(text, 'text')
    with transaction(db):
        admission = get_admission(db, station_id, admission_id)
        session_id = admission['session_id']
        require_station(db, session_id, station_id)
        require_open_session(db, session_id)
        return append_revision(db, admission, text)
