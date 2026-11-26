from segments.grouping import group_utterances
from segments.manifest import commit_batch, find_batch, transcript_fingerprint
from segments.validation import validate_transcript
from session.opening import load_session
from session.stations import require_open_session, require_station, text_value, transaction


def ingest_transcript(db, session_id, batch_id, transcript):
    text_value(batch_id, 'batch_id')
    utterances = validate_transcript(transcript)
    fingerprint = transcript_fingerprint(utterances)
    with transaction(db):
        require_station(db, session_id, role='main')
        prior = find_batch(db, session_id, batch_id, fingerprint)
        if prior is not None:
            return prior
        require_open_session(db, session_id)
        if not utterances:
            return []
        rules = load_session(db, session_id).rules
        drafts = group_utterances(utterances, rules)
        return commit_batch(db, session_id, batch_id, fingerprint, drafts)
