from lending.balance import debit_main_balance
from lending.receipts import GrantReceipt, find_grant_receipt, record_grant
from session.opening import load_session
from session.stations import Problem, integer, require_open_session, require_station, text_value, transaction


def grant_credit(db, session_id, grant_id, amount):
    text_value(grant_id, 'grant_id')
    integer(amount, 'amount', 1)
    with transaction(db):
        require_station(db, session_id, role='main')
        prior = find_grant_receipt(db, session_id, grant_id)
        if prior is not None:
            if prior.granted != amount:
                raise Problem('request_conflict', 'Grant identifier already refers to a different amount')
            return prior
        require_open_session(db, session_id)
        policy = load_session(db, session_id)
        available = debit_main_balance(db, session_id, amount)
        grant = GrantReceipt(session_id, grant_id, policy.main, policy.secondary, amount, available)
        record_grant(db, grant)
        return grant
