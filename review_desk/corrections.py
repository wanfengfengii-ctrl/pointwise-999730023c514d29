from release.backup import find_pending_selection
from review_desk.worklog import append_revision, get_admission, read_current_revision
from session.stations import Problem, integer, require_open_session, require_station, text_value, transaction


def submit_correction(db, station_id, admission_id, text):
    text_value(station_id, 'station_id')
    integer(admission_id, 'admission_id', 1)
    text_value(text, 'text')
    with transaction(db):
        admission = get_admission(db, station_id, admission_id)
        session_id = admission['session_id']
        require_station(db, session_id, station_id)
        require_open_session(db, session_id)
        current = read_current_revision(db, admission_id)
        version = current['version'] if current is not None else 0
        if find_pending_selection(db, session_id, station_id, admission_id, version) is not None:
            raise Problem('backup_pending', 'Admission is reserved by an undecided backup request')
        return append_revision(db, admission, text)
