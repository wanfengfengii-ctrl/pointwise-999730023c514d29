from lending.receipts import list_loan_statuses
from release.archive import find_record, list_publications
from release.backup import session_has_unfinished_backup
from release.handover import build_handover, store_handover
from review_desk.worklog import read_desk_snapshot
from session.opening import load_session
from session.stations import (
    Problem, mark_session_closed, require_open_session, require_station, session_row, text_value, transaction,
)


def _pending(session_id, handover_id, reason, grant_ids):
    return {'state': 'pending', 'session_id': session_id, 'handover_id': handover_id,
            'reason': reason, 'grant_ids': grant_ids}


def freeze_secondary(db, session_id, handover_id):
    text_value(handover_id, 'handover_id')
    with transaction(db):
        require_station(db, session_id, role='secondary')
        row = session_row(db, session_id)
        if row['closed']:
            if row['closing_id'] != handover_id:
                raise Problem('request_conflict', 'Desk already closed under another handover')
        else:
            unresolved = db.execute(
                'SELECT 1 FROM incoming_grants WHERE session_id = ? AND closure IS NULL LIMIT 1', (session_id,)
            ).fetchone()
            if unresolved:
                raise Problem('unresolved_grants', 'Secondary still has open loan authorizations')
            mark_session_closed(db, session_id, handover_id)
        return read_desk_snapshot(db, session_id)


def close_session(db, session_id, handover_id, get_frozen_secondary):
    text_value(handover_id, 'handover_id')
    with transaction(db):
        require_station(db, session_id, role='main')
        prior = find_record(db, session_id, 'handover', handover_id)
        if prior is not None:
            return prior
        row = session_row(db, session_id)
        if row['closing_id'] is None:
            require_open_session(db, session_id)
            if session_has_unfinished_backup(db, session_id):
                return _pending(session_id, handover_id, 'backup_pending', [])
            unresolved = [loan.grant_id for loan in list_loan_statuses(db, session_id) if loan.state != 'confirmed']
            if unresolved:
                return _pending(session_id, handover_id, 'unresolved_grants', unresolved)
            db.execute('UPDATE sessions SET closing_id = ? WHERE session_id = ?', (handover_id, session_id))
        elif row['closing_id'] != handover_id:
            raise Problem('request_conflict', 'Another handover owns this session closure')
    secondary = get_frozen_secondary(session_id, handover_id)
    if secondary is None:
        return _pending(session_id, handover_id, 'secondary_unconfirmed', [])
    with transaction(db):
        prior = find_record(db, session_id, 'handover', handover_id)
        if prior is not None:
            return prior
        policy = load_session(db, session_id)
        if (secondary.session_id, secondary.station_id, secondary.role) != (session_id, policy.secondary, 'secondary'):
            return _pending(session_id, handover_id, 'secondary_unconfirmed', [])
        main = read_desk_snapshot(db, session_id)
        loans = list_loan_statuses(db, session_id)
        publications = list_publications(db, session_id)
        handover = build_handover(session_id, handover_id, loans, [main, secondary], publications)
        result = store_handover(db, handover)
        mark_session_closed(db, session_id, handover_id)
        return result
