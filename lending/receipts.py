import json
from dataclasses import dataclass

from session.stations import Problem


@dataclass(frozen=True)
class GrantReceipt:
    session_id: str
    grant_id: str
    main: str
    secondary: str
    granted: int
    available: int


@dataclass(frozen=True)
class LoanStatus:
    session_id: str
    grant_id: str
    granted: int
    state: str
    recall_id: str | None
    claimed: int | None
    claims: list[dict] | None
    returned: int
    outstanding: int


def find_grant_receipt(db, session_id, grant_id):
    row = db.execute('SELECT * FROM grants WHERE session_id = ? AND grant_id = ?', (session_id, grant_id)).fetchone()
    return GrantReceipt(**dict(row)) if row else None


def require_grant_receipt(db, session_id, grant_id):
    grant = find_grant_receipt(db, session_id, grant_id)
    if grant is None:
        raise Problem('unknown_grant', 'No such committed loan', 404)
    return grant


def record_grant(db, receipt):
    db.execute(
        'INSERT INTO grants VALUES (?, ?, ?, ?, ?, ?)',
        (receipt.session_id, receipt.grant_id, receipt.main, receipt.secondary, receipt.granted, receipt.available),
    )


def find_recall_receipt(db, session_id, grant_id):
    return db.execute('SELECT * FROM recalls WHERE session_id = ? AND grant_id = ?', (session_id, grant_id)).fetchone()


def record_recall_request(db, session_id, grant_id, recall_id):
    prior = find_recall_receipt(db, session_id, grant_id)
    if prior is not None:
        if prior['recall_id'] != recall_id:
            raise Problem('request_conflict', 'Loan already has another recall identifier')
        return prior
    used = db.execute('SELECT 1 FROM recalls WHERE session_id = ? AND recall_id = ?', (session_id, recall_id)).fetchone()
    if used:
        raise Problem('request_conflict', 'Recall identifier already refers to another loan')
    db.execute('INSERT INTO recalls (session_id, grant_id, recall_id) VALUES (?, ?, ?)', (session_id, grant_id, recall_id))
    return find_recall_receipt(db, session_id, grant_id)


def record_return(db, session_id, grant_id, result):
    db.execute('UPDATE recalls SET result = ? WHERE session_id = ? AND grant_id = ?',
               (json.dumps(result, ensure_ascii=False), session_id, grant_id))


def read_loan_status(db, session_id, grant_id, observation=None):
    grant = require_grant_receipt(db, session_id, grant_id)
    recall = find_recall_receipt(db, session_id, grant_id)
    recall_id = recall['recall_id'] if recall else None
    if recall and recall['result'] is not None:
        closure = json.loads(recall['result'])['closure']
        return LoanStatus(session_id, grant_id, grant.granted, 'confirmed', recall_id,
                          closure['claimed'], closure['claims'], closure['returned'], 0)
    if observation is None:
        claims = claimed = None
    else:
        settlement = observation['settlement']
        claims = settlement['claims'] if settlement else []
        claimed = sum(claim['amount'] for claim in claims)
    outstanding = grant.granted - (claimed if claimed is not None else 0)
    state = 'pending' if recall is not None or observation is None else 'open'
    return LoanStatus(session_id, grant_id, grant.granted, state, recall_id, claimed, claims, 0, outstanding)


def list_loan_statuses(db, session_id):
    grants = db.execute('SELECT grant_id FROM grants WHERE session_id = ? ORDER BY grant_id', (session_id,))
    return [read_loan_status(db, session_id, grant['grant_id']) for grant in grants]
