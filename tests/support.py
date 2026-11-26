import http.client
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from session.runtime import PeerUnavailable, request_json
from session.stations import Problem


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / 'examples' / 'rongqiao.json'


class Gate:
    def __init__(self, operation, mode, match):
        self.operation = operation
        self.mode = mode
        self.match = match
        self.arrived = threading.Event()
        self.release = threading.Event()


class RelayHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        target, gate = self.server.route(self.path, json.loads(body))
        if gate is not None:
            gate.arrived.set()
            if gate.mode == 'hold' and not gate.release.wait(10):
                self.disconnect()
                return
        if target is None:
            self.disconnect()
            return
        connection = http.client.HTTPConnection('127.0.0.1', target, timeout=5)
        try:
            connection.request('POST', self.path, body, {'Content-Type': 'application/json'})
            upstream = connection.getresponse()
            result = upstream.read()
            if gate is not None and gate.mode == 'drop':
                self.disconnect()
                return
            self.send_response(upstream.status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(result)))
            self.end_headers()
            self.wfile.write(result)
        except (OSError, http.client.HTTPException):
            self.disconnect()
        finally:
            connection.close()

    def disconnect(self):
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def log_request(self, code='-', size='-'):
        pass


class Relay(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(('127.0.0.1', 0), RelayHandler)
        self.target = None
        self.gates = []
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_port}'

    def point_at(self, port):
        with self.lock:
            self.target = port

    def arm(self, operation, mode, **match):
        gate = Gate(operation, mode, match)
        with self.lock:
            self.gates.append(gate)
        return gate

    def route(self, path, payload):
        with self.lock:
            for index, gate in enumerate(self.gates):
                if path == '/' + gate.operation and all(payload.get(key) == value for key, value in gate.match.items()):
                    return self.target, self.gates.pop(index)
            return self.target, None

    def close(self):
        self.shutdown()
        self.server_close()
        self.thread.join(timeout=5)


class Desks:
    def __init__(self):
        self.directory = tempfile.TemporaryDirectory(prefix='rongqiao-')
        self.relays = {}
        self.workers = {}
        self.gates = []
        self.executor = ThreadPoolExecutor(max_workers=2)
        try:
            for role in ('main', 'secondary'):
                self.relays[role] = Relay()
            for role in self.relays:
                self.start(role)
        except BaseException:
            self.close()
            raise

    def db_path(self, role):
        return Path(self.directory.name) / f'{role}.sqlite'

    def start(self, role):
        peer = 'secondary' if role == 'main' else 'main'
        argv = [sys.executable, '-B', '-m', 'session.runtime', '--role', role,
                '--db', str(self.db_path(role)), '--peer', self.relays[peer].url]
        process = subprocess.Popen(argv, cwd=ROOT, text=True, stdout=subprocess.PIPE)
        self.workers[role] = process
        try:
            port = int(process.stdout.readline().strip())
            self.relays[role].point_at(port)
        finally:
            process.stdout.close()

    def stop(self, role):
        self.relays[role].point_at(None)
        process = self.workers.pop(role, None)
        if process is not None:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def restart(self, role):
        self.stop(role)
        self.start(role)

    def call(self, role, operation, **payload):
        return request_json(self.relays[role].url, operation, payload, timeout=12)

    def drop_reply(self, role, operation, **match):
        return self.relays[role].arm(operation, 'drop', **match)

    def hold_request(self, role, operation, **payload):
        gate = self.relays[role].arm(operation, 'hold', **payload)
        self.gates.append(gate)
        result = self.executor.submit(self.call, role, operation, **payload)
        if not gate.arrived.wait(5):
            gate.release.set()
            if result.done():
                result.result()
            raise AssertionError(f'Request did not reach relay: {operation}')
        return gate, result

    def close(self):
        for gate in self.gates:
            gate.release.set()
        self.executor.shutdown(wait=True)
        for role, relay in self.relays.items():
            self.stop(role)
            relay.close()
        self.directory.cleanup()


def sample():
    return json.loads(SAMPLE.read_text(encoding='utf-8'))


class DeskCase(unittest.TestCase):
    def setUp(self):
        self.desks = Desks()
        self.addCleanup(self.desks.close)
        self.session_id = 'rongqiao'

    def call(self, role, operation, **payload):
        return self.desks.call(role, operation, **payload)

    def opening(self, **changes):
        return sample()['opening'] | {'session_id': self.session_id} | changes

    def open(self, **changes):
        return self.call('main', 'open', **self.opening(**changes))

    def ingest(self, **changes):
        data = sample()
        fields = {'session_id': self.session_id, 'batch_id': data['batch_id'], 'transcript': data['transcript']}
        return self.call('main', 'ingest', **(fields | changes))

    def prepared(self, **changes):
        self.open(**changes)
        return self.ingest()['segments']

    def local(self, role, operation, **payload):
        return self.call(role, operation, session_id=self.session_id, **payload)

    def grant(self, amount=3, grant_id='G'):
        return self.local('main', 'grant', grant_id=grant_id, amount=amount)['grant']

    def claim(self, claim_id='Q1', amount=1, grant_id='G'):
        return self.local('secondary', 'claim', grant_id=grant_id, claim_id=claim_id, amount=amount)

    def recall(self, recall_id='R1', grant_id='G'):
        return self.local('main', 'recall', grant_id=grant_id, recall_id=recall_id)

    def loan(self, grant_id='G'):
        return self.local('main', 'status', grant_id=grant_id)

    def desk(self, role):
        return self.local(role, 'status')['desk']

    def admit(self, role, segment_id, admission_no):
        return self.local(role, 'admit', station_id={'main': 'M', 'secondary': 'S'}[role],
                          segment_id=segment_id, admission_no=admission_no)

    def correct(self, role, admission, text):
        return self.call(role, 'correct', station_id=admission['station_id'],
                         admission_id=admission['admission_id'], text=text)

    def issue(self, release_id, *segment_ids):
        return self.local('main', 'issue', release_id=release_id, segment_ids=list(segment_ids))

    def read(self, kind, record_id):
        return self.local('main', 'read', kind=kind, record_id=record_id)

    def rejects(self, code, operation, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            operation(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def lose_claim_reply(self):
        gate = self.desks.drop_reply('secondary', 'claim', claim_id='Q1')
        with self.assertRaises(PeerUnavailable):
            self.claim()
        self.assertTrue(gate.arrived.is_set())
