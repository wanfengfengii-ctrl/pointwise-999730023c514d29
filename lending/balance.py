from session.stations import Problem


def initialize_main_balance(db, session_id, amount):
    db.execute('INSERT INTO main_balances VALUES (?, ?) ON CONFLICT DO NOTHING', (session_id, amount))


def read_main_balance(db, session_id):
    return db.execute('SELECT available FROM main_balances WHERE session_id = ?', (session_id,)).fetchone()[0]


def debit_main_balance(db, session_id, amount):
    updated = db.execute(
        'UPDATE main_balances SET available = available - ? WHERE session_id = ? AND available >= ?',
        (amount, session_id, amount),
    )
    if updated.rowcount != 1:
        raise Problem('insufficient_credit', 'Main desk has insufficient available credit')
    return read_main_balance(db, session_id)


def credit_main_balance(db, session_id, amount):
    db.execute('UPDATE main_balances SET available = available + ? WHERE session_id = ?', (amount, session_id))
    return read_main_balance(db, session_id)
