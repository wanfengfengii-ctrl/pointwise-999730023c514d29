import json
import unittest

from tests.support import DeskCase, sample


class RongqiaoDemo(DeskCase):
    show_scenario = False

    def test_day_of_broadcast(self):
        segments = self.prepared()
        expected = [['P1', 0, 800, ['S1', 'S2']], ['P2', 900, 1300, ['S3']],
                    ['P3', 1450, 1950, ['S4']], ['P4', 1950, 2200, ['S5']]]
        actual = [[item['segment_id'], item['start_ms'], item['end_ms'],
                   [source['source_id'] for source in item['sources']]] for item in segments]
        self.assertEqual(actual, expected)
        self.assertEqual(self.grant()['available'], 1)
        self.lose_claim_reply()
        second = self.admit('secondary', 'P2', 'S-A')
        self.desks.drop_reply('secondary', '_close-loan', recall_id='R1')
        pending = self.recall()
        self.assertEqual((pending['state'], pending['available']), ('pending', 1))
        self.desks.restart('main')
        self.desks.restart('secondary')
        confirmed = self.recall()
        self.assertEqual((confirmed['available'], confirmed['returned']), (3, 2))
        self.rejects('loan_closed', self.claim, 'Q2')
        self.assertEqual(self.claim()['amount'], 1)
        self.correct('secondary', second, '接下来，请关注河岸。')
        first = self.admit('main', 'P1', 'M-A')
        self.correct('main', first, '欢迎来到榕桥。')
        self.admit('main', 'P3', 'M-B')
        issued = self.issue('B1', 'P2', 'P1')
        self.rejects('needs_revision', self.issue, 'B2', 'P3', 'P1')
        self.assertEqual(self.read('release', 'B1'), issued)
        shift = self.local('main', 'close', handover_id='H1')
        self.desks.restart('main')
        read_back = self.read('handover', 'H1')
        self.assertEqual(read_back, shift)
        self.assertEqual(self.read('release', 'B1'), issued)
        downstream_expected = {
            'caption': [['P1', '欢迎来到榕桥。', ['S1', 'S2']], ['P2', '接下来，请关注河岸。', ['S3']]],
            'desks': [['M', 1, ['P1', 'P3']], ['S', 0, ['P2']]],
            'loan': [1, 2], 'in_progress': [['M', 'P3', 'awaiting_revision']], 'releases': ['B1'],
        }
        downstream_actual = {
            'caption': [[line['segment_id'], line['text'], [source['source_id'] for source in line['sources']]]
                        for line in issued['lines']],
            'desks': [[desk['station_id'], desk['available'], [item['segment_id'] for item in desk['admissions']]]
                      for desk in read_back['desks']],
            'loan': [read_back['loans'][0]['claimed'], read_back['loans'][0]['returned']],
            'in_progress': [[item['station_id'], item['segment_id'], item['phase']]
                            for item in read_back['in_progress']],
            'releases': [item['release_id'] for item in read_back['publications']],
        }
        self.assertEqual(downstream_actual, downstream_expected)
        self.assertEqual(read_back['credit_totals']['available'] + read_back['credit_totals']['used'], 4)
        if self.show_scenario:
            print('POINTWISE_SCENARIO ' + json.dumps({
                'case_id': 'v8.actual_desk_work',
                'input': sample() | {'grant': 3, 'claim': 1, 'admit': [['S', 'P2'], ['M', 'P1'], ['M', 'P3']],
                                     'requested_release_order': ['P2', 'P1']},
                'expected': expected, 'actual': actual,
                'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
                'code_paths': ['segments/grouping.py', 'segments/manifest.py', 'review_desk/claims.py',
                               'review_desk/admission.py', 'lending/recall.py', 'release/compose.py',
                               'session/closing.py', 'release/handover.py'],
                'oracle': '手算 S1 至 S5 的段跨度及句界。主台 4-3+2-2=1，副台 0+1-1=0。按实际接段号及正式校改核对稿件和交班。',
            }, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    RongqiaoDemo.show_scenario = True
    unittest.main()
