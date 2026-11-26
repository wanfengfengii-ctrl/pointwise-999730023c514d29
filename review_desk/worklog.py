from dataclasses import dataclass

from lending.balance import debit_main_balance, read_main_balance
from session.stations import Problem, require_station


@dataclass(frozen=True)
class DeskSnapshot:
    session_id: str
    station_id: str
    role: str
    available: int
    used: int
    admissions: list[dict]


def initialize_desk_work(db, station, initial_secondary):
    if station.role == 'secondary':
        db.execute('INSERT INTO desk_balances VALUES (?, ?) ON CONFLICT DO NOTHING',
                   (station.session_id, initial_secondary))


def read_available(db, station):
    if station.role == 'main':
        return read_main_balance(db, station.session_id)
    return db.execute('SELECT available FROM desk_balances WHERE session_id = ?', (station.session_id,)).fetchone()[0]


def credit_desk(db, station, amount):
    db.execute('UPDATE desk_balances SET available = available + ? WHERE session_id = ?',
               (amount, station.session_id))
    return read_available(db, station)


def debit_desk(db, station):
    if station.role == 'main':
        return debit_main_balance(db, station.session_id, 1)
    updated = db.execute('UPDATE desk_balances SET available = available - 1 WHERE session_id = ? AND available > 0',
                         (station.session_id,))
    if updated.rowcount != 1:
        raise Problem('insufficient_credit', 'Secondary desk has insufficient available credit')
    return read_available(db, station)


def find_admission(db, session_id, admission_no):
    row = db.execute(
        'SELECT a.* FROM admission_requests r JOIN admissions a USING (admission_id) '
        'WHERE r.session_id = ? AND r.admission_no = ?', (session_id, admission_no),
    ).fetchone()
    return dict(row) if row else None


def find_segment_admission(db, session_id, segment_id):
    row = db.execute('SELECT * FROM admissions WHERE session_id = ? AND segment_id = ?',
                     (session_id, segment_id)).fetchone()
    return dict(row) if row else None


def bind_admission_request(db, session_id, admission_no, admission_id):
    db.execute('INSERT INTO admission_requests VALUES (?, ?, ?)', (session_id, admission_no, admission_id))


def record_admission(db, station, segment_id, admission_no, available):
    inserted = db.execute(
        'INSERT INTO admissions (session_id, station_id, segment_id, admission_no, available) VALUES (?, ?, ?, ?, ?)',
        (station.session_id, station.station_id, segment_id, admission_no, available),
    )
    bind_admission_request(db, station.session_id, admission_no, inserted.lastrowid)
    return find_admission(db, station.session_id, admission_no)


def get_admission(db, station_id, admission_id):
    row = db.execute('SELECT * FROM admissions WHERE station_id = ? AND admission_id = ?',
                     (station_id, admission_id)).fetchone()
    if row is None:
        raise Problem('unknown_admission', 'No matching committed admission at this desk', 404)
    return dict(row)


def read_current_revision(db, admission_id):
    row = db.execute('SELECT version, text FROM revisions WHERE admission_id = ? ORDER BY version DESC LIMIT 1',
                     (admission_id,)).fetchone()
    return dict(row) if row else None


def append_revision(db, admission, text):
    admission_id = admission['admission_id']
    prior = read_current_revision(db, admission_id)
    version = prior['version'] + 1 if prior else 1
    db.execute('INSERT INTO revisions VALUES (?, ?, ?)', (admission_id, version, text))
    return {key: admission[key] for key in ('session_id', 'station_id', 'segment_id', 'admission_id')} | {
        'version': version, 'text': text,
    }


def read_desk_snapshot(db, session_id):
    station = require_station(db, session_id)
    rows = db.execute(
        'SELECT a.*, r.version, r.text FROM admissions a LEFT JOIN revisions r '
        'ON r.admission_id = a.admission_id AND r.version = '
        '(SELECT MAX(v.version) FROM revisions v WHERE v.admission_id = a.admission_id) '
        'WHERE a.session_id = ? ORDER BY a.admission_id', (session_id,),
    )
    admissions = []
    for row in rows:
        item = dict(row)
        version, text = item.pop('version'), item.pop('text')
        item['revision'] = {'version': version, 'text': text} if version is not None else None
        admissions.append(item)
    return DeskSnapshot(session_id, station.station_id, station.role, read_available(db, station),
                        len(admissions), admissions)
