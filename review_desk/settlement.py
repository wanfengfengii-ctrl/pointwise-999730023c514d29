import json
from dataclasses import asdict, dataclass

from session.opening import load_session
from session.stations import Problem, integer, require_open_session, require_station, text_value, transaction


@dataclass(frozen=True)
class ClaimReceipt:
    session_id: str
    grant_id: str
    claim_id: str
    station_id: str
    amount: int
    available: int


@dataclass(frozen=True)
class LoanClosure:
    session_id: str
    grant_id: str
    recall_id: str
    station_id: str
    granted: int
    claimed: int
    returned: int
    claims: list[dict]


def register_grant(db, session_id, grant_id, main, secondary, granted, available):
    text_value(grant_id, 'grant_id')
    integer(granted, 'granted', 1)
    integer(available, 'available')
    with transaction(db):
        require_station(db, session_id, role='secondary')
        policy = load_session(db, session_id)
        if (main, secondary) != (policy.main, policy.secondary):
            raise Problem('wrong_station', 'Grant does not belong to the configured desks')
        row = read_grant_state(db, session_id, grant_id)
        if row is not None:
            if row['granted'] != granted:
                raise Problem('request_conflict', 'Grant authorizes a different amount')
        else:
            require_open_session(db, session_id)
            db.execute('INSERT INTO incoming_grants (session_id, grant_id, granted) VALUES (?, ?, ?)',
                       (session_id, grant_id, granted))
    return {'grant_id': grant_id, 'registered': granted}


def read_grant_state(db, session_id, grant_id):
    return db.execute('SELECT * FROM incoming_grants WHERE session_id = ? AND grant_id = ?',
                      (session_id, grant_id)).fetchone()


def find_claim_receipt(db, session_id, grant_id, claim_id):
    row = db.execute('SELECT * FROM claims WHERE session_id = ? AND grant_id = ? AND claim_id = ?',
                     (session_id, grant_id, claim_id)).fetchone()
    return ClaimReceipt(**dict(row)) if row else None


def record_claim(db, receipt):
    db.execute('INSERT INTO claims VALUES (?, ?, ?, ?, ?, ?)',
               (receipt.session_id, receipt.grant_id, receipt.claim_id, receipt.station_id,
                receipt.amount, receipt.available))


def _claim_receipts(db, session_id, grant_id):
    rows = db.execute('SELECT * FROM claims WHERE session_id = ? AND grant_id = ? ORDER BY claim_id',
                      (session_id, grant_id))
    return [dict(row) for row in rows]


def read_loan_settlement(db, session_id, grant_id):
    row = read_grant_state(db, session_id, grant_id)
    if row is None:
        return None
    if row['closure'] is not None:
        frozen = json.loads(row['closure'])
        return {'granted': row['granted'], 'claims': frozen['claims'], 'closure': frozen}
    return {'granted': row['granted'], 'claims': _claim_receipts(db, session_id, grant_id), 'closure': None}


def close_loan(db, session_id, grant_id, recall_id):
    text_value(recall_id, 'recall_id')
    with transaction(db):
        station = require_station(db, session_id, role='secondary')
        settlement = read_loan_settlement(db, session_id, grant_id)
        if settlement is None:
            raise Problem('unknown_grant', 'No committed authorization at this desk', 404)
        prior = settlement['closure']
        if prior is not None:
            if prior['recall_id'] != recall_id:
                raise Problem('request_conflict', 'Loan was closed with another recall identifier')
            return LoanClosure(**prior)
        require_open_session(db, session_id)
        reported = settlement['claims']
        claimed = sum(receipt['amount'] for receipt in reported)
        granted = settlement['granted']
        closure = LoanClosure(session_id, grant_id, recall_id, station.station_id, granted,
                              claimed, granted - claimed, reported)
        db.execute('UPDATE incoming_grants SET closure = ? WHERE session_id = ? AND grant_id = ?',
                   (json.dumps(asdict(closure), ensure_ascii=False), session_id, grant_id))
        return closure
