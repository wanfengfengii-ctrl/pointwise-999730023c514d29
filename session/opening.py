import json
from dataclasses import asdict, dataclass

from lending.balance import initialize_main_balance
from review_desk.worklog import initialize_desk_work
from session.rules import SegmentationRules, validate_rules
from session.stations import (
    MAX_SQLITE_INTEGER, Problem, find_session, integer, register_stations,
    session_row, text_value, transaction,
)


@dataclass(frozen=True)
class SessionPolicy:
    session_id: str
    main: str
    secondary: str
    main_credit: int
    secondary_credit: int
    rules: SegmentationRules


def load_session(db, session_id):
    config = json.loads(session_row(db, session_id)['config'])
    config['rules'] = SegmentationRules(**config['rules'])
    return SessionPolicy(**config)


def open_session(db, role, session_id, main, secondary, main_credit, secondary_credit, rules):
    text_value(session_id, 'session_id')
    text_value(main, 'main')
    text_value(secondary, 'secondary')
    integer(main_credit, 'main_credit')
    integer(secondary_credit, 'secondary_credit')
    if main == secondary or main_credit + secondary_credit > MAX_SQLITE_INTEGER:
        raise Problem('invalid_policy', 'Two distinct desks and a representable total credit are required', 400)
    policy = SessionPolicy(session_id, main, secondary, main_credit, secondary_credit, validate_rules(rules))
    with transaction(db):
        existing = find_session(db, session_id)
        if existing is not None:
            if existing['role'] != role or load_session(db, session_id) != policy:
                raise Problem('request_conflict', 'Session was opened with another configuration')
            return policy
        station = register_stations(db, session_id, asdict(policy), role)
        if station.role == 'main':
            initialize_main_balance(db, session_id, main_credit)
        initialize_desk_work(db, station, secondary_credit)
    return policy
