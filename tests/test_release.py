import sqlite3
from contextlib import closing

from tests.support import DeskCase


class ReleaseTests(DeskCase):
    def test_caption_order(self):
        self.prepared()
        self.grant()
        self.claim()
        secondary = self.admit('secondary', 'P2', 'S-A')
        self.correct('secondary', secondary, '副台校定。')
        primary = self.admit('main', 'P1', 'M-A')
        self.correct('main', primary, '主台校定。')
        published = self.issue('B1', 'P2', 'P1')
        lines = [(line['segment_id'], line['station_id'], line['text'], line['version'], line['start_ms'],
                  line['end_ms'], [source['source_id'] for source in line['sources']]) for line in published['lines']]
        self.assertEqual(lines, [('P1', 'M', '主台校定。', 1, 0, 800, ['S1', 'S2']),
                                 ('P2', 'S', '副台校定。', 1, 900, 1300, ['S3'])])
        self.assertEqual(self.read('release', 'B1'), published)

    def test_time_ties_use_numeric_segment_order(self):
        self.open()
        transcript = [{'source_id': f'T{index}', 'start_ms': 10, 'end_ms': 10, 'text': f'第{index}句。'}
                      for index in range(1, 12)]
        self.ingest(transcript=transcript)
        for segment in ('P10', 'P2'):
            admission = self.admit('main', segment, f'admit-{segment}')
            self.correct('main', admission, f'改{segment}。')
        lines = self.issue('ties', 'P10', 'P2')['lines']
        self.assertEqual([(line['segment_id'], line['sources'][0]['source_id']) for line in lines],
                         [('P2', 'T2'), ('P10', 'T10')])

    def test_frozen_revision_and_station_priority(self):
        self.prepared(secondary_credit=1)
        primary = self.admit('main', 'P1', 'M-A')
        secondary = self.admit('secondary', 'P1', 'S-A')
        self.correct('secondary', secondary, '副台版本。')
        self.correct('main', primary, '主台初版。')
        initial = self.issue('B1', 'P1')
        self.assertEqual((initial['lines'][0]['station_id'], initial['lines'][0]['text']), ('M', '主台初版。'))
        self.correct('main', primary, '主台新版。')
        self.rejects('invalid_request', self.correct, 'main', primary, ' ')
        self.admit('main', 'P3', 'M-C')
        self.rejects('needs_revision', self.issue, 'B2', 'P1', 'P3')
        self.desks.restart('main')
        self.assertEqual(self.read('release', 'B1'), initial)
        self.assertEqual(self.issue('B1', 'P1'), initial)
        self.rejects('request_conflict', self.issue, 'B1', 'P3')
        self.rejects('unknown_record', self.read, 'release', 'B2')
        latest = self.issue('B3', 'P1')['lines'][0]
        self.assertEqual((latest['text'], latest['version']), ('主台新版。', 2))
        self.assertEqual(latest['sources'], initial['lines'][0]['sources'])

    def test_missing_revision(self):
        self.prepared()
        ready = self.admit('main', 'P1', 'M-A')
        self.correct('main', ready, '可播段。')
        published = self.issue('B1', 'P1')
        self.admit('main', 'P3', 'M-C')
        self.rejects('needs_revision', self.issue, 'B2', 'P3', 'P1')
        self.rejects('unknown_record', self.read, 'release', 'B2')
        self.rejects('unknown_segment', self.issue, 'B3', 'P999')
        self.rejects('unknown_admission', self.call, 'main', 'correct', station_id='M', admission_id=99, text='无')
        self.assertEqual(self.read('release', 'B1'), published)

    def test_failed_commit_leaves_no_publication(self):
        self.prepared()
        ready = self.admit('main', 'P1', 'M-A')
        self.correct('main', ready, '正式稿。')
        old = self.issue('B1', 'P1')
        with closing(sqlite3.connect(self.desks.db_path('main'))) as db:
            db.executescript('''
                CREATE TABLE test_release_parent (value INTEGER PRIMARY KEY);
                CREATE TABLE test_release_guard (
                    value INTEGER REFERENCES test_release_parent(value) DEFERRABLE INITIALLY DEFERRED
                );
                CREATE TRIGGER test_fail_b2 AFTER INSERT ON archive
                WHEN NEW.kind = 'release' AND NEW.record_id = 'B2'
                BEGIN INSERT INTO test_release_guard VALUES (1); END;
            ''')
        error = self.rejects('storage_error', self.issue, 'B2', 'P1')
        self.assertEqual(error.status, 500)
        self.rejects('unknown_record', self.read, 'release', 'B2')
        self.assertEqual(self.read('release', 'B1'), old)
        with closing(sqlite3.connect(self.desks.db_path('main'))) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM test_release_guard').fetchone()[0], 0)
            db.execute('DROP TRIGGER test_fail_b2')
        self.desks.restart('main')
        self.assertEqual(self.issue('B2', 'P1')['lines'], old['lines'])
