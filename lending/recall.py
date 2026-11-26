import json
from dataclasses import asdict

from lending.balance import credit_main_balance, read_main_balance
from lending.receipts import find_recall_receipt, record_recall_request, record_return, require_grant_receipt
from review_desk.settlement import LoanClosure
from session.stations import require_open_session, require_station, text_value, transaction


def _pending(db, session_id, grant_id, recall_id):
    return {'state': 'pending', 'session_id': session_id, 'grant_id': grant_id, 'recall_id': recall_id,
            'returned': 0, 'available': read_main_balance(db, session_id)}


def _confirmed_closure(grant, recall_id, value):
    if not isinstance(value, dict) or value.keys() != LoanClosure.__dataclass_fields__.keys():
        return None
    closure = LoanClosure(**value)
    if (closure.session_id, closure.grant_id, closure.recall_id, closure.station_id) != (
        grant.session_id, grant.grant_id, recall_id, grant.secondary,
    ):
        return None
    amounts = (closure.granted, closure.claimed, closure.returned)
    if any(type(amount) is not int or amount < 0 for amount in amounts):
        return None
    if closure.granted != grant.granted or closure.claimed + closure.returned != grant.granted:
        return None
    if not isinstance(closure.claims, list):
        return None
    claim_ids = set()
    total = 0
    for claim in closure.claims:
        if not isinstance(claim, dict) or (claim.get('session_id'), claim.get('grant_id'), claim.get('station_id')) != (
            grant.session_id, grant.grant_id, grant.secondary,
        ):
            return None
        claim_id = claim.get('claim_id')
        amount = claim.get('amount')
        available = claim.get('available')
        if (not isinstance(claim_id, str) or not claim_id.strip() or claim_id in claim_ids
                or type(amount) is not int or amount < 1 or type(available) is not int or available < amount):
            return None
        total += amount
        claim_ids.add(claim_id)
    return closure if total == closure.claimed else None


def apply_confirmed_return(db, session_id, grant_id, recall_id, evidence):
    with transaction(db):
        require_station(db, session_id, role='main')
        grant = require_grant_receipt(db, session_id, grant_id)
        recall = find_recall_receipt(db, session_id, grant_id)
        if recall is None or recall['recall_id'] != recall_id:
            return _pending(db, session_id, grant_id, recall_id)
        if recall['result'] is not None:
            return json.loads(recall['result'])
        closure = _confirmed_closure(grant, recall_id, evidence)
        if closure is None:
            return _pending(db, session_id, grant_id, recall_id)
        available = credit_main_balance(db, session_id, closure.returned)
        result = {'state': 'confirmed', 'session_id': session_id, 'grant_id': grant_id,
                  'recall_id': recall_id, 'returned': closure.returned, 'available': available,
                  'closure': asdict(closure)}
        record_return(db, session_id, grant_id, result)
        return result


def recall_credit(db, session_id, grant_id, recall_id, request_close):
    text_value(grant_id, 'grant_id')
    text_value(recall_id, 'recall_id')
    with transaction(db):
        require_station(db, session_id, role='main')
        grant = require_grant_receipt(db, session_id, grant_id)
        if find_recall_receipt(db, session_id, grant_id) is None:
            require_open_session(db, session_id)
        request = record_recall_request(db, session_id, grant_id, recall_id)
        if request['result'] is not None:
            return json.loads(request['result'])
    evidence = request_close(asdict(grant), recall_id)
    return apply_confirmed_return(db, session_id, grant_id, recall_id, evidence)
