from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import pyreadstat

from epistat import core, data


@pytest.mark.parametrize("content", [b"<!DOCTYPE html><html>Unavailable</html>", b"SEQN,BMI\n1,20", b"", b"HEADER RECORD fake"])
def test_non_xport_bytes_are_rejected(content):
    with pytest.raises((ValueError, StopIteration)):
        data.decode_xpt(content)


def test_actual_xport_fixture_decodes():
    content = (Path(__file__).parent / "fixtures/nhanes_demo_two_rows.xpt").read_bytes()
    frame = data.decode_xpt(content)
    assert frame.SEQN.tolist() == [83732.0, 83733.0]
    assert frame.RIDAGEYR.tolist() == [62.0, 53.0]


def test_actual_xport_zero_weight_remains_exact_zero():
    content = (Path(__file__).parent / "fixtures/nhanes_demo_zero_weight.xpt").read_bytes()
    frame = data.decode_xpt(content).set_index("SEQN")
    assert frame.loc[83758, "RIDSTATR"] == 1
    assert frame.loc[83758, "WTMEC2YR"] == 0.0
    assert frame.loc[83732, "WTMEC2YR"] > 0


def test_zero_missing_and_positive_xport_roundtrip(tmp_path):
    original = pd.DataFrame({"SEQN": [1.0, 2.0, 3.0], "WTMEC2YR": [0.0, 1500.0, 2300.0],
                             "BPXSY1": [0.0, np.nan, 123.0], "BMXBMI": [0.0, 22.5, np.nan]})
    target = tmp_path / "零值读回.xpt"
    pyreadstat.write_xport(original, target, file_format_version=5)
    decoded = data.decode_xpt(target.read_bytes())
    pd.testing.assert_frame_equal(decoded, original)
    assert decoded.loc[0, "BPXSY1"] == 0.0  # zero cannot become tiny-positive and count as a valid BP reading


def tables():
    demo = pd.DataFrame({"SEQN": [1, 2, 3, 4], "RIDAGEYR": [19, 20, 63, 44],
                         "RIAGENDR": [1, 2, 1, 2], "RIDSTATR": [2, 2, 2, 1],
                         "WTMEC2YR": [10, 30, 20, 40],
                         "SDMVPSU": [1, 2, 1, 2], "SDMVSTRA": [100, 100, 101, 101]})
    bpx = pd.DataFrame({"SEQN": [1, 2, 4], "BPXSY1": [110, 120, 130],
                        "BPXSY2": [0, 140, 130], "BPXSY3": [-1, np.nan, 130]})
    bmx = pd.DataFrame({"SEQN": [1, 2, 3, 4], "BMXBMI": [21, np.nan, 30, 25]})
    return demo, bpx, bmx


def test_one_to_one_merge_preserves_domain_and_missingness():
    frame = data.merge_tables(*tables()).set_index("id")
    assert frame.index.tolist() == [1, 2, 3]  # interview-only case excluded despite its positive fixture weight
    assert frame.loc[1, "y"] == 110  # zero/negative readings are not valid measurements
    assert frame.loc[2, "y"] == 130  # available positive measurements averaged
    assert np.isnan(frame.loc[3, "y"])  # BPX absent; no fabricated outcome
    assert np.isnan(frame.loc[2, "x"])
    assert frame.loc[2, "sex"] == 1
    assert frame.loc[1, "z"] == 19  # full examined design retained before adult subsetting


def test_examined_case_with_zero_weight_excluded():
    demo, bpx, bmx = tables()
    demo.loc[0, "WTMEC2YR"] = 0
    frame = data.merge_tables(demo, bpx, bmx)
    assert frame.id.tolist() == [2, 3]


@pytest.mark.parametrize("index", range(3))
@pytest.mark.parametrize("invalid", ["duplicate", "missing"])
def test_merge_rejects_invalid_seqn_in_every_input(index, invalid):
    inputs = list(tables())
    inputs[index] = inputs[index].copy()
    if invalid == "duplicate":
        inputs[index] = pd.concat([inputs[index], inputs[index].iloc[[0]]], ignore_index=True)
    else:
        inputs[index].loc[0, "SEQN"] = np.nan
    with pytest.raises(ValueError, match="unique and non-missing"):
        data.merge_tables(*inputs)


def test_html_download_creates_no_raw_data_or_provenance(tmp_path, monkeypatch):
    (tmp_path / "data/raw").mkdir(parents=True)

    class Response:
        content = b"<!doctype html><html>Temporary server failure</html>"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(data.requests, "get", lambda *a, **k: Response())
    with pytest.raises(ValueError, match="Expected SAS XPORT"):
        data.prepare_nhanes(tmp_path, core.default_config("test"))
    assert not list((tmp_path / "data/raw").iterdir())


def test_changed_cached_raw_file_is_preserved_and_refused(tmp_path, monkeypatch):
    raw = tmp_path / "data/raw"
    raw.mkdir(parents=True)
    target = raw / "DEMO_I.xpt"
    target.write_bytes(b"Changed immutable original")
    core.json_write(raw / "download_manifest.json", {"files": {"DEMO_I": {"sha256": "old"}}})
    monkeypatch.setattr(data.requests, "get", lambda *a, **k: pytest.fail("Cache guard must run before network access"))
    with pytest.raises(ValueError, match="changed"):
        data.prepare_nhanes(tmp_path, core.default_config("test"))
    assert target.read_bytes() == b"Changed immutable original"
