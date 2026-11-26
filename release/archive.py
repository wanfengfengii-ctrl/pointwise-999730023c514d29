import json

from session.stations import Problem


def _store(db, session_id, kind, record_id, record):
    db.execute('INSERT INTO archive (session_id, kind, record_id, body) VALUES (?, ?, ?, ?)',
               (session_id, kind, record_id, json.dumps(record, ensure_ascii=False)))


def store_publication(db, session_id, release_id, record):
    _store(db, session_id, 'release', release_id, record)


def store_shift_record(db, session_id, handover_id, record):
    _store(db, session_id, 'handover', handover_id, record)


def find_record(db, session_id, kind, record_id):
    row = db.execute('SELECT body FROM archive WHERE session_id = ? AND kind = ? AND record_id = ?',
                     (session_id, kind, record_id)).fetchone()
    return json.loads(row['body']) if row else None


def read_record(db, session_id, kind, record_id):
    if kind not in ('release', 'handover'):
        raise Problem('invalid_kind', 'Record kind must be release or handover', 400)
    record = find_record(db, session_id, kind, record_id)
    if record is None:
        raise Problem('unknown_record', 'No frozen record for this identifier', 404)
    return record


def list_publications(db, session_id):
    rows = db.execute("SELECT body FROM archive WHERE session_id = ? AND kind = 'release' ORDER BY record_id",
                      (session_id,))
    return [json.loads(row['body']) for row in rows]
