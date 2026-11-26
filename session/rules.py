from dataclasses import dataclass

from session.stations import Problem, integer, text_value


@dataclass(frozen=True)
class SegmentationRules:
    window_ms: int
    sentence_endings: str = '。！？.!?'


def validate_rules(value):
    if not isinstance(value, dict) or not {'window_ms'} <= value.keys() <= {'window_ms', 'sentence_endings'}:
        raise Problem('invalid_rules', 'Specify window_ms and optional sentence_endings', 400)
    window = integer(value['window_ms'], 'window_ms', 1)
    endings = text_value(value.get('sentence_endings', '。！？.!?'), 'sentence_endings')
    if any(char.isspace() for char in endings) or len(set(endings)) != len(endings):
        raise Problem('invalid_rules', 'Sentence end characters must be distinct and non-whitespace', 400)
    return SegmentationRules(window, endings)
