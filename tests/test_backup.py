import json
import unittest

from tests.support import DeskCase


def selection(correction):
    return {key: correction[key] for key in ('segment_id', 'station_id', 'admission_id', 'version')}


class BackupCase(DeskCase):
    def prepare_corrections(self):
        self.prepared()
        self.assertEqual(self.grant(3)['available'], 1)
        self.assertEqual(self.claim(amount=2)['amount'], 2)
        self.assertEqual(self.recall()['returned'], 1)
        corrections = {}
        for role, segment_id, text in (
            ('main', 'P1', '欢迎来到榕桥。'),
            ('secondary', 'P2', '接下来请关注河岸。'),
            ('secondary', 'P3', '请看河岸。'),
        ):
            admitted = self.admit(role, segment_id, f'{role}-{segment_id}')
            corrections[segment_id] = self.correct(role, admitted, text)
        return corrections

    def issue_backup(self, release_id, *selections):
        return self.local('main', 'issue-backup', release_id=release_id, selections=list(selections))

    def read_backup(self, role, release_id):
        return self.local(role, 'read-backup', release_id=release_id)

    def pending_of(self, release_id):
        return {'state': 'pending', 'session_id': self.session_id, 'release_id': release_id}


class BackupFlowTests(BackupCase):
    def test_same_text_correction_returns_the_selection(self):
        corrections = self.prepare_corrections()
        first = [selection(corrections['P2']), selection(corrections['P1'])]
        self.desks.stop('secondary')
        pending = self.issue_backup('backup-1', *first)
        self.assertEqual(pending, self.pending_of('backup-1'))
        self.assertEqual(self.read_backup('main', 'backup-1'), pending)
        self.desks.start('secondary')
        repeated = self.correct('secondary', corrections['P2'], corrections['P2']['text'])
        self.assertEqual(repeated['version'], 2)
        self.rejects('selection_stale', self.issue_backup, 'backup-1', *first)
        self.rejects('backup_rejected', self.read_backup, 'main', 'backup-1')
        self.assertEqual(self.read_backup('secondary', 'backup-1'), self.pending_of('backup-1'))
        self.rejects('backup_rejected', self.issue_backup, 'backup-1', *first)
        self.rejects('request_conflict', self.issue_backup, 'backup-1',
                     selection(repeated), selection(corrections['P1']))
        issued = self.issue_backup('backup-2', selection(repeated), selection(corrections['P1']))
        self.assertEqual((issued['state'], issued['session_id'], issued['release_id']),
                         ('issued', self.session_id, 'backup-2'))
        lines = [[line['segment_id'], line['station_id'], line['admission_id'], line['version'],
                  (line['start_ms'], line['end_ms']), line['batch_id'],
                  [source['source_id'] for source in line['sources']], line['text']]
                 for line in issued['lines']]
        self.assertEqual(lines, [
            ['P1', 'M', corrections['P1']['admission_id'], 1, (0, 800), 'morning', ['S1', 'S2'], '欢迎来到榕桥。'],
            ['P2', 'S', repeated['admission_id'], 2, (900, 1300), 'morning', ['S3'], '接下来请关注河岸。'],
        ])
        for role in ('main', 'secondary'):
            self.assertEqual(self.read_backup(role, 'backup-2'), issued)

    def test_pending_window_resume_and_independent_claims(self):
        corrections = self.prepare_corrections()
        chosen = [selection(corrections['P2']), selection(corrections['P1'])]
        self.desks.drop_reply('secondary', '_backup-stage')
        pending = self.issue_backup('backup-1', *chosen)
        self.assertEqual(pending, self.pending_of('backup-1'))
        self.assertEqual(self.read_backup('main', 'backup-1'), pending)
        self.assertEqual(self.read_backup('secondary', 'backup-1'), pending)
        self.assertEqual(self.correct('secondary', corrections['P3'], '请看河岸新貌。')['version'], 2)
        self.rejects('backup_pending', self.correct, 'secondary', corrections['P2'], '另一版。')
        self.rejects('backup_pending', self.correct, 'main', corrections['P1'], '另一版。')
        closing = self.local('main', 'close', handover_id='H1')
        self.assertEqual((closing['state'], closing['reason'], closing['grant_ids']),
                         ('pending', 'backup_pending', []))
        issued = self.issue_backup('backup-1', *chosen)
        self.assertEqual(issued['state'], 'issued')
        self.assertEqual([line['segment_id'] for line in issued['lines']], ['P1', 'P2'])
        self.assertEqual([line['version'] for line in issued['lines']], [1, 1])
        self.desks.stop('main')
        self.assertEqual(self.read_backup('secondary', 'backup-1'), issued)
        self.desks.start('main')
        self.desks.stop('secondary')
        self.assertEqual(self.read_backup('main', 'backup-1'), issued)
        self.desks.start('secondary')
        self.desks.restart('secondary')
        self.assertEqual(self.correct('secondary', corrections['P3'], '再看一眼河岸。')['version'], 3)
        self.assertEqual(self.correct('main', corrections['P1'], '欢迎来到榕桥，新版。')['version'], 2)
        self.assertEqual(self.read_backup('main', 'backup-1'), issued)
        self.assertEqual(self.read_backup('secondary', 'backup-1'), issued)
        self.assertEqual(self.issue_backup('backup-1', *chosen), issued)
        shift = self.local('main', 'close', handover_id='H1')
        self.assertEqual(shift['state'], 'closed')
        self.assertEqual(self.read_backup('main', 'backup-1'), issued)
        self.assertEqual(self.read_backup('secondary', 'backup-1'), issued)

    def test_decided_side_serves_local_script_while_delivery_unconfirmed(self):
        corrections = self.prepare_corrections()
        chosen = [selection(corrections['P2']), selection(corrections['P1'])]
        self.desks.drop_reply('secondary', '_backup-commit')
        pending = self.issue_backup('backup-1', *chosen)
        self.assertEqual(pending, self.pending_of('backup-1'))
        local = self.read_backup('main', 'backup-1')
        self.assertEqual(local['state'], 'issued')
        self.assertEqual(self.read_backup('secondary', 'backup-1'), local)
        closing = self.local('main', 'close', handover_id='H1')
        self.assertEqual((closing['state'], closing['reason']), ('pending', 'backup_pending'))
        issued = self.issue_backup('backup-1', *chosen)
        self.assertEqual(issued, local)
        shift = self.local('main', 'close', handover_id='H1')
        self.assertEqual(shift['state'], 'closed')
        self.assertEqual(self.read_backup('secondary', 'backup-1'), issued)

    def test_validation_and_conflicts(self):
        corrections = self.prepare_corrections()
        p1, p2, p3 = (selection(corrections[segment]) for segment in ('P1', 'P2', 'P3'))
        self.rejects('invalid_request', self.local, 'main', 'issue-backup', release_id='b0')
        self.rejects('invalid_selections', self.local, 'main', 'issue-backup',
                     release_id='b0', selections='nope')
        for selections in (
            [p1], [p1, p2, p3], [p1, p1],
            [dict(p1, version=0), p2], [dict(p1, admission_id='1'), p2],
            [dict(p1, extra=1), p2], [{k: v for k, v in p1.items() if k != 'version'}, p2],
            [dict(p1, station_id='S'), dict(p2, station_id='S')],
            [dict(p1, station_id='X'), p2],
            [dict(p1, segment_id='P2'), dict(p2, segment_id='P2')],
        ):
            self.rejects('invalid_selections', self.issue_backup, 'b0', *selections)
        self.rejects('unknown_backup', self.read_backup, 'main', 'nope')
        self.rejects('unknown_session', self.call, 'main', 'read-backup',
                     session_id='nope', release_id='nope')
        self.rejects('unknown_operation', self.local, 'secondary', 'issue-backup',
                     release_id='b0', selections=[p2, p1])
        self.rejects('selection_mismatch', self.issue_backup, 'bx1', dict(p1, admission_id=99), p2)
        self.rejects('selection_mismatch', self.issue_backup, 'bx2', dict(p2, admission_id=99), p1)
        self.rejects('selection_mismatch', self.issue_backup, 'bx3', dict(p2, segment_id='P3'), p1)
        self.rejects('selection_stale', self.issue_backup, 'bx4', dict(p2, version=2), p1)
        issued = self.issue_backup('backup-1', p2, p1)
        self.assertEqual(issued['state'], 'issued')
        self.assertEqual(self.issue_backup('backup-1', p1, p2), issued)
        self.rejects('request_conflict', self.issue_backup, 'backup-1', p3, p1)
        self.rejects('backup_quota', self.issue_backup, 'backup-2', p3, p1)


class BackupDemo(BackupCase):
    show_scenario = False

    def test_same_text_return_and_split_claims(self):
        corrections = self.prepare_corrections()
        first = [selection(corrections['P2']), selection(corrections['P1'])]
        request = {'session_id': self.session_id, 'release_id': 'backup-1', 'selections': first}
        self.desks.stop('secondary')
        pending = self.issue_backup('backup-1', *first)
        self.assertEqual(pending, self.pending_of('backup-1'))
        self.desks.start('secondary')
        repeated = self.correct('secondary', corrections['P2'], corrections['P2']['text'])
        self.assertEqual(repeated['version'], 2)
        returned = self.rejects('selection_stale', self.issue_backup, 'backup-1', *first)
        self.rejects('backup_rejected', self.read_backup, 'main', 'backup-1')
        issued = self.issue_backup('backup-2', selection(repeated), selection(corrections['P1']))
        self.assertEqual(issued['state'], 'issued')
        claims = {}
        self.desks.stop('main')
        claims['secondary'] = self.read_backup('secondary', 'backup-2')
        self.desks.start('main')
        self.desks.stop('secondary')
        claims['main'] = self.read_backup('main', 'backup-2')
        self.desks.start('secondary')
        self.assertEqual(claims['secondary'], issued)
        self.assertEqual(claims['main'], issued)
        if self.show_scenario:
            print('POINTWISE_SCENARIO ' + json.dumps({
                'case_id': 'backup.same_text_return_and_split_claims',
                'backup_request': request,
                'same_text_correction': {key: repeated[key] for key in
                                         ('segment_id', 'station_id', 'admission_id', 'version', 'text')},
                'returned': {'status': returned.status, 'error': returned.code, 'message': str(returned)},
                'issued': issued,
                'claim_with_main_stopped': claims['secondary'],
                'claim_with_secondary_stopped': claims['main'],
            }, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    BackupDemo.show_scenario = True
    unittest.main()
