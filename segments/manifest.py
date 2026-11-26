import hashlib
import json
from dataclasses import asdict, dataclass

from session.stations import Problem


@dataclass(frozen=True)
class SubtitleSegment:
    session_id: str
    batch_id: str
    segment_id: str
    ordinal: int
    start_ms: int
    end_ms: int
    text: str
    sources: list[dict]


def transcript_fingerprint(utterances):
    encoded = json.dumps([asdict(item) for item in utterances], sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def find_batch(db, session_id, batch_id, fingerprint):
    row = db.execute(
        'SELECT fingerprint FROM batches WHERE session_id = ? AND batch_id = ?',
        (session_id, batch_id),
    ).fetchone()
    if row is None:
        return None
    if row['fingerprint'] != fingerprint:
        raise Problem('request_conflict', 'Batch identifier already refers to different transcript input')
    rows = db.execute(
        'SELECT body FROM segments WHERE session_id = ? AND batch_id = ? ORDER BY start_ms, ordinal',
        (session_id, batch_id),
    )
    return [SubtitleSegment(**json.loads(row['body'])) for row in rows]


def insert_segment(db, segment):
    db.execute(
        'INSERT INTO segments (session_id, segment_id, batch_id, ordinal, start_ms, body) VALUES (?, ?, ?, ?, ?, ?)',
        (segment.session_id, segment.segment_id, segment.batch_id, segment.ordinal,
         segment.start_ms, json.dumps(asdict(segment), ensure_ascii=False)),
    )


def commit_batch(db, session_id, batch_id, fingerprint, drafts):
    last = db.execute('SELECT MAX(ordinal) FROM segments WHERE session_id = ?', (session_id,)).fetchone()[0]
    db.execute('INSERT INTO batches VALUES (?, ?, ?)', (session_id, batch_id, fingerprint))
    segments = []
    for ordinal, draft in enumerate(drafts, (last or 0) + 1):
        segment = SubtitleSegment(
            session_id, batch_id, f'P{ordinal}', ordinal, draft.start_ms, draft.end_ms,
            ''.join(item.text for item in draft.sources), [asdict(item) for item in draft.sources],
        )
        insert_segment(db, segment)
        segments.append(segment)
    return segments


def get_segment(db, session_id, segment_id):
    row = db.execute(
        'SELECT body FROM segments WHERE session_id = ? AND segment_id = ?',
        (session_id, segment_id),
    ).fetchone()
    return SubtitleSegment(**json.loads(row['body'])) if row else None


def list_segments(db, session_id):
    rows = db.execute(
        'SELECT body FROM segments WHERE session_id = ? ORDER BY start_ms, ordinal', (session_id,)
    )
    return [SubtitleSegment(**json.loads(row['body'])) for row in rows]
