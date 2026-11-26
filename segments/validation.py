from dataclasses import dataclass

from session.stations import Problem, integer, text_value


@dataclass(frozen=True)
class TimedUtterance:
    source_id: str
    start_ms: int
    end_ms: int
    text: str


def validate_transcript(value):
    if not isinstance(value, list):
        raise Problem('invalid_transcript', 'Transcript must be an array', 400)
    result = []
    fields = {'source_id', 'start_ms', 'end_ms', 'text'}
    for index, raw in enumerate(value):
        if not isinstance(raw, dict) or raw.keys() != fields:
            raise Problem('invalid_transcript', f'Utterance {index + 1} needs source, times and text', 400)
        source_id = text_value(raw['source_id'], 'source_id')
        text = text_value(raw['text'], 'text')
        start = integer(raw['start_ms'], 'start_ms')
        end = integer(raw['end_ms'], 'end_ms')
        if end < start:
            raise Problem('invalid_window', f'Utterance {source_id} ends before it starts', 400)
        result.append(TimedUtterance(source_id, start, end, text))
    return result
