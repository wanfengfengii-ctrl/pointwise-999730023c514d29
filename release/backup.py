import json
from dataclasses import asdict

from release.compose import compose_caption
from release.readiness import ReadyCaption
from review_desk.worklog import read_current_revision
from segments.manifest import get_segment
from session.opening import load_session
from session.stations import Problem, integer, require_open_session, require_station, text_value, transaction


SELECTION_FIELDS = ('segment_id', 'station_id', 'admission_id', 'version')
LINE_FIELDS = {'segment_id', 'start_ms', 'end_ms', 'batch_id', 'sources',
               'station_id', 'admission_id', 'version', 'text'}
SOURCE_FIELDS = {'source_id', 'start_ms', 'end_ms', 'text'}


def _pending(session_id, release_id):
    return {'state': 'pending', 'session_id': session_id, 'release_id': release_id}


def canonical_selections(selections):
    if not isinstance(selections, list) or len(selections) != 2:
        raise Problem('invalid_selections', 'Specify exactly two selections', 400)
    canonical = []
    for item in selections:
        if not isinstance(item, dict) or set(item) != set(SELECTION_FIELDS):
            raise Problem('invalid_selections',
                          'Each selection needs segment_id, station_id, admission_id and version', 400)
        try:
            canonical.append({
                'segment_id': text_value(item['segment_id'], 'segment_id'),
                'station_id': text_value(item['station_id'], 'station_id'),
                'admission_id': integer(item['admission_id'], 'admission_id', 1),
                'version': integer(item['version'], 'version', 1),
            })
        except Problem as exc:
            raise Problem('invalid_selections', str(exc), 400) from exc
    if canonical[0]['segment_id'] == canonical[1]['segment_id']:
        raise Problem('invalid_selections', 'Selections must refer to different segments', 400)
    if canonical[0]['station_id'] == canonical[1]['station_id']:
        raise Problem('invalid_selections', 'Selections must come from two different desks', 400)
    return sorted(canonical, key=lambda item: (item['segment_id'], item['station_id']))


def _require_session_desks(canonical, policy):
    if {item['station_id'] for item in canonical} != {policy.main, policy.secondary}:
        raise Problem('invalid_selections', 'Selections must belong to the two session desks', 400)


def find_backup_request(db, session_id, release_id):
    row = db.execute('SELECT * FROM backup_requests WHERE session_id = ? AND release_id = ?',
                     (session_id, release_id)).fetchone()
    if row is None:
        return None
    return {'session_id': row['session_id'], 'release_id': row['release_id'],
            'selections': json.loads(row['selections']), 'state': row['state'],
            'record': row['record'], 'delivered': row['delivered']}


def insert_backup_request(db, session_id, release_id, selections):
    db.execute('INSERT INTO backup_requests (session_id, release_id, selections, state) VALUES (?, ?, ?, ?)',
               (session_id, release_id, json.dumps(selections, ensure_ascii=False), 'staged'))


def mark_backup_rejected(db, session_id, release_id):
    db.execute("UPDATE backup_requests SET state = 'rejected' WHERE session_id = ? AND release_id = ?",
               (session_id, release_id))


def store_backup_record(db, session_id, release_id, record, delivered):
    db.execute("UPDATE backup_requests SET state = 'issued', record = ?, delivered = ? "
               'WHERE session_id = ? AND release_id = ?',
               (json.dumps(record, ensure_ascii=False), 1 if delivered else 0, session_id, release_id))


def insert_backup_record(db, session_id, release_id, selections, record):
    db.execute("INSERT INTO backup_requests (session_id, release_id, selections, state, record, delivered) "
               "VALUES (?, ?, ?, 'issued', ?, 1)",
               (session_id, release_id, json.dumps(selections, ensure_ascii=False),
                json.dumps(record, ensure_ascii=False)))


def mark_backup_delivered(db, session_id, release_id):
    db.execute('UPDATE backup_requests SET delivered = 1 WHERE session_id = ? AND release_id = ?',
               (session_id, release_id))


def session_has_issued_backup(db, session_id):
    return db.execute("SELECT 1 FROM backup_requests WHERE session_id = ? AND state = 'issued' LIMIT 1",
                      (session_id,)).fetchone() is not None


def session_has_unfinished_backup(db, session_id):
    return db.execute(
        "SELECT 1 FROM backup_requests WHERE session_id = ? "
        "AND (state = 'staged' OR (state = 'issued' AND delivered = 0)) LIMIT 1",
        (session_id,)).fetchone() is not None


def find_pending_selection(db, session_id, station_id, admission_id, version):
    rows = db.execute("SELECT selections FROM backup_requests WHERE session_id = ? AND state = 'staged'",
                      (session_id,))
    for row in rows:
        for item in json.loads(row['selections']):
            if (item['station_id'], item['admission_id'], item['version']) == (station_id, admission_id, version):
                return item
    return None


def _local_line_source(db, session_id, selection):
    row = db.execute('SELECT station_id, segment_id FROM admissions WHERE session_id = ? AND admission_id = ?',
                     (session_id, selection['admission_id'])).fetchone()
    if row is None or (row['station_id'], row['segment_id']) != (selection['station_id'], selection['segment_id']):
        return None, Problem('selection_mismatch', 'Selection does not match a committed admission')
    current = read_current_revision(db, selection['admission_id'])
    if current is None or current['version'] != selection['version']:
        return None, Problem('selection_stale', 'Selected version is no longer the current version')
    return current, None


def _snapshot_line_source(selection, snapshot):
    for item in snapshot.admissions:
        if item['admission_id'] == selection['admission_id']:
            if (item['station_id'], item['segment_id']) != (selection['station_id'], selection['segment_id']):
                return None, Problem('selection_mismatch', 'Selection does not match a committed admission')
            revision = item['revision']
            if revision is None or revision['version'] != selection['version']:
                return None, Problem('selection_stale', 'Selected version is no longer the current version')
            return revision, None
    return None, Problem('selection_mismatch', 'Selection does not match a committed admission')


def request_backup(db, session_id, release_id, selections, stage, get_secondary, deliver):
    text_value(release_id, 'release_id')
    canonical = canonical_selections(selections)
    with transaction(db):
        require_station(db, session_id, role='main')
        policy = load_session(db, session_id)
        _require_session_desks(canonical, policy)
        row = find_backup_request(db, session_id, release_id)
        if row is not None:
            if row['selections'] != canonical:
                raise Problem('request_conflict', 'Backup identifier already refers to another selection')
            if row['state'] == 'rejected':
                raise Problem('backup_rejected', 'Backup request was returned and no formal script exists')
        else:
            require_open_session(db, session_id)
            if session_has_issued_backup(db, session_id):
                raise Problem('backup_quota', 'Session already has a formal backup release')
            insert_backup_request(db, session_id, release_id, canonical)
            row = find_backup_request(db, session_id, release_id)
    if row['state'] == 'staged':
        application = {'session_id': session_id, 'release_id': release_id, 'selections': canonical}
        if stage(application) is None:
            return _pending(session_id, release_id)
        snapshot = get_secondary()
        if snapshot is None:
            return _pending(session_id, release_id)
        by_station = {item['station_id']: item for item in canonical}
        with transaction(db):
            main_source, error = _local_line_source(db, session_id, by_station[policy.main])
            secondary_source = None
            if error is None:
                secondary_source, error = _snapshot_line_source(by_station[policy.secondary], snapshot)
            if error is None and session_has_issued_backup(db, session_id):
                error = Problem('backup_quota', 'Session already has a formal backup release')
            if error is not None:
                mark_backup_rejected(db, session_id, release_id)
            else:
                ready = []
                for selection, source in ((by_station[policy.main], main_source),
                                          (by_station[policy.secondary], secondary_source)):
                    segment = get_segment(db, session_id, selection['segment_id'])
                    ready.append(ReadyCaption(segment, selection['station_id'], selection['admission_id'],
                                              source['version'], source['text']))
                record = {'state': 'issued', 'session_id': session_id, 'release_id': release_id,
                          'lines': [asdict(line) for line in compose_caption(ready)]}
                store_backup_record(db, session_id, release_id, record, delivered=False)
        if error is not None:
            raise error
        row = find_backup_request(db, session_id, release_id)
    record = json.loads(row['record'])
    if not row['delivered']:
        delivery = {'session_id': session_id, 'release_id': release_id,
                    'selections': canonical, 'record': record}
        if deliver(delivery) is None:
            return _pending(session_id, release_id)
        with transaction(db):
            mark_backup_delivered(db, session_id, release_id)
    return record


def read_backup_record(db, session_id, release_id):
    row = find_backup_request(db, session_id, release_id)
    if row is None:
        raise Problem('unknown_backup', 'No backup request with this identifier at this desk', 404)
    if row['state'] == 'rejected':
        raise Problem('backup_rejected', 'Backup request was returned and no formal script exists')
    if row['state'] != 'issued':
        return _pending(session_id, release_id)
    return json.loads(row['record'])


def _checked_request(request, session_id):
    if not isinstance(request, dict):
        raise Problem('invalid_request', 'Backup request must be an object', 400)
    if request.get('session_id') != session_id:
        raise Problem('request_conflict', 'Backup request is out of session')
    return text_value(request.get('release_id'), 'release_id')


def _checked_record(record, session_id, release_id, selections):
    if (not isinstance(record, dict) or set(record) != {'state', 'session_id', 'release_id', 'lines'}
            or record['state'] != 'issued' or record['session_id'] != session_id
            or record['release_id'] != release_id):
        raise Problem('invalid_record', 'Backup record does not match this request', 400)
    lines = record['lines']
    if not isinstance(lines, list) or len(lines) != len(selections):
        raise Problem('invalid_record', 'Backup record lines are incomplete', 400)
    expected = {(item['segment_id'], item['station_id'], item['admission_id'], item['version'])
                for item in selections}
    seen = set()
    for line in lines:
        if not isinstance(line, dict) or set(line) != LINE_FIELDS:
            raise Problem('invalid_record', 'Backup record line is malformed', 400)
        text_value(line['segment_id'], 'segment_id')
        text_value(line['batch_id'], 'batch_id')
        text_value(line['station_id'], 'station_id')
        text_value(line['text'], 'text')
        integer(line['start_ms'], 'start_ms')
        integer(line['end_ms'], 'end_ms')
        integer(line['admission_id'], 'admission_id', 1)
        integer(line['version'], 'version', 1)
        if not isinstance(line['sources'], list) or not line['sources']:
            raise Problem('invalid_record', 'Backup record line sources are malformed', 400)
        for source in line['sources']:
            if not isinstance(source, dict) or set(source) != SOURCE_FIELDS:
                raise Problem('invalid_record', 'Backup record line source is malformed', 400)
        seen.add((line['segment_id'], line['station_id'], line['admission_id'], line['version']))
    if seen != expected:
        raise Problem('invalid_record', 'Backup record lines do not match the selections', 400)
    return record


def install_backup_stage(db, session_id, request):
    release_id = _checked_request(request, session_id)
    canonical = canonical_selections(request.get('selections'))
    with transaction(db):
        require_station(db, session_id, role='secondary')
        policy = load_session(db, session_id)
        _require_session_desks(canonical, policy)
        row = find_backup_request(db, session_id, release_id)
        if row is not None:
            if row['selections'] != canonical:
                raise Problem('request_conflict', 'Backup identifier already refers to another selection')
        else:
            require_open_session(db, session_id)
            insert_backup_request(db, session_id, release_id, canonical)
            row = find_backup_request(db, session_id, release_id)
    return {'state': row['state'], 'session_id': session_id, 'release_id': release_id}


def install_backup_commit(db, session_id, request):
    release_id = _checked_request(request, session_id)
    canonical = canonical_selections(request.get('selections'))
    record = _checked_record(request.get('record'), session_id, release_id, canonical)
    with transaction(db):
        require_station(db, session_id, role='secondary')
        policy = load_session(db, session_id)
        _require_session_desks(canonical, policy)
        row = find_backup_request(db, session_id, release_id)
        if row is None:
            require_open_session(db, session_id)
            insert_backup_record(db, session_id, release_id, canonical, record)
        elif row['selections'] != canonical:
            raise Problem('request_conflict', 'Backup identifier already refers to another selection')
        elif row['state'] == 'staged':
            store_backup_record(db, session_id, release_id, record, delivered=True)
        elif row['state'] != 'issued' or json.loads(row['record']) != record:
            raise Problem('request_conflict', 'Backup record does not match the committed script')
    return {'state': 'issued', 'session_id': session_id, 'release_id': release_id}
