from review_desk.settlement import ClaimReceipt, find_claim_receipt, read_loan_settlement, record_claim
from review_desk.worklog import credit_desk
from session.stations import Problem, integer, require_open_session, require_station, text_value, transaction


def claim_credit(db, session_id, grant_id, claim_id, amount):
    text_value(grant_id, 'grant_id')
    text_value(claim_id, 'claim_id')
    integer(amount, 'amount', 1)
    with transaction(db):
        station = require_station(db, session_id, role='secondary')
        prior = find_claim_receipt(db, session_id, grant_id, claim_id)
        if prior is not None:
            if prior.amount != amount:
                raise Problem('request_conflict', 'Claim identifier already refers to a different amount')
            return prior
        settlement = read_loan_settlement(db, session_id, grant_id)
        if settlement is None:
            raise Problem('unknown_grant', 'No committed authorization at this desk', 404)
        if settlement['closure'] is not None:
            raise Problem('loan_closed', 'The loan no longer accepts first claims')
        require_open_session(db, session_id)
        claimed = sum(receipt['amount'] for receipt in settlement['claims'])
        if amount > settlement['granted'] - claimed:
            raise Problem('overclaim', 'Claim exceeds unclaimed credit on this loan')
        available = credit_desk(db, station, amount)
        receipt = ClaimReceipt(session_id, grant_id, claim_id, station.station_id, amount, available)
        record_claim(db, receipt)
        return receipt
