from dataclasses import dataclass

from segments.validation import TimedUtterance
from session.rules import SegmentationRules


@dataclass(frozen=True)
class SegmentDraft:
    start_ms: int
    end_ms: int
    sources: tuple[TimedUtterance, ...]


def group_utterances(utterances: list[TimedUtterance], rules: SegmentationRules):
    ordered = sorted(utterances, key=lambda item: (item.start_ms, item.end_ms))
    drafts = []
    current = []
    end_ms = 0
    sentence_endings = tuple(rules.sentence_endings)
    for item in ordered:
        if current and (
            current[-1].text.rstrip().endswith(sentence_endings)
            or max(end_ms, item.end_ms) - current[0].start_ms > rules.window_ms
        ):
            drafts.append(SegmentDraft(current[0].start_ms, end_ms, tuple(current)))
            current = []
        end_ms = max(end_ms, item.end_ms) if current else item.end_ms
        current.append(item)
    if current:
        drafts.append(SegmentDraft(current[0].start_ms, end_ms, tuple(current)))
    return drafts
