"""Prepare a caption review session and show the V1 issue result."""
import json

from tests.support import Desks, sample


def prepare(desks):
    data = sample()
    session_id = data["opening"]["session_id"]

    def local(role, operation, **fields):
        return desks.call(role, operation, session_id=session_id, **fields)

    assert desks.call("main", "open", **data["opening"])["peer_sync"] == "ready"
    intake = local("main", "ingest", batch_id=data["batch_id"], transcript=data["transcript"])
    assert intake["peer_sync"] == "ready"
    assert [row["segment_id"] for row in intake["segments"]] == ["P1", "P2", "P3", "P4"]
    assert local("main", "grant", grant_id="G", amount=3)["peer_sync"] == "ready"
    assert local("secondary", "claim", grant_id="G", claim_id="Q", amount=2)["amount"] == 2
    assert local("main", "recall", grant_id="G", recall_id="R")["returned"] == 1

    corrections = {}
    for role, station_id, segment_id, text in (
        ("main", "M", "P1", "欢迎来到榕桥。"),
        ("secondary", "S", "P2", "接下来请关注河岸。"),
        ("secondary", "S", "P3", "请看河岸。"),
    ):
        admitted = local(role, "admit", station_id=station_id, segment_id=segment_id,
                         admission_no=f"{station_id}-{segment_id}")
        correction = desks.call(role, "correct", station_id=station_id,
                                admission_id=admitted["admission_id"], text=text)
        assert correction["version"] == 1
        corrections[segment_id] = correction

    request = {"session_id": session_id, "release_id": "backup-1", "selections": [
        {key: corrections[segment_id][key] for key in ("segment_id", "station_id", "admission_id", "version")}
        for segment_id in ("P2", "P1")
    ]}
    return request, corrections


def run_v1_example(desks):
    request, corrections = prepare(desks)
    session_id = request["session_id"]
    draft = desks.call("main", "issue", session_id=session_id, release_id="ordinary-1",
                       segment_ids=["P2", "P1"])
    assert desks.call("main", "read", session_id=session_id, kind="release", record_id="ordinary-1") == draft
    signatures = [
        (line["segment_id"], line["station_id"], line["admission_id"], line["version"],
         (line["start_ms"], line["end_ms"]), [source["source_id"] for source in line["sources"]], line["text"])
        for line in draft["lines"]
    ]
    assert signatures == [
        ("P1", "M", corrections["P1"]["admission_id"], 1, (0, 800), ["S1", "S2"], corrections["P1"]["text"]),
        ("P2", "S", corrections["P2"]["admission_id"], 1, (900, 1300), ["S3"], corrections["P2"]["text"]),
    ]
    return {"backup_request": request, "ordinary_release": draft}


if __name__ == "__main__":
    desks = Desks()
    try:
        print(json.dumps(run_v1_example(desks), ensure_ascii=False, indent=2))
    finally:
        desks.close()
