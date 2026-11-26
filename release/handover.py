from dataclasses import asdict, dataclass

from lending.receipts import LoanStatus
from release.archive import store_shift_record
from review_desk.worklog import DeskSnapshot


@dataclass(frozen=True)
class HandoverRecord:
    state: str
    session_id: str
    handover_id: str
    loans: list[dict]
    desks: list[dict]
    in_progress: list[dict]
    publications: list[dict]
    credit_totals: dict


def build_handover(session_id, handover_id, loans: list[LoanStatus], desks: list[DeskSnapshot], publications):
    published = {(line['station_id'], line['admission_id'], line['version'])
                 for publication in publications for line in publication['lines']}
    summaries, in_progress = [], []
    for desk in desks:
        summary = asdict(desk)
        for admission in summary['admissions']:
            revision = admission['revision']
            if revision is None:
                phase = 'awaiting_revision'
            elif (desk.station_id, admission['admission_id'], revision['version']) in published:
                phase = 'published'
            else:
                phase = 'awaiting_release'
            admission['phase'] = phase
            if phase != 'published':
                in_progress.append({key: admission[key] for key in ('station_id', 'segment_id', 'admission_id', 'phase')})
        summaries.append(summary)
    totals = {'granted': sum(loan.granted for loan in loans), 'claimed': sum(loan.claimed for loan in loans),
              'returned': sum(loan.returned for loan in loans), 'outstanding': sum(loan.outstanding for loan in loans),
              'available': sum(desk.available for desk in desks), 'used': sum(desk.used for desk in desks)}
    return HandoverRecord('closed', session_id, handover_id, [asdict(loan) for loan in loans],
                          summaries, in_progress, publications, totals)


def store_handover(db, record):
    frozen = asdict(record)
    store_shift_record(db, record.session_id, record.handover_id, frozen)
    return frozen
