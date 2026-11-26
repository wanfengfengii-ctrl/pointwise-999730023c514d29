from dataclasses import dataclass

from release.readiness import ReadyCaption


@dataclass(frozen=True)
class CaptionLine:
    segment_id: str
    start_ms: int
    end_ms: int
    batch_id: str
    sources: list[dict]
    station_id: str
    admission_id: int
    version: int
    text: str


def compose_caption(ready: list[ReadyCaption]):
    ordered = sorted(ready, key=lambda item: (item.segment.start_ms, item.segment.ordinal))
    return [CaptionLine(item.segment.segment_id, item.segment.start_ms, item.segment.end_ms,
                        item.segment.batch_id, item.segment.sources, item.station_id,
                        item.admission_id, item.version, item.text) for item in ordered]
