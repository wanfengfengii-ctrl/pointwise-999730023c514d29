import json
from contextlib import contextmanager
from dataclasses import dataclass


MAX_SQLITE_INTEGER = (1 << 63) - 1


class Problem(Exception):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code = code
        self.status = status


def text_value(value, name):
    if not isinstance(value, str) or not value.strip():
        raise Problem('invalid_request', f'{name} must be nonempty text', 400)
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as exc:
        raise Problem('invalid_request', f'{name} must be valid Unicode', 400) from exc
    return value


def integer(value, name, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_SQLITE_INTEGER:
        raise Problem('invalid_request', f'{name} must be an integer of at least {minimum}', 400)
    return value


@contextmanager
def transaction(db, *, write=True):
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


@dataclass(frozen=True)
class Station:
    session_id: str
    station_id: str
    role: str


def register_stations(db, session_id, config, role):
    db.execute(
        'INSERT INTO sessions (session_id, config, role) VALUES (?, ?, ?)',
        (session_id, json.dumps(config, ensure_ascii=False), role),
    )
    return Station(session_id, config[role], role)


def find_session(db, session_id):
    text_value(session_id, 'session_id')
    return db.execute('SELECT * FROM sessions WHERE session_id = ?', (session_id,)).fetchone()


def session_row(db, session_id):
    row = find_session(db, session_id)
    if row is None:
        raise Problem('unknown_session', 'Session has not been opened at this desk', 404)
    return row


def require_station(db, session_id, station_id=None, *, role=None):
    row = session_row(db, session_id)
    local_role = row['role']
    local_id = json.loads(row['config'])[local_role]
    if (role is not None and local_role != role) or (station_id is not None and station_id != local_id):
        raise Problem('wrong_station', 'Operation does not belong to this desk')
    return Station(session_id, local_id, local_role)


def require_open_session(db, session_id):
    row = session_row(db, session_id)
    if row['closed']:
        raise Problem('session_closed', 'Session has ended')
    if row['closing_id'] is not None:
        raise Problem('close_pending', 'Final handover is in progress')


def mark_session_closed(db, session_id, handover_id):
    db.execute(
        'UPDATE sessions SET closed = 1, closing_id = ? WHERE session_id = ?',
        (handover_id, session_id),
    )
