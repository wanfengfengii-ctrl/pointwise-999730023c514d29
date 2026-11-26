from tests.support import DeskCase


class HandoverTests(DeskCase):
    def test_final_shift(self):
        self.prepared()
        self.grant()
        self.claim(amount=2)
        secondary = self.admit('secondary', 'P2', 'S-A')
        self.assertEqual(self.recall()['returned'], 1)
        primary = self.admit('main', 'P1', 'M-A')
        waiting = self.admit('main', 'P3', 'M-C')
        self.correct('main', primary, '主台已播。')
        self.correct('main', waiting, '主台待播。')
        first_release = self.issue('B1', 'P1')
        shift = self.local('main', 'close', handover_id='H1')
        self.assertEqual(shift['state'], 'closed')
        self.assertEqual(shift['credit_totals'], {'granted': 3, 'claimed': 2, 'returned': 1,
                                                  'outstanding': 0, 'available': 1, 'used': 3})
        main, aux = shift['desks']
        self.assertEqual((main['available'], main['used'], aux['available'], aux['used']), (0, 2, 1, 1))
        self.assertEqual([item['segment_id'] for item in aux['admissions']], ['P2'])
        self.assertEqual([(item['segment_id'], item['phase']) for item in shift['in_progress']],
                         [('P3', 'awaiting_release'), ('P2', 'awaiting_revision')])
        self.assertEqual(shift['publications'], [first_release])
        self.assertEqual(shift['publications'][0]['lines'][0]['sources'][1]['source_id'], 'S2')
        self.assertEqual(len(self.local('main', 'manifest')['segments']), 4)
        for role in ('main', 'secondary'):
            self.desks.restart(role)
        self.assertEqual(self.read('handover', 'H1'), shift)
        self.assertEqual(self.local('main', 'close', handover_id='H1'), shift)
        self.assertEqual(self.read('release', 'B1'), first_release)
        self.assertEqual(self.claim(amount=2)['amount'], 2)
        self.assertEqual(self.admit('secondary', 'P2', 'S-A'), secondary)
        self.rejects('session_closed', self.correct, 'secondary', secondary, '关场后')
        self.rejects('session_closed', self.admit, 'secondary', 'P4', 'S-B')
        self.rejects('request_conflict', self.local, 'main', 'close', handover_id='H2')

    def test_pending_loan_leaves_session_available(self):
        self.prepared()
        self.grant()
        self.claim()
        self.desks.drop_reply('secondary', '_close-loan', recall_id='R1')
        self.assertEqual(self.recall()['state'], 'pending')
        pending = self.local('main', 'close', handover_id='H1')
        self.assertEqual((pending['state'], pending['grant_ids']), ('pending', ['G']))
        self.rejects('unknown_record', self.read, 'handover', 'H1')
        self.admit('main', 'P1', 'M-A')
        self.admit('secondary', 'P2', 'S-A')
        self.assertEqual(self.recall()['available'], 2)
        shift = self.local('main', 'close', handover_id='H1')
        self.assertEqual(shift['state'], 'closed')
        self.assertEqual(shift['credit_totals']['used'], 2)

    def test_lost_final_snapshot_can_resume_the_same_handover(self):
        self.prepared(secondary_credit=1)
        self.admit('secondary', 'P2', 'S-A')
        self.desks.drop_reply('secondary', '_freeze', handover_id='H1')
        pending = self.local('main', 'close', handover_id='H1')
        self.assertEqual((pending['state'], pending['reason']), ('pending', 'secondary_unconfirmed'))
        self.rejects('unknown_record', self.read, 'handover', 'H1')
        self.rejects('close_pending', self.admit, 'main', 'P1', 'M-A')
        for role in ('main', 'secondary'):
            self.desks.restart(role)
        shift = self.local('main', 'close', handover_id='H1')
        self.assertEqual(shift['state'], 'closed')
        self.assertEqual([(item['station_id'], item['segment_id']) for item in shift['in_progress']], [('S', 'P2')])
