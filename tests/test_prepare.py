from tests.support import DeskCase


class PreparationTests(DeskCase):
    def test_fixed_segments(self):
        original = self.open()
        self.assertEqual(original['peer_sync'], 'ready')
        saved = self.ingest()
        self.assertEqual(saved['peer_sync'], 'ready')
        actual = [(item['segment_id'], item['start_ms'], item['end_ms'],
                   [source['source_id'] for source in item['sources']]) for item in saved['segments']]
        self.assertEqual(actual, [('P1', 0, 800, ['S1', 'S2']), ('P2', 900, 1300, ['S3']),
                                  ('P3', 1450, 1950, ['S4']), ('P4', 1950, 2200, ['S5'])])
        admission = self.admit('main', 'P1', 'A1')
        revision = self.correct('main', admission, '欢迎来到榕桥公益直播。')
        for role in ('main', 'secondary'):
            self.desks.restart(role)
        self.assertEqual(self.open(), original)
        self.assertEqual(self.ingest(), saved)
        self.assertEqual(self.desk('main')['available'], 3)
        self.assertEqual(self.desk('main')['admissions'][0]['revision'],
                         {'version': revision['version'], 'text': revision['text']})
        self.assertEqual(self.local('secondary', 'manifest')['segments'], saved['segments'])
        self.assertEqual(self.ingest(batch_id='empty', transcript=[])['segments'], [])
        self.assertEqual(self.local('main', 'manifest')['segments'], saved['segments'])
        self.rejects('request_conflict', self.open, main_credit=5)
        self.rejects('invalid_request', self.open, rules={'window_ms': True})

    def test_window_span_and_stable_order(self):
        self.open()
        transcript = [
            {'source_id': 'late', 'start_ms': 100, 'end_ms': 900, 'text': '止。'},
            {'source_id': 'long', 'start_ms': 2000, 'end_ms': 3001, 'text': '长'},
            {'source_id': 'first', 'start_ms': 0, 'end_ms': 0, 'text': '起'},
            {'source_id': 'tie', 'start_ms': 0, 'end_ms': 0, 'text': '接'},
            {'source_id': 'inside', 'start_ms': 2100, 'end_ms': 2200, 'text': '另句。'},
        ]
        result = self.ingest(batch_id='bounds', transcript=transcript)['segments']
        self.assertEqual([(item['start_ms'], item['end_ms'], item['text']) for item in result],
                         [(0, 900, '起接止。'), (2000, 3001, '长'), (2100, 2200, '另句。')])
        self.assertEqual([source['source_id'] for source in result[0]['sources']], ['first', 'tie', 'late'])
        earlier = [{'source_id': 'new', 'start_ms': 0, 'end_ms': 0, 'text': '补录。'}]
        self.assertEqual(self.ingest(batch_id='later-arrival', transcript=earlier)['segments'][0]['segment_id'], 'P4')
        self.assertEqual([item['segment_id'] for item in self.local('secondary', 'manifest')['segments']],
                         ['P1', 'P4', 'P2', 'P3'])
        self.rejects('request_conflict', self.ingest, batch_id='bounds', transcript=list(reversed(transcript)))

    def test_invalid_window(self):
        first = self.prepared()
        prefix = {'source_id': 'new', 'start_ms': 3000, 'end_ms': 3100, 'text': '下一组。'}
        suffix = {'source_id': 'bad', 'start_ms': 3200, 'end_ms': 3100, 'text': '待修。'}
        self.rejects('invalid_window', self.ingest, batch_id='mixed', transcript=[prefix, suffix])
        for bad in ({'start_ms': True}, {'start_ms': -1}, {'end_ms': 3100.5}):
            self.rejects('invalid_request', self.ingest, batch_id='mixed', transcript=[prefix, suffix | bad])
        del suffix['end_ms']
        self.rejects('invalid_transcript', self.ingest, batch_id='mixed', transcript=[prefix, suffix])
        self.desks.restart('main')
        self.assertEqual(self.local('main', 'manifest')['segments'], first)
        self.assertEqual(self.local('secondary', 'manifest')['segments'], first)
        repaired = self.ingest(batch_id='mixed', transcript=[prefix, suffix | {'end_ms': 3300}])['segments']
        self.assertEqual([item['segment_id'] for item in repaired], ['P5', 'P6'])
        self.assertEqual(self.local('secondary', 'manifest')['segments'][4:], repaired)
