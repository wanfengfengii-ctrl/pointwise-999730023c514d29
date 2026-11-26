import argparse
import http.client
import inspect
import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, is_dataclass
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from lending.grants import grant_credit
from lending.recall import recall_credit
from lending.receipts import read_loan_status, require_grant_receipt
from release.archive import read_record
from release.backup import install_backup_commit, install_backup_stage, read_backup_record, request_backup
from release.publication import issue_release
from review_desk.admission import admit_segment
from review_desk.claims import claim_credit
from review_desk.corrections import submit_correction
from review_desk.settlement import close_loan, read_loan_settlement, register_grant
from review_desk.worklog import DeskSnapshot, read_desk_snapshot
from segments.intake import ingest_transcript
from segments.manifest import list_segments
from segments.replica import install_manifest
from session.closing import close_session, freeze_secondary
from session.opening import load_session, open_session
from session.stations import Problem, require_station, text_value, transaction


SCHEMA = '''
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, config TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('main','secondary')),
    closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0,1)), closing_id TEXT
);
CREATE TABLE IF NOT EXISTS main_balances (
    session_id TEXT PRIMARY KEY REFERENCES sessions, available INTEGER NOT NULL CHECK (available >= 0)
);
CREATE TABLE IF NOT EXISTS desk_balances (
    session_id TEXT PRIMARY KEY REFERENCES sessions, available INTEGER NOT NULL CHECK (available >= 0)
);
CREATE TABLE IF NOT EXISTS batches (
    session_id TEXT NOT NULL REFERENCES sessions, batch_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
    PRIMARY KEY (session_id, batch_id)
);
CREATE TABLE IF NOT EXISTS segments (
    session_id TEXT NOT NULL REFERENCES sessions, segment_id TEXT NOT NULL, batch_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL, start_ms INTEGER NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (session_id, segment_id), UNIQUE (session_id, ordinal)
);
CREATE TABLE IF NOT EXISTS grants (
    session_id TEXT NOT NULL REFERENCES sessions, grant_id TEXT NOT NULL, main TEXT NOT NULL,
    secondary TEXT NOT NULL, granted INTEGER NOT NULL CHECK (granted > 0), available INTEGER NOT NULL,
    PRIMARY KEY (session_id, grant_id)
);
CREATE TABLE IF NOT EXISTS recalls (
    session_id TEXT NOT NULL, grant_id TEXT NOT NULL, recall_id TEXT NOT NULL, result TEXT,
    PRIMARY KEY (session_id, grant_id), UNIQUE (session_id, recall_id),
    FOREIGN KEY (session_id, grant_id) REFERENCES grants
);
CREATE TABLE IF NOT EXISTS incoming_grants (
    session_id TEXT NOT NULL REFERENCES sessions, grant_id TEXT NOT NULL,
    granted INTEGER NOT NULL CHECK (granted > 0), closure TEXT, PRIMARY KEY (session_id, grant_id)
);
CREATE TABLE IF NOT EXISTS claims (
    session_id TEXT NOT NULL, grant_id TEXT NOT NULL, claim_id TEXT NOT NULL, station_id TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0), available INTEGER NOT NULL CHECK (available >= 0),
    PRIMARY KEY (session_id, grant_id, claim_id), FOREIGN KEY (session_id, grant_id) REFERENCES incoming_grants
);
CREATE TABLE IF NOT EXISTS admissions (
    admission_id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, station_id TEXT NOT NULL,
    segment_id TEXT NOT NULL, admission_no TEXT NOT NULL, available INTEGER NOT NULL CHECK (available >= 0),
    UNIQUE (session_id, segment_id), FOREIGN KEY (session_id, segment_id) REFERENCES segments
);
CREATE TABLE IF NOT EXISTS admission_requests (
    session_id TEXT NOT NULL REFERENCES sessions, admission_no TEXT NOT NULL,
    admission_id INTEGER NOT NULL REFERENCES admissions, PRIMARY KEY (session_id, admission_no)
);
CREATE TABLE IF NOT EXISTS revisions (
    admission_id INTEGER NOT NULL REFERENCES admissions, version INTEGER NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY (admission_id, version)
);
CREATE TABLE IF NOT EXISTS archive (
    session_id TEXT NOT NULL REFERENCES sessions, kind TEXT NOT NULL CHECK (kind IN ('release','handover')),
    record_id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (session_id, kind, record_id)
);
CREATE TABLE IF NOT EXISTS backup_requests (
    session_id TEXT NOT NULL REFERENCES sessions, release_id TEXT NOT NULL, selections TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('staged','issued','rejected')), record TEXT,
    delivered INTEGER NOT NULL DEFAULT 0 CHECK (delivered IN (0,1)),
    PRIMARY KEY (session_id, release_id)
);
'''


class PeerUnavailable(Problem):
    def __init__(self):
        super().__init__('peer_unavailable', 'The other desk could not be confirmed', 503)


def connect_db(path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


def request_json(url, operation, payload, timeout=2):
    request = Request(f'{url}/{operation}', data=json.dumps(payload).encode('utf-8'),
                      headers={'Content-Type': 'application/json'}, method='POST')
    opener = build_opener(ProxyHandler({}))
    try:
        try:
            with opener.open(request, timeout=timeout) as response:
                envelope = json.load(response)
                status = response.status
        except HTTPError as exc:
            with exc:
                envelope = json.load(exc)
                status = exc.code
        if not isinstance(envelope, dict):
            raise PeerUnavailable()
        if envelope.get('ok') is True and 'result' in envelope and status == 200:
            return envelope['result']
        if status >= 400 and {'error', 'message'} <= envelope.keys():
            raise Problem(envelope['error'], envelope['message'], status)
        raise PeerUnavailable()
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise PeerUnavailable() from exc


class DeskService:
    def __init__(self, role, peer):
        self.role = role
        self.peer_url = peer

    def _peer(self, operation, payload):
        if self.peer_url is None:
            raise PeerUnavailable()
        try:
            return request_json(self.peer_url, operation, payload)
        except Problem as exc:
            if exc.status >= 500:
                raise PeerUnavailable() from exc
            raise

    def _optional_peer(self, operation, payload):
        try:
            return self._peer(operation, payload)
        except PeerUnavailable:
            return None

    def _sync(self, operation, payload):
        return 'ready' if self._optional_peer(operation, payload) is not None else 'pending'

    def open(self, db, session_id, main, secondary, main_credit, secondary_credit, rules):
        policy = asdict(open_session(db, self.role, session_id, main, secondary, main_credit, secondary_credit, rules))
        return {'policy': policy, 'peer_sync': self._sync('_open', {'policy': policy})}

    def install_open(self, db, policy):
        return {'policy': asdict(open_session(db, self.role, **policy))}

    def ingest(self, db, session_id, batch_id, transcript):
        segments = ingest_transcript(db, session_id, batch_id, transcript)
        policy = asdict(load_session(db, session_id))
        manifest = [asdict(segment) for segment in list_segments(db, session_id)]
        sync = self._sync('_manifest', {'policy': policy, 'records': manifest})
        return {'segments': [asdict(segment) for segment in segments], 'peer_sync': sync}

    def manifest(self, db, session_id):
        require_station(db, session_id)
        return {'segments': [asdict(item) for item in list_segments(db, session_id)]}

    def install_segments(self, db, policy, records):
        opened = open_session(db, self.role, **policy)
        return install_manifest(db, opened.session_id, records)

    def grant(self, db, session_id, grant_id, amount):
        grant = asdict(grant_credit(db, session_id, grant_id, amount))
        policy = asdict(load_session(db, session_id))
        return {'grant': grant, 'peer_sync': self._sync('_grant', {'policy': policy, 'grant': grant})}

    def install_grant(self, db, policy, grant):
        opened = open_session(db, self.role, **policy)
        if grant.get('session_id') != opened.session_id:
            raise Problem('request_conflict', 'Grant is out of session')
        return register_grant(db, **grant)

    def recall(self, db, session_id, grant_id, recall_id):
        def close_remote(grant, number):
            policy = asdict(load_session(db, session_id))
            return self._optional_peer('_close-loan', {'policy': policy, 'grant': grant, 'recall_id': number})
        return recall_credit(db, session_id, grant_id, recall_id, close_remote)

    def settle(self, db, policy, grant, recall_id):
        self.install_grant(db, policy, grant)
        return close_loan(db, grant['session_id'], grant['grant_id'], recall_id)

    def observe(self, db, session_id, grant_id=None):
        with transaction(db, write=False):
            require_station(db, session_id, role='secondary')
            return {'desk': asdict(read_desk_snapshot(db, session_id)),
                    'settlement': read_loan_settlement(db, session_id, grant_id) if grant_id is not None else None}

    def status(self, db, session_id, grant_id=None):
        with transaction(db, write=False):
            if grant_id is None:
                return {'desk': asdict(read_desk_snapshot(db, session_id))}
            text_value(grant_id, 'grant_id')
            require_station(db, session_id, role='main')
            require_grant_receipt(db, session_id, grant_id)
            try:
                observation = self._optional_peer('_observe', {'session_id': session_id, 'grant_id': grant_id})
            except Problem as exc:
                if exc.code != 'unknown_session':
                    raise
                observation = None
            loan = asdict(read_loan_status(db, session_id, grant_id, observation))
            return {'loan': loan, 'desks': {'main': asdict(read_desk_snapshot(db, session_id)),
                                            'secondary': observation['desk'] if observation is not None else None}}

    def issue(self, db, session_id, release_id, segment_ids):
        def get_secondary():
            result = self._peer('_observe', {'session_id': session_id})
            return DeskSnapshot(**result['desk'])
        return issue_release(db, session_id, release_id, segment_ids, get_secondary)

    def close(self, db, session_id, handover_id):
        def get_frozen_secondary(session, handover):
            policy = asdict(load_session(db, session))
            result = self._optional_peer('_freeze', {'policy': policy, 'handover_id': handover})
            return DeskSnapshot(**result) if result is not None else None
        return close_session(db, session_id, handover_id, get_frozen_secondary)

    def freeze(self, db, policy, handover_id):
        opened = open_session(db, self.role, **policy)
        return freeze_secondary(db, opened.session_id, handover_id)

    def read(self, db, session_id, kind, record_id):
        text_value(record_id, 'record_id')
        require_station(db, session_id, role='main')
        return read_record(db, session_id, kind, record_id)

    def issue_backup(self, db, session_id, release_id, selections):
        def stage(request):
            policy = asdict(load_session(db, session_id))
            return self._optional_peer('_backup-stage', {'policy': policy, 'request': request})

        def get_secondary():
            result = self._optional_peer('_observe', {'session_id': session_id})
            return DeskSnapshot(**result['desk']) if result is not None else None

        def deliver(request):
            policy = asdict(load_session(db, session_id))
            return self._optional_peer('_backup-commit', {'policy': policy, 'request': request})

        return request_backup(db, session_id, release_id, selections, stage, get_secondary, deliver)

    def read_backup(self, db, session_id, release_id):
        text_value(release_id, 'release_id')
        require_station(db, session_id)
        return read_backup_record(db, session_id, release_id)

    def stage_backup(self, db, policy, request):
        opened = open_session(db, self.role, **policy)
        return install_backup_stage(db, opened.session_id, request)

    def commit_backup(self, db, policy, request):
        opened = open_session(db, self.role, **policy)
        return install_backup_commit(db, opened.session_id, request)

    def dispatch(self, db, operation, payload):
        shared = {'admit': admit_segment, 'correct': submit_correction, 'manifest': self.manifest,
                  'status': self.status, 'read-backup': self.read_backup}
        main = {'open': self.open, 'ingest': self.ingest, 'grant': self.grant, 'recall': self.recall,
                'issue': self.issue, 'close': self.close, 'read': self.read,
                'issue-backup': self.issue_backup}
        secondary = {'claim': claim_credit, '_open': self.install_open, '_manifest': self.install_segments,
                     '_grant': self.install_grant, '_close-loan': self.settle, '_observe': self.observe,
                     '_freeze': self.freeze, '_backup-stage': self.stage_backup,
                     '_backup-commit': self.commit_backup}
        operations = shared | (main if self.role == 'main' else secondary)
        handler = operations.get(operation)
        if handler is None:
            raise Problem('unknown_operation', 'Operation is unavailable at this desk', 404)
        call = partial(handler, db)
        try:
            args = inspect.signature(call).bind(**payload)
        except TypeError as exc:
            raise Problem('invalid_request', str(exc), 400) from exc
        return call(*args.args, **args.kwargs)


class DeskRequestHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = self.headers.get('Content-Length')
            if length is None or not length.isascii() or not length.isdecimal() or len(length) > 7:
                raise Problem('invalid_request', 'Invalid request length', 400)
            if not 0 < int(length) <= 1024 * 1024:
                raise Problem('invalid_request', 'Request size must be between 1 byte and 1 MiB', 400)
            try:
                payload = json.loads(self.rfile.read(int(length)).decode('utf-8'))
            except ValueError as exc:
                raise Problem('invalid_request', 'Body must be UTF-8 JSON', 400) from exc
            if not isinstance(payload, dict):
                raise Problem('invalid_request', 'JSON body must be an object', 400)
            with closing(connect_db(self.server.db_path)) as db:
                result = self.server.service.dispatch(db, self.path.lstrip('/'), payload)
            if is_dataclass(result):
                result = asdict(result)
            status, envelope = 200, {'ok': True, 'result': result}
        except Problem as exc:
            status, envelope = exc.status, {'ok': False, 'error': exc.code, 'message': str(exc)}
        except sqlite3.Error as exc:
            self.log_error('database operation failed: %s', exc)
            status = 500
            envelope = {'ok': False, 'error': 'storage_error', 'message': 'Database operation failed'}
        content = json.dumps(envelope, ensure_ascii=False).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            return

    def log_request(self, code='-', size='-'):
        pass


def serve_desk(role, db_path, port=0, peer=None):
    with closing(connect_db(db_path)) as db:
        db.executescript(SCHEMA)
    with ThreadingHTTPServer(('127.0.0.1', port), DeskRequestHandler) as server:
        server.db_path = db_path
        server.service = DeskService(role, peer)
        print(server.server_port, flush=True)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description='Run a loopback caption review desk')
    parser.add_argument('--role', required=True, choices=('main', 'secondary'))
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--peer')
    args = parser.parse_args()
    if args.peer is not None:
        peer = urlsplit(args.peer)
        try:
            valid = (peer.scheme == 'http' and peer.hostname == '127.0.0.1' and peer.port is not None
                     and peer.netloc == f'127.0.0.1:{peer.port}' and not (peer.path or peer.query or peer.fragment))
        except ValueError:
            valid = False
        if not valid:
            parser.error('--peer must be a loopback HTTP origin with a port')
    try:
        serve_desk(args.role, args.db, args.port, args.peer)
    except KeyboardInterrupt:
        return


if __name__ == '__main__':
    main()
