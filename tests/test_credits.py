from session.stations import Problem
from tests.support import DeskCase


class CreditTests(DeskCase):
    def test_partial_claim(self):
        self.prepared()
        original_grant = self.grant()
        self.assertEqual(original_grant['available'], 1)
        self.desks.restart('main')
        self.assertEqual(self.grant(), original_grant)
        self.rejects('request_conflict', self.grant, 2)
        self.rejects('insufficient_credit', self.grant, 2, 'unfunded')
        self.assertEqual(self.desk('main')['available'], 1)
        self.assertEqual(self.claim()['available'], 1)
        self.desks.stop('main')
        self.desks.restart('secondary')
        self.rejects('unknown_segment', self.admit, 'secondary', 'P99', 'missing')
        admission = self.admit('secondary', 'P2', 'S-A')
        self.assertEqual(admission['available'], 0)
        self.assertEqual(self.admit('secondary', 'P2', 'S-A'), admission)
        self.rejects('insufficient_credit', self.admit, 'secondary', 'P1', 'S-B')
        self.assertEqual([item['segment_id'] for item in self.desk('secondary')['admissions']], ['P2'])
        self.desks.start('main')
        self.assertEqual(self.admit('main', 'P1', 'M-A')['available'], 0)
        self.rejects('insufficient_credit', self.admit, 'main', 'P3', 'M-B')

    def test_same_segment_has_one_debit_and_alias_binding(self):
        self.prepared(secondary_credit=1)
        self.grant()
        self.claim()
        self.desks.stop('main')
        original = self.admit('secondary', 'P1', 'S-A')
        self.assertEqual(original['available'], 1)
        self.assertEqual(self.admit('secondary', 'P1', 'alias'), original)
        self.rejects('request_conflict', self.admit, 'secondary', 'P2', 'alias')
        self.assertEqual(self.admit('secondary', 'P2', 'S-B')['available'], 0)
        self.assertEqual(self.desk('secondary')['used'], 2)

    def test_overclaim(self):
        self.prepared()
        self.grant()
        original = self.claim(amount=2)
        self.admit('secondary', 'P2', 'S-A')
        self.rejects('overclaim', self.claim, 'Q2', 2)
        self.rejects('invalid_request', self.claim, 'bool', True)
        self.assertEqual(self.claim(amount=2), original)
        self.assertEqual(self.desk('main')['available'], 1)
        self.assertEqual(self.desk('secondary')['available'], 1)
        loan = self.loan()['loan']
        self.assertEqual((loan['claimed'], loan['outstanding'], loan['returned']), (2, 1, 0))

    def test_recall_race(self):
        for second_first in (True, False):
            with self.subTest(second_first=second_first):
                self.session_id = f'ordering-{second_first}'
                self.prepared()
                self.grant()
                first = self.claim()
                self.admit('secondary', 'P2', 'S-A')
                gate, second = self.desks.hold_request('secondary', 'claim', session_id=self.session_id,
                                                        grant_id='G', claim_id='Q2', amount=1)
                if second_first:
                    gate.release.set()
                    accepted = second.result(timeout=6)
                    self.assertEqual(accepted['available'], 1)
                confirmed = self.recall()
                expected = (2, 1, 2) if second_first else (1, 2, 3)
                self.assertEqual((confirmed['closure']['claimed'], confirmed['returned'], confirmed['available']),
                                 expected)
                if second_first:
                    self.assertEqual(self.claim('Q2'), accepted)
                else:
                    gate.release.set()
                    with self.assertRaises(Problem) as late:
                        second.result(timeout=6)
                    self.assertEqual(late.exception.code, 'loan_closed')
                    self.rejects('loan_closed', self.claim, 'Q2')
                self.assertEqual(self.claim(), first)
                self.rejects('request_conflict', self.claim, 'Q1', 2)
                proof = self.loan()
                self.assertEqual([claim['claim_id'] for claim in proof['loan']['claims']],
                                 ['Q1', 'Q2'] if second_first else ['Q1'])
                self.assertEqual(proof['desks']['secondary']['available'], int(second_first))
                self.assertEqual(proof['desks']['main']['available'], expected[2])

    def test_lost_close(self):
        self.prepared()
        self.grant()
        self.lose_claim_reply()
        actual_work = self.admit('secondary', 'P2', 'S-A')
        self.assertEqual(actual_work['available'], 0)
        gate = self.desks.drop_reply('secondary', '_close-loan', recall_id='R1')
        pending = self.recall()
        self.assertTrue(gate.arrived.is_set())
        self.assertEqual((pending['state'], pending['available'], pending['returned']), ('pending', 1, 0))
        self.assertEqual(self.desk('main')['available'], 1)
        observed = self.loan()['loan']
        self.assertEqual((observed['state'], observed['claimed'], observed['returned']), ('pending', 1, 0))
        self.desks.restart('main')
        self.desks.restart('secondary')
        result = self.recall()
        self.assertEqual((result['state'], result['returned'], result['available']), ('confirmed', 2, 3))
        self.assertEqual(result['closure']['claimed'], 1)
        self.assertEqual(self.recall(), result)
        self.rejects('request_conflict', self.recall, 'R2')
        self.rejects('loan_closed', self.claim, 'Q2')
        self.assertEqual(self.claim()['amount'], 1)
        self.assertEqual(self.desk('main')['available'], 3)
        self.assertEqual(self.desk('secondary')['available'], 0)
        self.assertEqual(self.desk('secondary')['admissions'][0]['admission_id'], actual_work['admission_id'])
        self.assertEqual(self.correct('secondary', actual_work, '接下来，请看河岸。')['version'], 1)
        shift = self.local('main', 'close', handover_id='H1')
        self.assertEqual((shift['loans'][0]['claimed'], shift['loans'][0]['returned']), (1, 2))
        self.assertEqual([(entry['station_id'], entry['segment_id']) for entry in shift['in_progress']], [('S', 'P2')])

    def test_recall_during_disconnection_keeps_original_grant(self):
        self.prepared()
        self.desks.stop('secondary')
        missing_delivery = self.local('main', 'grant', grant_id='G', amount=3)
        self.assertEqual(missing_delivery['peer_sync'], 'pending')
        self.assertEqual(self.recall()['state'], 'pending')
        self.assertEqual(self.desk('main')['available'], 1)
        status = self.loan()
        self.assertIsNone(status['loan']['claimed'])
        self.assertIsNone(status['desks']['secondary'])
        self.rejects('unknown_grant', self.loan, 'missing')
        self.desks.start('secondary')
        self.assertEqual(self.recall()['returned'], 3)
        self.assertEqual(self.desk('main')['available'], 4)
        self.assertEqual(self.grant(), missing_delivery['grant'])
        self.rejects('loan_closed', self.claim)

    def test_recall_identifier_cannot_move_to_another_loan(self):
        self.prepared()
        self.grant(1, 'G')
        self.grant(1, 'G2')
        self.assertEqual(self.recall()['returned'], 1)
        self.rejects('request_conflict', self.recall, 'R1', 'G2')
        self.assertEqual(self.loan('G2')['loan']['outstanding'], 1)
        self.assertEqual(self.recall('R2', 'G2')['returned'], 1)
        self.assertEqual(self.desk('main')['available'], 4)
