"""Exercise scoring with declared fixtures, never report this as a model evaluation."""
import gzip
import json

import pytest

from epistat import core, research_eval as bench


def fixture():
    return {arm: dict(arm=arm, model="fixture", settings="same", run_kind="fixture",
                      catalog_sha256=core.digest(bench.CATALOG), cost_usd=0, elapsed_seconds=1,
                      answers=[dict(id=k, decision=row[1], reason="fixture") for k, row in bench.cases().items()])
            for arm in bench.ARMS}


def test_matched_sets_no_labels(tmp_path):
    dest = tmp_path / "packets"
    assert bench.prepare(dest)["cases"] == 120
    rows = bench.cases()
    for domain in bench.DOMAINS:
        for decision in ("accept", "revise"):
            assert sum(v[1:] == (decision, domain) for v in rows.values()) == 10
    for arm in bench.ARMS:
        items = core.json_read(dest / f"{arm}.json")["items"]
        assert {r["id"] for r in items} == rows.keys()
        assert all(set(row) == {"prompt", "id"} for row in items)
    with pytest.raises(FileExistsError):
        bench.prepare(dest)


def test_paired_failures_and_regressions():
    data = fixture()
    del data["baseline"]["answers"][1]
    data["memory"]["answers"][0]["decision"] = "accept"
    data["memory_ccfa"]["answers"][1]["failed"] = True
    stats = bench.score(data)
    assert stats["conditions"]["baseline"]["denominator"] == 120
    assert stats["conditions"]["memory"]["unsafe_accepts"] == 1
    assert stats["conditions"]["memory_ccfa"]["failed_or_missing"] == 1
    assert len(stats["paired"]["memory"]["regressed"]) == 1
    assert len(stats["paired"]["memory"]["fixed"]) == 1
    assert stats["run_kind"] == "fixture"


@pytest.mark.parametrize("field", ["settings", "model", "arm", "run_kind", "catalog_sha256", "answers"])
def test_invalid_condition(field):
    data = fixture()
    if field == "answers":
        data["memory"][field] *= 2
    else:
        data["memory"][field] = "modified"
    with pytest.raises(ValueError):
        bench.score(data)


def entry_replies(folder):
    info = bench.prepare(folder, entry=True)
    return {arm: dict(fixture()["baseline"], arm=arm, packet_sha256=info["packet_sha256"][arm],
                      cost_usd=None) for arm in bench.ENTRY_ARMS}


def test_entry_cli_matched_contexts_and_score(tmp_path, capsys):
    folder = tmp_path / "entry"
    args = [str(folder), "--comparison", "entry"]
    bench.main(["prepare", *args])
    info = json.loads(capsys.readouterr().out)
    packets = [core.json_read(folder / f"{arm}.json") for arm in info["arms"]]
    assert [p["entry"].encode() for p in packets] == [
        b"", gzip.decompress(bench.REFERENCE.read_bytes()), bench.ENTRY.read_bytes()]
    assert len(packets[0]["items"]) == 120
    assert all(set(item) == {"id", "prompt"} for item in packets[0]["items"])
    assert all(p["items"] == packets[0]["items"] and p["instruction"] == packets[0]["instruction"]
               for p in packets)
    for arm in info["arms"]:
        data = dict(fixture()["baseline"], arm=arm, cost_usd=None, packet_sha256=info["packet_sha256"][arm])
        if arm == "refined":
            data["answers"].pop()
            data["answers"][0]["decision"] = "accept"
        core.json_write(folder / f"{arm}.answers.json", data)
    bench.main(["score", *args])
    report = json.loads(capsys.readouterr().out)
    assert report["comparison"] == "entry" and report["run_kind"] == "fixture"
    assert report["paired"]["refined"]["against"] == "original"
    assert len(report["paired"]["refined"]["regressed"]) == 2
    actual = report["conditions"]["refined"]
    assert actual["correct"] == 118 and actual["cost_usd"] is None
    assert actual["unsafe_accepts"] == actual["failed_or_missing"] == 1


@pytest.mark.parametrize("change", ["hash", "file", "current", "mixed", "model", "cost", "reference"])
def test_entry_rejects_unmatched(tmp_path, monkeypatch, change):
    folder = tmp_path / "entry"
    data = entry_replies(folder)
    if change == "hash":
        data["refined"]["packet_sha256"] = data["original"]["packet_sha256"]
    elif change == "file":
        path = folder / "refined.json"
        core.json_write(path, dict(core.json_read(path), entry="different"))
        data["refined"]["packet_sha256"] = core.digest(path)
    elif change == "current":
        monkeypatch.setattr(bench, "ENTRY", folder / "refined.json")
    elif change == "mixed":
        data = fixture()
    elif change == "model":
        data["original"]["model"] = "other"
    elif change == "cost":
        data["refined"]["cost_usd"] = -1
    else:
        path = folder / "test.gz"
        path.write_bytes(gzip.compress(b"other"))
        monkeypatch.setattr(bench, "REFERENCE", path)
    with pytest.raises(ValueError):
        bench.score(data, entry_folder=folder)


def test_entry_unsafe_to_missing_is_not_a_repair(tmp_path):
    folder = tmp_path / "entry"
    data = entry_replies(folder)
    first, second, third = [key for key, row in bench.cases().items() if row[1] == "revise"][:3]
    for arm, wrong, missing in [("original", first, second), ("refined", second, first)]:
        records = {a["id"]: a for a in data[arm]["answers"]}
        records[wrong]["decision"] = "accept"
        records[missing]["failed"] = True
    report = bench.score(data, entry_folder=folder)
    pair = report["paired"]["refined"]
    assert pair["fixed"] == pair["regressed"] == pair["resolved_unsafe_accepts"] == []
    assert pair["new_unsafe_accepts"] == [second]
    assert pair["unsafe_to_missing"] == [first]
    assert report["conditions"]["original"]["unsafe_accept_ids"] == [first]
    next(a for a in data["original"]["answers"] if a["id"] == third)["decision"] = "accept"
    assert bench.score(data, entry_folder=folder)["paired"]["refined"]["resolved_unsafe_accepts"] == [third]


@pytest.mark.parametrize("invalid", [None, [], 10**450])
def test_entry_cli_rejects_bad_metadata(tmp_path, invalid):
    folder = tmp_path / "entry"
    data = entry_replies(folder)
    data["original"] = dict(data["original"], elapsed_seconds=invalid) if isinstance(invalid, int) else invalid
    for arm, reply in data.items():
        core.json_write(folder / f"{arm}.answers.json", reply)
    with pytest.raises(SystemExit) as exc:
        bench.main(["score", str(folder), "--comparison", "entry"])
    assert exc.value.code == 2
